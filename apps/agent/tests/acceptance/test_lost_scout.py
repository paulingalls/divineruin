# proof-family: world
"""The Lost Scout through the registered search, scene, combat and report tools."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from acceptance.combat_harness_helpers import set_favor
from acceptance.lost_scout_harness import ENTRANCE, HALL, INNER, REPORT, SCOUT, TOKEN, ScoutHarness
from pack_files import pack_file
from quest_fixtures import stored_quest_progress
from sample_fixtures import published_payloads

import db
import db_mutations
import encounter_facts
import event_rows
import event_types as E
from aethos_clock import world_clock
from check_tools import check
from choice_tools import select
from combat_agent import CombatAgent
from movement_tools import move_player
from npcs import parse_npc_row

# Exercises the authored lost-scout token, Torin report, and residue.
pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
def mock_combat_agent_factory():
    return None


@pytest.fixture
async def scout(reset_db_pool, monkeypatch):
    monkeypatch.setattr(db, "_cache_get", AsyncMock(return_value=None))
    monkeypatch.setattr(db, "_cache_set", AsyncMock())
    harness = ScoutHarness()
    await harness.prepare((4,), companion=None, location=ENTRANCE, tools=(check, select, move_player))
    await db_mutations.set_player_flag(harness.players[0], "veythar_seal_mark.discovered", True)
    monkeypatch.setattr("combat_end._build_handoff_agent", lambda *_: harness.explorer())
    try:
        yield harness
    finally:
        await harness.close()


async def test_scout_routes_by_requested_room_and_movement_source(scout, rolls):
    assert (await scout.search())["element_id"] == TOKEN
    assert (await scout.enter(INNER))["scene_encounters"]["lost_scout"]["entry"]
    original = await scout.pool.fetchval("SELECT data FROM locations WHERE id = $1", INNER)
    try:
        await scout.pool.execute(
            "UPDATE locations SET data = jsonb_set(data, '{exits,loop}', $2::jsonb) WHERE id = $1",
            INNER,
            json.dumps({"destination": INNER}),
        )
        assert (await scout.enter(INNER))["moved"]
        assert await scout.scene_record() is None
        with rolls({20: 20}):
            assert TOKEN not in json.dumps(await scout.search("something else"))
        assert "lost_scout" not in (await scout.enter(ENTRANCE))["scene_encounters"]
        assert (await scout.scene_record())["outcome"] == "withdrew"
    finally:
        await scout.pool.execute("UPDATE locations SET data=$2::jsonb WHERE id=$1", INNER, original)


async def test_token_and_optional_offer(scout, rolls):
    sources = {
        "locations.json": ("locations", ENTRANCE),
        "scenes.json": ("scenes", "scene_lost_scout"),
        "encounter_templates.json": ("encounter_templates", SCOUT),
        "creatures.json": ("creatures", SCOUT),
        "npcs.json": ("npcs", "guildmaster_torin"),
    }
    for filename, (table, row_id) in sources.items():
        authored = next(row for row in json.loads((pack_file(filename)).read_text()) if row["id"] == row_id)
        saved = await scout.pool.fetchval(f"SELECT data FROM {table} WHERE id=$1", row_id)
        assert json.loads(saved) == authored
    before = await scout.scene()
    assert TOKEN not in json.dumps(before) and "Ressa Corrow" not in json.dumps(before)
    assert any("rubble" in feature for feature in before["location"]["key_features"])
    assert "lost_scout" not in (await scout.enter(INNER))["scene_encounters"]
    catalog = await scout.command("query_info", {"kind": "creature"})
    assert SCOUT not in {entry["id"] for entry in catalog["encounter_templates"]}
    await scout.enter(ENTRANCE)
    assert await scout.scene_record() is None
    with patch("check_resolution.dice_roll", side_effect=AssertionError("token must not roll")):
        token = await scout.search(skill="perception")
    assert token["element_id"] == TOKEN and "Ressa Corrow" in token["description"]
    assert (await scout.flags())[f"{TOKEN}.discovered"] is True
    with rolls({20: 20}):
        assert await scout.search("scattered rubble by the research station", skill="investigation") == token
    events = published_payloads(scout.sd.room)
    assert all(event["type"] != E.DICE_ROLL for event in events)
    assert all(event["type"] != E.HIDDEN_REVEALED for event in events)
    assert [
        event.payload["element_id"] for event in scout.sd.event_bus.drain() if event.event_type == E.HIDDEN_REVEALED
    ] == [TOKEN]
    with patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=20)):
        journal = await scout.search("research station")
    assert journal["element_id"] == "ruins_journal_fragment"
    assert "guaranteed_discovery" not in journal
    pid = scout.players[0]
    quest_row = "SELECT data FROM player_quests WHERE player_id=$1 AND quest_id='greyvale_anomaly'"
    await scout.pool.execute(
        "INSERT INTO player_quests (player_id,quest_id,data) VALUES ($1,'greyvale_anomaly',$2::jsonb)",
        pid,
        json.dumps(await stored_quest_progress("greyvale_anomaly", 6, conn=scout.pool, status="active")),
    )
    quest_before = await scout.pool.fetchval(quest_row, pid)
    before_inventory = await scout.pool.fetch("SELECT item_id, data FROM player_inventory WHERE player_id=$1", pid)
    distant_scene = await scout.command("enter_location", {"location_id": INNER})
    assert "lost_scout" not in distant_scene["scene_encounters"]
    assert (await scout.enter(INNER))["scene_encounters"]["lost_scout"]["entry"]["encounter_id"] == SCOUT
    assert await scout.scene_record() is None
    entrance_scene = await scout.command("enter_location", {"location_id": ENTRANCE})
    assert "lost_scout" not in entrance_scene["scene_encounters"]
    await scout.enter(ENTRANCE)
    assert await scout.pool.fetchval(quest_row, pid) == quest_before
    assert (
        await scout.pool.fetch("SELECT item_id, data FROM player_inventory WHERE player_id=$1", pid) == before_inventory
    )
    assert scout.sd.combat_state is None and not isinstance(scout.session.current_agent, CombatAgent)
    assert not any(event["type"] == E.COMBAT_STARTED for event in published_payloads(scout.sd.room))
    await scout.fresh_session()
    assert (await scout.enter(INNER))["scene_encounters"]["lost_scout"]["entry"]["encounter_id"] == SCOUT
    source = json.loads(await scout.pool.fetchval("SELECT data FROM scenes WHERE id='scene_lost_scout'"))
    event_rows.install([], [{**source, "id": "scene_alternate_scene"}])
    try:
        offers = (await scout.scene())["scene_encounters"]
        assert offers.keys() == {"alternate_scene"}
        assert offers["alternate_scene"]["entry"]["encounter_id"] == SCOUT
    finally:
        await event_rows.load_event_rows()


async def test_any_search_reveals_token_even_when_the_journal_roll_fails(scout):
    with patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=1)):
        result = await scout.search("research station")
    assert result["guaranteed_discovery"]["element_id"] == TOKEN
    assert result.get("element_id") != "ruins_journal_fragment"
    assert (await scout.enter(INNER))["scene_encounters"]["lost_scout"]["entry"]["encounter_id"] == SCOUT


@pytest.mark.parametrize("outcome", ["withdrew", "fled", "fought"])
async def test_torin_reports_only_the_recorded_outcome(scout, outcome, set_aethos_clock):
    await scout.stage_at(HALL)
    baseline = await scout.torin()
    other_query = {"kind": "npc", "target_id": "elder_yanna"}
    other_npc = await scout.command("query_info", other_query)
    assert "report_action" not in baseline
    await scout.command("select", REPORT, error=True)
    await scout.stage_at(ENTRANCE)
    if outcome == "withdrew":
        await scout.search()
        await scout.enter(INNER)
        await scout.enter(ENTRANCE)
    else:
        start = await scout.start_scout()
        assert "Tam" not in json.dumps(start)
        assert isinstance(scout.session.current_agent, CombatAgent)
        state = await scout.reload()
        assert state.encounter_id == SCOUT and state.get_participant("hollowed_scout_1") is not None
        await scout.command("end_combat", {"outcome": "fled" if outcome == "fled" else "defeat"})
        if outcome == "fled":
            # Walking out after a flight keeps the combat outcome; it is not a withdrawal.
            await scout.enter(ENTRANCE)
    await scout.command("select", REPORT, error=True)
    await scout.stage_at(HALL)
    offer = await scout.torin()
    assert offer["knowledge"] == baseline["knowledge"] and offer["report_action"] == REPORT
    if outcome == "withdrew":
        unrelated = {"choice_id": "unknown_choice", "option": "report"}
        error = await scout.command("select", unrelated, error=True)
        assert "Unknown choice: unknown_choice" in error
        await scout.command("select", {**REPORT, "option": "fled"}, error=True)
        before = await scout.scene_record()
        set_aethos_clock(22)
        assert "report_action" not in await scout.torin()
        error = await scout.command("select", offer["report_action"], error=True)
        assert "guildmaster_torin isn't here" in error
        assert await scout.scene_record() == before
        assert (await scout.enter("torin_quarters"))["moved"]
        assert (
            await scout.pool.fetchval("SELECT data->>'location_id' FROM players WHERE player_id=$1", scout.players[0])
            == "torin_quarters"
        )
        assert (await scout.torin())["report_action"] == REPORT
    response = await scout.command("select", offer["report_action"])
    assert response["outcome"] == outcome
    assert "Ressa Corrow" in response["response"]
    row = json.loads(await scout.pool.fetchval("SELECT data FROM npcs WHERE id='guildmaster_torin'"))
    assert (
        response["response"]
        == parse_npc_row(row["id"], row, day_start_hour=world_clock().day_start_hour)["scene_reports"][
            "scene_lost_scout"
        ][outcome]
    )
    assert (await scout.torin())["knowledge"] == [*baseline["knowledge"], response["response"]]
    if outcome == "withdrew":
        other_npc["current_location"] = {"id": "yanna_farmhouse", "name": "Yanna's Farmhouse"}
    assert await scout.command("query_info", other_query) == other_npc
    await scout.fresh_session()
    assert await scout.command("select", REPORT) == response
    assert (await scout.torin())["knowledge"][-1] == response["response"]
    if outcome == "withdrew":
        await scout.stage_at(ENTRANCE)
        await scout.start_scout()
        await scout.command("end_combat", {"outcome": "fled"})
        set_aethos_clock(10)
        await scout.stage_at(HALL)
        assert (await scout.torin())["knowledge"][-1] == response["response"]
        assert (await scout.command("select", REPORT))["outcome"] == "fled"
        assert (await scout.torin())["knowledge"][-1] == row["scene_reports"]["scene_lost_scout"]["fled"]


async def test_residue_once_across_a_real_reaction_hold_and_reentry(scout):
    await scout.pool.execute(
        """UPDATE players SET data=jsonb_set(data, '{class}', '"rogue"') WHERE player_id=$1""",
        scout.players[0],
    )
    await scout.start_scout()
    await scout.position_by_scout()
    await scout.declare_scout(scout.defend_action(), scout.attack_action(scout_attacks=True))
    await scout.reload()
    first = await scout.command("resolve_phase", {})
    cue = first["scene_residue"]["lost_scout"]
    assert cue.count("Tam") == 1
    assert "younger brother in Millhaven" in cue and "no speaker tag or conversation" in cue
    with (
        patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=19)),
        patch("check_resolution_attack.dice_roll", return_value=SimpleNamespace(total=4)),
    ):
        held = await scout.command("resolve_phase", {})
        assert "rogue_uncanny_dodge" in {r["id"] for r in held["next"]["waiting_on"]["reactions"]}
        await scout.reload()
        combat = await scout.command("query_info", {"kind": "combat"})
        assert "Tam" not in json.dumps([held, combat])
        await scout.drain()
        assert "Tam" not in json.dumps(scout.last_result)
    await scout.command("end_combat", {"outcome": "fled"})
    await scout.enter(ENTRANCE)
    await scout.start_scout()
    await scout.declare_scout(scout.defend_action())
    assert "Tam" not in json.dumps(await scout.command("resolve_phase", {}))


async def test_phase_settlement_surfaces_scene_cue_when_held_actions_drain(scout, rolls) -> None:
    try:
        await scout.start_scout()
        event_rows.install([])
        state = await scout.position_by_scout()
        foe = state.get_participant("hollowed_scout_1")
        assert foe is not None
        foe.hp_current = 2
        await scout.persist()
        await scout.declare_scout(scout.attack_action(), scout.attack_action(scout_attacks=True))
        with rolls({20: 19, 8: 5, 10: 5}):
            continuing = await scout.command("resolve_phase", {})
        assert "scene_residue" not in continuing
        assert await scout.residue_claims() == 0
        assert (await scout.reload()).held_actions
        await event_rows.load_event_rows()
        terminal = await scout.command("resolve_phase", {})
        assert terminal["outcome"] == "victory"
        assert "Tam" in terminal["scene_residue"]["lost_scout"]
        assert await scout.residue_claims() == 1
    finally:
        await event_rows.load_event_rows()


async def test_first_round_kill_delivers_residue_and_clears_offer(scout):
    await scout.start_scout()
    await scout.position_by_scout()
    await scout.declare_scout(scout.attack_action())
    with (
        patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=19)),
        patch("check_resolution_attack.dice_roll", return_value=SimpleNamespace(total=999)),
    ):
        receipts = [await scout.command("resolve_phase", {})]
        for _ in range(3):
            if scout.sd.combat_state is None:
                break
            receipts.append(await scout.command("resolve_phase", {}))
    assert receipts[-1]["outcome"] == "victory"
    assert sum("lost_scout" in receipt.get("scene_residue", {}) for receipt in receipts) == 1
    assert "lost_scout" not in (await scout.scene())["scene_encounters"]
    await scout.command("enter_mode", {"mode": "combat", "encounter_id": SCOUT}, error=True)


async def test_killing_verdict_delivers_scout_residue(scout, rolls, monkeypatch):
    ability_id = "valdris_the_scales_verdict"
    await set_favor(scout, "valdris", 100)
    await scout.start_scout()
    state = await scout.reload()
    foe = state.get_participant("hollowed_scout_1")
    player = state.get_participant(scout.players[0])
    assert foe is not None and player is not None
    foe.hp_current = 23
    # Record the prior attack without resolving a phase, which would deliver the cue first.
    encounter_facts.record_party_attack(state, foe, player)
    await scout.persist()
    actions = await scout.command("query_info", {"kind": "patron"})
    assert any(ability["id"] == ability_id and ability["state"] == "ready" for ability in actions["abilities"])

    def return_to_exploration(session, agent_type, summary):
        agent = scout.explorer()
        return type(agent)(instructions=agent.instructions, tools=agent.tools, chat_ctx=summary)

    monkeypatch.setattr("combat_end._build_handoff_agent", return_to_exploration)
    with rolls({8: 3}):
        result = await scout.command("activate", {"id": ability_id, "target_id": foe.id})
    assert (result["verdict"], result["damage"], result["outcome"]) == ("unjust", 24, "victory")
    cue = result["scene_residue"]["lost_scout"]
    assert "Tam" in cue
    assert dict(await scout.scene_record()) == {
        "outcome": "fought",
        "reported": None,
        "closed": True,
    }
    assert await scout.residue_claims() == 1
    assert await db_mutations.load_combat_state(state.combat_id) is None
    summary = " ".join(message.text_content or "" for message in scout.session.current_agent.chat_ctx.messages())
    assert summary.count(cue) == 1


async def test_standing_scout_survives_declared_victory_and_can_be_fought_again(scout, set_aethos_clock):
    set_aethos_clock(10)
    await scout.start_scout()
    await scout.command("end_combat", {"outcome": "victory"})
    assert dict(await scout.scene_record()) == {"outcome": "fought", "reported": None, "closed": False}
    offer = (await scout.scene())["scene_encounters"]["lost_scout"]
    await scout.command("enter_mode", offer["entry"])
    await scout.command("end_combat", {"outcome": "fled"})
    assert (await scout.scene_record())["outcome"] == "fled"
    await scout.stage_at(HALL)
    first_report = await scout.command("select", REPORT)
    assert first_report["outcome"] == "fled"

    await scout.stage_at(INNER)
    await scout.command("enter_mode", (await scout.scene())["scene_encounters"]["lost_scout"]["entry"])
    assert dict(await scout.scene_record()) == {"outcome": "fought", "reported": "fled", "closed": False}
    await scout.command("end_combat", {"outcome": "defeat"})
    await scout.stage_at(HALL)
    torin = await scout.torin()
    assert torin["knowledge"][-1] == first_report["response"]
    assert (await scout.command("select", torin["report_action"]))["outcome"] == "fought"


@pytest.mark.parametrize("prior", ["fought", "fled", "closed"])
async def test_visiting_scout_record_keeps_its_own_history_on_withdrawal(
    scout, prior, monkeypatch, rolls, set_aethos_clock
):
    set_aethos_clock(10)
    from acceptance._gate_party import connect_gate_party

    visitor = ScoutHarness()
    await visitor.prepare((4,), companion=None, location=ENTRANCE, tools=(check, move_player, select))
    guest = visitor.players[0]
    monkeypatch.setattr(
        "combat_end._build_handoff_agent",
        lambda session, *_: (visitor if session.primary_player_id == guest else scout).explorer(),
    )
    try:
        with rolls({20: 20}):
            seal = await visitor.search("archway", skill="arcana")
        assert seal["element_id"] == "veythar_seal_mark"
        await visitor.start_scout()
        if prior == "closed":
            state = await visitor.position_by_scout()
            enemy = state.get_participant("hollowed_scout_1")
            assert enemy is not None
            enemy.hp_current = 1
            await visitor.persist()
            await visitor.declare_scout(visitor.attack_action())
            with rolls({20: 19, 8: 5}):
                await visitor.drain()
            win = visitor.last_result
            assert win["outcome"] == "victory"
        else:
            await visitor.command("end_combat", {"outcome": "fled" if prior == "fled" else "defeat"})
        guest_state = await visitor.scene_record()
        assert guest_state is not None
        assert guest_state["outcome"] == ("fled" if prior == "fled" else "fought")
        assert guest_state["closed"] is (prior == "closed")

        await visitor.stage_at(ENTRANCE)
        lifecycle, participant = await connect_gate_party(scout.sd, scout.players[0], guest, monkeypatch)
        await scout.search()
        offer = (await scout.enter(INNER))["scene_encounters"]["lost_scout"]
        await scout.enter(ENTRANCE)
        assert (await scout.scene_record())["outcome"] == "withdrew"
        assert await visitor.scene_record() == guest_state
        await visitor.stage_at(HALL)
        report = await visitor.torin()
        assert (await visitor.command("select", report["report_action"]))["outcome"] == guest_state["outcome"]
        await visitor.stage_at(ENTRANCE)
        await scout.enter(INNER)
        await scout.command("enter_mode", offer["entry"])
        lifecycle._on_disconnected(participant)
        await scout.command("end_combat", {"outcome": "fled"})
        assert (await scout.scene_record())["outcome"] == "fled"
        assert (await visitor.scene_record())["outcome"] == "fought"
        assert (await visitor.scene_record())["closed"] is (prior == "closed")
    finally:
        await visitor.close()


async def test_declared_defeat_after_last_enemy_falls_keeps_the_scene_open(scout, rolls):
    await scout.start_scout()
    state = await scout.position_by_scout()
    enemy = state.get_participant("hollowed_scout_1")
    assert enemy is not None
    enemy.hp_current = 1
    await scout.persist()
    await scout.declare_scout(scout.attack_action())
    with rolls({20: 19, 8: 5}):
        phase = await scout.command("resolve_phase", {})
    assert "outcome" not in phase
    state = await scout.reload()
    enemy = state.get_participant("hollowed_scout_1")
    assert enemy is not None and enemy.is_fallen
    assert (await scout.command("end_combat", {"outcome": "defeat"}))["outcome"] == "defeat"
    assert dict(await scout.scene_record()) == {"outcome": "fought", "reported": None, "closed": False}
