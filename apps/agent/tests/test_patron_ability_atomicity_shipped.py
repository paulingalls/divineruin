"""One durable spend across independent sessions; failures roll back."""

import asyncio
from unittest.mock import patch

import pytest
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from livekit.agents.llm import ToolError
from test_kismet_fate import LUCKY, SPENT, dice_events, lucky_projection, lucky_save_setup, open_lucky_save

import patron_gift_tools

# Kismet's Lucky and Kaelen's Battle Cry settlement.
pytestmark = pytest.mark.pack_acceptance

LIBRARY = "veythar_lorekeepers_library"


async def test_concurrent_lucky_calls_apply_one_flip(world):
    call = await lucky_save_setup(world)
    args, _ = await open_lucky_save(call, world.rolls)
    results = await asyncio.gather(*(call("activate", **args) for _ in range(2)), return_exceptions=True)
    successes = [r for r in results if isinstance(r, dict)]
    refusals = [r for r in results if isinstance(r, ToolError)]
    assert len(successes) == len(refusals) == 1
    assert successes[0]["roll"] == 20 and "current" in str(refusals[0])
    after = await row(world, 0)
    assert after["patron_gifts"] == {LUCKY: SPENT}
    assert [c["type"] for c in after["conditions"]] == ["hollowed"]
    assert [e["roll"] for e in dice_events(world)] == [20]


@pytest.mark.parametrize("stage", ["before_commit", "after_commit"])
async def test_fault_during_lucky_settlement_never_applies_original(world, stage):
    import check_tools

    call = await lucky_save_setup(world)
    args, _ = await open_lucky_save(call, world.rolls)
    effect = "consume_beneficial_conditions" if stage == "before_commit" else "publish_game_event"
    with (
        patch.object(check_tools, effect, side_effect=ToolError("injected settlement failure")),
        patch.object(patron_gift_tools, "write_state", wraps=patron_gift_tools.write_state) as write,
    ):
        with pytest.raises(ToolError, match="injected settlement failure"):
            await call("activate", **args)
        assert (await row(world, 0))["patron_gifts"] == {LUCKY: SPENT}
        assert not dice_events(world)
        with pytest.raises(ToolError):
            await call("activate", **args)
        assert write.await_count == 1

    queried = await call("query_info", kind="patron")
    assert lucky_projection(queried)["state"] == "spent"
    if stage == "before_commit":
        assert queried["settled_fate"]["roll"] == 20
        assert [e["roll"] for e in dice_events(world)] == [20]
    else:
        assert "settled_fate" not in queried and not dice_events(world)
    assert [c["type"] for c in (await row(world, 0))["conditions"]] == ["hollowed"]


async def test_battle_cry_checkpoint_failure_rolls_back_spend(world):
    from sample_fixtures import published_payloads
    from test_patron_engine_kaelen import BATTLE_CRY, battle_cry_setup, cry_conditions

    import db_mutations

    call = await battle_cry_setup(world)
    session = world.ctx.userdata
    state = session.combat_state
    before = state.to_dict()
    gifts = (await row(world, 0))["patron_gifts"]
    save = db_mutations.save_combat_state

    async def fail_after_checkpoint(combat_id, data, *, conn):
        await save(combat_id, data, conn=conn)
        assert cry_conditions(await db_mutations.load_combat_state(combat_id, conn=conn))[world.ids[0]]
        raise ToolError("injected after Battle Cry checkpoint")

    try:
        with patch.object(db_mutations, "save_combat_state", fail_after_checkpoint):
            with pytest.raises(ToolError, match="injected after Battle Cry checkpoint"):
                await call("activate", id=BATTLE_CRY)
        assert session.combat_state.to_dict() == before
        saved = await db_mutations.load_combat_state(state.combat_id, conn=world.pool)
        assert saved is not None and saved.to_dict() == before
        assert (await row(world, 0))["patron_gifts"] == gifts
        assert not published_payloads(session.room)
        await call("activate", id=BATTLE_CRY)
        assert (await row(world, 0))["patron_gifts"][BATTLE_CRY] == {"spent": True}
        assert cry_conditions(session.combat_state)[world.ids[0]]
    finally:
        await db_mutations.delete_combat_state(state.combat_id, conn=world.pool)
