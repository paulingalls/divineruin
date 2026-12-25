"""Pin the argument d20; there is no separate CHA-versus-WIS contest to patch."""

from __future__ import annotations

import json
from unittest.mock import patch

from acceptance._capstone_helpers import _build_state, _d20, _dice_events, _enemy, _resolve_round
from acceptance.disposition_event_assertions import assert_named_disposition, listen
from acceptance.seeds import seed_player, seed_player_with_pools
from sample_fixtures import make_context, make_mock_room, published_payloads

import aethos_clock
import combat_turn
import db
import db_mutations
from background_process import BackgroundProcess
from check_payloads import SocialCheck
from combat_agent import COMBAT_AGENT_TOOLS
from exploration_agent import EXPLORATION_TOOLS
from session_data import CompanionState

_NPC_ID = "fixture_guide"  # a real seeded NPC (npcs.json)


async def _raise_charisma(pool, player_id: str, score: int) -> None:
    await pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{attributes,charisma}', $2::jsonb) WHERE player_id = $1",
        player_id,
        json.dumps(score),
    )


async def test_m46a_social_check_shifts_and_persists_disposition(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m46a_social"
    await seed_player(pool, player_id=player_id, class_="diplomat", location_id="fixture_quay")
    await _raise_charisma(pool, player_id, 18)
    # Start the NPC hostile (the hardest social DC) so a landed persuasion produces a visible shift.
    await pool.execute(
        "INSERT INTO npc_dispositions (npc_id, player_id, data) VALUES ($1, $2, $3::jsonb) "
        "ON CONFLICT (npc_id, player_id) DO UPDATE SET data = $3::jsonb",
        _NPC_ID,
        player_id,
        json.dumps({"disposition": "hostile"}),
    )

    ctx = make_context(player_id, location_id="fixture_quay", room=make_mock_room())
    bus = listen(ctx.userdata, companion=CompanionState(id="fixture_kite", name="Kite"))
    check = next(tool for tool in EXPLORATION_TOOLS if tool.__name__ == "check")
    roll = SocialCheck(kind="social", npc_id=_NPC_ID, skill="persuasion", difficulty="easy", synergy_context="none")
    with patch("check_resolution.dice_roll", return_value=_d20(8)):
        rebuffed = json.loads(await check(ctx, roll))
    assert rebuffed["outcome"] == "failure" and rebuffed["total"] == 12 and rebuffed["dc"] == 14
    [failed_roll] = [p for p in published_payloads(ctx.userdata.room) if p.get("roll_type") == "social_check"]
    assert (failed_roll["roll"], failed_roll["modifier"], failed_roll["total"], failed_roll["success"]) == (
        8,
        4,
        12,
        False,
    )
    assert (failed_roll["dramatic"], failed_roll["context"]) == (rebuffed["dramatic"], rebuffed["context"])
    ctx.userdata.room.local_participant.publish_data.reset_mock()
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        result = json.loads(await check(ctx, roll))

    assert result["outcome"] == "success"
    assert result["previous_disposition"] == "hostile"
    assert result["new_disposition"] != "hostile", "a landed persuasion should soften a hostile NPC"
    assert result["disposition_shift"] > 0
    assert result["narrative_cue"]
    [packet] = [p for p in published_payloads(ctx.userdata.room) if p.get("roll_type") == "social_check"]
    assert (packet["roll"], packet["modifier"], packet["total"], packet["success"]) == (20, 4, 24, True)
    assert (packet["dramatic"], packet["context"]) == (result["dramatic"], result["context"])

    # The clamped new disposition round-trips to the npc_dispositions SSOT.
    row = await pool.fetchrow(
        "SELECT data FROM npc_dispositions WHERE npc_id = $1 AND player_id = $2", _NPC_ID, player_id
    )
    assert row is not None
    assert json.loads(row["data"])["disposition"] == result["new_disposition"]
    assert_named_disposition(
        BackgroundProcess(ctx.session, ctx.userdata),
        bus,
        published_payloads(ctx.userdata.room),
        npc_id=_NPC_ID,
        npc_name="Neri",
        previous="hostile",
        new=result["new_disposition"],
        reason="social_check: persuasion",
    )


async def test_m46a_social_check_against_creature_combatant(reset_db_pool: str, rolls) -> None:
    """A creature combatant has no npcs row; the participant is the disposition target."""
    pool = await db.get_pool()
    player_id = "cap_m46a_social_combat"
    await seed_player(pool, player_id=player_id, class_="diplomat", location_id="fixture_quay")
    state = _build_state("combat_cap_m46a_social", player_id, [_enemy("goblin_scout_1", hp=7)])

    await pool.execute(
        "INSERT INTO npc_dispositions (npc_id, player_id, data, updated_at) VALUES ($1, $2, $3, $4)",
        "goblin_scout_1",
        player_id,
        json.dumps({"disposition": "hostile"}),
        aethos_clock.now() - 200 * aethos_clock.world_clock().real_day,
    )
    ctx = make_context(player_id, location_id="fixture_quay", room=make_mock_room())
    await db_mutations.save_combat_state(state.combat_id, state.to_dict(), conn=pool)
    ctx.userdata.combat_state = state
    bus = listen(ctx.userdata, companion=CompanionState(id="fixture_kite", name="Kite"))
    check = next(tool for tool in COMBAT_AGENT_TOOLS if tool.__name__ == "check")
    roll = SocialCheck(
        kind="social", npc_id="goblin_scout_1", skill="persuasion", difficulty="easy", synergy_context="none"
    )
    try:
        with rolls({20: 20}):
            result = json.loads(await check(ctx, roll))
        assert result["previous_disposition"] == "hostile"
        assert_named_disposition(
            BackgroundProcess(ctx.session, ctx.userdata),
            bus,
            published_payloads(ctx.userdata.room),
            npc_id="goblin_scout_1",
            npc_name="Goblin Scout 1",
            previous="hostile",
            new=result["new_disposition"],
            reason="social_check: persuasion",
        )
    finally:
        await db_mutations.delete_combat_state(state.combat_id, conn=pool)


async def test_m46a_diplomat_deescalation_ends_combat(reset_db_pool: str) -> None:
    """Use the actual multi-round cumulative scene, with the argument d20 fixed to 20."""
    pool = await db.get_pool()
    player_id = "cap_m46a_deesc"
    # A Diplomat with enough Focus for several rounds (3/round) and the charisma to argue well.
    await seed_player_with_pools(
        pool, player_id=player_id, class_="diplomat", location_id="fixture_quay", focus_current=12
    )
    await _raise_charisma(pool, player_id, 18)

    # A cowardly foe is vulnerable to a `threat` argument (social_resolution.ARGUMENT_RESISTANCE),
    # so each landed round moves its disposition and the scene reliably reaches +2 within the cap.
    cultist = _enemy("cultist_1", hp=10)
    cultist.resistance_tags = ["cowardly"]
    state = _build_state("combat_cap_m46a_deesc", player_id, [cultist])
    ctx = make_context(player_id, location_id="fixture_quay", room=make_mock_room())
    await db_mutations.save_combat_state(state.combat_id, state.to_dict(), conn=pool)
    ctx.userdata.combat_state = state
    try:
        decls = {
            player_id: {
                "type": "ability",
                "action": "de_escalate",
                "argument_type": "threat",
                "target_id": "cultist_1",
            },
            "cultist_1": {"type": "attack", "action": "Scimitar", "target_id": player_id},
        }
        # Argue round by round until the enemy surrenders (combat_turn hands back a tuple on end).
        result = None
        for _round in range(4):  # MAX_DEESCALATION_ROUNDS
            await combat_turn._declare_phase_impl(ctx, decls)
            with patch("check_resolution.dice_roll", return_value=_d20(20)):
                result = await _resolve_round(ctx)
            if isinstance(result, tuple):
                break

        assert isinstance(result, tuple), "the accumulated de-escalation fires end_combat and hands back"
        _agent, json_str = result
        payload = json.loads(json_str)
        assert payload["outcome"] == "deescalated"

        # Each de-escalation round surfaced on the HUD as an always-dramatic de_escalate moment.
        deesc = [e for e in _dice_events(ctx.userdata.room) if e.get("roll_type") == "de_escalate"]
        assert deesc, "a de_escalate DICE_ROLL was published"
        assert deesc[0]["dramatic"] is True and deesc[0]["context"] == "de_escalate"

        # The combat SSOT was torn down.
        assert ctx.userdata.combat_state is None
        assert await pool.fetchrow("SELECT 1 FROM combat_instances WHERE combat_id = $1", state.combat_id) is None
    finally:
        await db_mutations.delete_combat_state(state.combat_id, conn=pool)


async def test_social_check_can_address_the_assigned_companion_without_an_npc_row(reset_db_pool, rolls):
    pool = await db.get_pool()
    player_id = "cap_m46a_companion"
    await seed_player(pool, player_id=player_id, class_="diplomat", location_id="fixture_quay")
    ctx = make_context(player_id, location_id="fixture_quay", room=make_mock_room())
    companion = CompanionState(id="fixture_kite", name="Kite")

    await pool.execute(
        "INSERT INTO npc_dispositions (npc_id, player_id, data, updated_at) VALUES ($1, $2, $3, $4)",
        companion.id,
        player_id,
        json.dumps({"disposition": "hostile"}),
        aethos_clock.now() - 200 * aethos_clock.world_clock().real_day,
    )
    bus = listen(ctx.userdata, companion=companion)
    assert not await pool.fetchval("SELECT 1 FROM npcs WHERE id=$1", companion.id)
    check = next(tool for tool in EXPLORATION_TOOLS if tool.__name__ == "check")
    roll = SocialCheck(
        kind="social", npc_id=companion.id, skill="persuasion", difficulty="easy", synergy_context="none"
    )
    with rolls({20: 20}):
        result = json.loads(await check(ctx, roll))
    assert result["outcome"] == "success"
    assert result["previous_disposition"] == "hostile"
    assert_named_disposition(
        BackgroundProcess(ctx.session, ctx.userdata),
        bus,
        published_payloads(ctx.userdata.room),
        npc_id=companion.id,
        npc_name=companion.name,
        previous="hostile",
        new=result["new_disposition"],
        reason="social_check: persuasion",
    )
