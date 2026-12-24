"""Wellspring Echo settlement through direct and prepared-reaction activation."""

import json
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from _kismet_unravel_fixtures import patch_player
from _kismet_unravel_fixtures import unravel as unravel
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from acceptance.test_still_anchors import strike
from combat.test_synergy_crit_edges import fight
from livekit.agents.llm import ToolError
from pack_files import pack_file
from sample_fixtures import published_payloads
from test_patron_engine_veythar_wellspring import ARMED, ECHO, HASTE, SPENT, caster, receipt, tools

import ability_registry
import character_spells
import db_queries
import event_types as E

pytestmark = pytest.mark.pack_acceptance


async def test_direct_cast_rolls_back_echo_and_publishes_after_commit(world):
    await caster(world, HASTE)
    session = world.ctx.userdata
    player_id = world.ids[0]
    call = tools(world)
    async with fight(world):
        await call("activate", id=ECHO)
        before = await row(world, 0)
        events_before = published_payloads(session.room)
        member = session.member_state(player_id)
        mirrors_before = (member.resonance.current, member.concentration)
        with (
            patch("mage_warding_direct.settle", AsyncMock(side_effect=RuntimeError("abort cast"))),
            pytest.raises(RuntimeError, match="abort cast"),
        ):
            await call("activate", id=HASTE, target_id=player_id)

        after = await row(world, 0)
        assert after["patron_gifts"][ECHO] == ARMED
        assert after == before
        assert (member.resonance.current, member.concentration) == mirrors_before
        assert published_payloads(session.room) == events_before

        observed = []

        async def observe(data: bytes, *, destination_identities=None, **kwargs) -> None:
            event = json.loads(data)
            if event["type"] == E.PATRON_ABILITIES_UPDATED:
                gift = next(gift for gift in event["abilities"] if gift["id"] == ECHO)
                saved = await row(world, 0)
                observed.append((destination_identities, gift["state"], saved["patron_gifts"][ECHO]))

        publish = cast(MagicMock, session.room).local_participant.publish_data
        with patch.object(publish, "side_effect", observe):
            result = await call("activate", id=HASTE, target_id=player_id)
        receipt(result, focus=5, ordinary=3)
        assert observed == [([player_id], "spent", SPENT)]


@pytest.mark.parametrize("focus", [2, 7])
async def test_saved_echo_requires_its_settlement_registration(world, focus):
    await caster(world, HASTE, focus=focus)
    call = tools(world)
    await call("activate", id=ECHO)

    manifest = json.loads(pack_file("ability_modules.json").read_text())
    original = ability_registry.admit_ability_modules(manifest)
    del manifest["veythar_wellspring"]
    ability_registry.install(ability_registry.admit_ability_modules(manifest))
    try:
        if focus == 2:
            with pytest.raises(ToolError, match="Not enough Focus"):
                await call("activate", id=HASTE)
        else:
            result = await call("activate", id=HASTE)
            assert "wellspring_echo" not in result
            assert result["resonance_generated"] == 3
    finally:
        ability_registry.install(original)

    saved = await row(world, 0)
    assert saved["focus"]["current"] == 2
    assert saved["patron_gifts"][ECHO] == ARMED


async def test_prepared_reaction_consumes_echo(unravel, rolls):
    fight = unravel
    player_id = fight.ids[1]
    shield = "arcane_shield_spell"
    await patch_player(
        fight,
        player_id,
        **{"class": "artificer"},
        divine_favor={"patron": "veythar", "level": 75, "max": 100},
        focus={"current": 10, "max": 10},
        resonance={"current": 0},
    )
    await character_spells.record_learned(player_id, shield, "discovery", is_prepared=True, conn=fight.pool)
    await fight.start()
    state = fight.session.combat_state
    enemy = state.get_participant("gnasher_1")
    enemy.initiative = 40
    state.initiative_order.remove(enemy.id)
    state.initiative_order.insert(0, enemy.id)
    position = state.spatial["positions"][player_id]
    state.spatial["positions"][enemy.id] = {**position, "x": position["x"] + 5}
    await fight.write_row(state.to_dict())
    await fight.call("activate", id=ECHO, actor=player_id)
    await fight.declare({"actor_id": enemy.id, **strike(player_id, action="Claw")})
    with rolls({20: 4}):
        paused = await fight.call("resolve_phase")
        if not paused["next"]["waiting_on"]:
            paused = await fight.call("resolve_phase")
    window = paused["next"]["waiting_on"]
    assert window["stage"] == "pre_roll"
    (offered,) = [r["id"] for r in window["reactions"] if r["actor_id"] == player_id]
    assert offered == shield
    before = len(published_payloads(fight.session.room))
    result = await fight.call("activate", actor=player_id, id=offered)
    receipt(result, focus=1, ordinary=2)
    saved = await db_queries.get_player(player_id, conn=fight.pool)
    assert saved is not None
    assert saved["patron_gifts"][ECHO] == SPENT
    assert saved["focus"]["current"] == 10
    assert [
        (event["player_id"], gift["state"])
        for event in published_payloads(fight.session.room)[before:]
        if event["type"] == E.PATRON_ABILITIES_UPDATED
        for gift in event["abilities"]
        if gift["id"] == ECHO
    ] == [(player_id, "spent")]

    ordinary = await fight.call("activate", actor=player_id, id=HASTE, target_id=player_id)
    assert "wellspring_echo" not in ordinary
    saved = await db_queries.get_player(player_id, conn=fight.pool)
    assert saved is not None and saved["focus"]["current"] == 5
