# proof-family: world
"""Drive an authored scene through registered tools with a guest as its finder."""

from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import asyncpg
import pytest
from _kismet_fate_fixtures import game_tools
from acceptance._gate_party import connect_gate_party
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.content_plan_state import read_catalog, write_catalog
from acceptance.gnasher_harness import GnasherHarness
from acceptance.release_snapshot_fixtures import apply, replace_row
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.seeds import seed_player
from acceptance.test_content_removal import assert_refusal, omit
from authored_event_fixture import authored_event, install_events
from livekit.rtc import RemoteParticipant
from sample_fixtures import make_context, make_mock_room

import db
import db_queries
from check_tools import check
from choice_tools import select
from movement_tools import move_player
from session_versions import capture

PATH = "fixture_path"
WATCH = "fixture_watch"
QUAY = "fixture_quay"
SCENE = "fixture_lookout_scene"
GUIDE = {"kind": "npc", "target_id": "fixture_guide"}


@pytest.mark.usefixtures("reset_db_pool")
async def test_guest_discovers_fixture_scene_and_party_reports_its_latest_outcome(monkeypatch, set_aethos_clock):
    set_aethos_clock(12)
    h = GnasherHarness()
    await h.prepare((4, 4), companion=None, location=PATH, tools=(check, select, move_player))
    host, guest = h.players
    explorer = h.session.current_agent
    monkeypatch.setattr("combat_end._build_handoff_agent", lambda *_: explorer)
    lifecycle, participant = await connect_gate_party(h.sd, host, guest, monkeypatch)
    try:
        generation = await lifecycle.authorize(guest)
        assert generation is not None
        guest_call = game_tools(h.sd, check)
        with h.sd._bind_authenticated_actor(guest, generation, lifecycle.require_authorized):
            found = await guest_call(
                "check",
                roll={
                    "kind": "discover",
                    "synergy_context": "none",
                    "skill": "nature",
                    "target": "loose stone",
                    "hearing_only": False,
                },
            )
        assert found["element_id"] == "fixture_loose_stone"
        host_row = await db_queries.get_player(host)
        assert host_row is not None
        assert "fixture_loose_stone.discovered" not in host_row.get("flags", {})
        assert (await h.command("enter_location", {"location_id": WATCH}))["scene_encounters"] == {}

        lifecycle._on_disconnected(participant)
        assert (await h.command("move_player", {"destination_id": WATCH}))["scene_encounters"] == {}
        await h.command("move_player", {"destination_id": PATH})
        assert not await h.pool.fetchval(
            "SELECT EXISTS(SELECT FROM public.scene_state WHERE scene_id=$1 AND player_id=ANY($2))", SCENE, h.players
        )
        lifecycle._on_connected(participant)
        assert await lifecycle.authorize(guest) is not None

        arrival = await h.command("move_player", {"destination_id": WATCH})
        offer = arrival["scene_encounters"][SCENE]
        assert offer.keys() == {"entry", "cue"} and "Boots scrape" in offer["cue"]
        await h.command("move_player", {"destination_id": PATH})
        await h.command("move_player", {"destination_id": QUAY})
        guide = await h.command("query_info", GUIDE)
        first = await h.command("select", guide["report_action"])
        assert first == {"outcome": "withdrew", "response": "I'll warn the next traveler about those footsteps."}

        await h.command("move_player", {"destination_id": PATH})
        arrival = await h.command("move_player", {"destination_id": WATCH})
        await h.command("enter_mode", arrival["scene_encounters"][SCENE]["entry"])
        await h.command("end_combat", {"outcome": "fled"})
        saved = await h.pool.fetch(
            "SELECT player_id, outcome, reported FROM public.scene_state WHERE scene_id=$1 AND player_id=ANY($2)",
            SCENE,
            h.players,
        )
        assert {row["player_id"]: (row["outcome"], row["reported"]) for row in saved} == {
            host: ("fled", "withdrew"),
            guest: ("fled", None),
        }
        await h.command("move_player", {"destination_id": PATH})
        await h.command("move_player", {"destination_id": QUAY})
        guide = await h.command("query_info", GUIDE)
        assert guide["knowledge"][-1] == first["response"]
        assert await h.command("select", guide["report_action"]) == {
            "outcome": "fled",
            "response": "Sit down. Tell me how close they came.",
        }
        assert (
            await h.pool.fetchval(
                "SELECT count(*) FROM public.event_occurrences WHERE player_id=ANY($1) AND event_id LIKE $2",
                h.players,
                f"{SCENE}%",
            )
            == 0
        )
    finally:
        await h.close()


@pytest.mark.usefixtures("reset_db_pool")
async def test_only_the_primarys_own_scene_fight_moves_the_scene(monkeypatch):
    h = GnasherHarness()
    await h.prepare((4, 4), companion=None, location=PATH, tools=(check, move_player))
    host, guest = h.players
    explorer = h.session.current_agent
    monkeypatch.setattr("combat_end._build_handoff_agent", lambda *_: explorer)
    lifecycle, participant = await connect_gate_party(h.sd, host, guest, monkeypatch)

    async def outcomes():
        rows = await h.pool.fetch(
            "SELECT player_id, outcome FROM public.scene_state WHERE scene_id=$1 AND player_id=ANY($2)",
            SCENE,
            h.players,
        )
        return {row["player_id"]: row["outcome"] for row in rows}

    try:
        await h.command(
            "check",
            {
                "roll": {
                    "kind": "discover",
                    "synergy_context": "none",
                    "skill": "nature",
                    "target": "loose stone",
                    "hearing_only": False,
                }
            },
        )
        offer = (await h.command("move_player", {"destination_id": WATCH}))["scene_encounters"][SCENE]
        await h.command("enter_mode", {"mode": "combat", "encounter_id": "bandit_ambush"})
        await h.command("end_combat", {"outcome": "fled"})
        assert await outcomes() == {}

        lifecycle._on_disconnected(participant)
        await h.command("enter_mode", offer["entry"])
        await h.command("end_combat", {"outcome": "fled"})
        lifecycle._on_connected(participant)
        assert await lifecycle.authorize(guest) is not None
        # The untouched guest leaves with a primary who already fought, so nobody backed away.
        await h.command("move_player", {"destination_id": PATH})
        assert await outcomes() == {host: "fled"}
    finally:
        await h.close()


@pytest.mark.parametrize(
    "change, diagnostic",
    [
        ({"world_effects": ["set_world_flag:fixture_bell_echo"]}, "/world_effects"),
        ({"scope": "per_world"}, "/scope"),
        ({"description": "The watch sounds a warning."}, "/description"),
        ({"transition": None}, "/transition"),
        ({"trigger": {"moments": ["place_left"], "location_id": WATCH}}, "/trigger/location_id"),
    ],
)
def test_repeat_rows_admit_only_player_scene_transitions(change, diagnostic):
    import json

    from pack_files import pack_file

    import event_rows
    from world_schema import ContentSchemaError

    scenes = json.loads(pack_file("scenes.json").read_text())
    rows = json.loads(pack_file("events.json").read_text())
    withdrawal = next(row for row in rows if row["id"] == f"{SCENE}_withdrawal")
    invalid = withdrawal | change
    if invalid["transition"] is None:
        del invalid["transition"]
    with pytest.raises(ContentSchemaError, match=diagnostic):
        event_rows.install([invalid], scenes)


async def test_scene_removal_waits_for_the_primary_to_close_it(
    authored_release,
    fresh_migrated_db,
    tmp_path,
    monkeypatch,
    capsys,
    rolls,
):
    from _kismet_fate_fixtures import attack

    import event_rows

    scene_id = "fixture_lookout_scene"
    path, watch = "fixture_path", "fixture_watch"
    await apply(fresh_migrated_db)
    await event_rows.load_event_rows()
    h = GnasherHarness()
    await h.prepare((4,), companion=None, location=path, tools=(check, move_player))
    explorer = h.session.current_agent
    monkeypatch.setattr("combat_end._build_handoff_agent", lambda *_: explorer)

    try:
        await h.command(
            "check",
            {
                "roll": {
                    "kind": "discover",
                    "synergy_context": "none",
                    "skill": "nature",
                    "target": "loose stone",
                    "hearing_only": False,
                }
            },
        )
        offer = (await h.command("move_player", {"destination_id": watch}))["scene_encounters"][scene_id]
        await h.command("move_player", {"destination_id": path})
        events = read_catalog(authored_release, "events")
        write_catalog(
            authored_release,
            "events",
            [{**row, "retired": {}} if row.get("scene_id") == scene_id else row for row in events],
        )
        scenes = read_catalog(authored_release, "scenes")
        next(row for row in scenes if row["id"] == scene_id).pop("offer")
        write_catalog(authored_release, "scenes", scenes)
        npcs = read_catalog(authored_release, "npcs")
        next(row for row in npcs if row["id"] == "fixture_guide").pop("scene_reports")
        write_catalog(authored_release, "npcs", npcs)
        await apply(fresh_migrated_db)
        omit(authored_release, "scenes", scene_id)
        write_catalog(authored_release, "events", [row for row in events if row.get("scene_id") != scene_id])

        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            await assert_refusal(
                conn,
                authored_release,
                tmp_path,
                monkeypatch,
                capsys,
                f"scenes.json: {scene_id}: still held (1 player)",
                scene_id,
            )
        finally:
            await conn.close()
        await h.command("move_player", {"destination_id": watch})
        await h.command("enter_mode", offer["entry"])
        state = await h.reload()
        (enemy,) = [p for p in state.participants if p.type == "enemy"]
        enemy.hp_current = 1
        assert state.spatial is not None
        state.spatial["positions"][h.players[0]] = state.spatial["positions"][enemy.id]
        await h.persist()
        await h.command("declare_phase", {"declarations": [attack(h.players[0], enemy.id, "Longsword")]})
        with rolls({20: 19, 8: 5}):
            await h.drain()
        result = h.last_result
        assert result["outcome"] == "victory"
        await apply(fresh_migrated_db)
        assert not await h.pool.fetchval("SELECT EXISTS(SELECT FROM public.scenes WHERE id=$1)", scene_id)
        assert await h.pool.fetchval(
            "SELECT closed FROM public.scene_state WHERE player_id=$1 AND scene_id=$2",
            h.players[0],
            scene_id,
        )
    finally:
        await h.close()
        from catalog_fixtures import load_runtime_catalog_fixtures

        load_runtime_catalog_fixtures()


async def test_scene_offer_and_bound_event_follow_the_pinned_release(fresh_migrated_db, authored_release):
    from catalog_fixtures import load_runtime_catalog_fixtures

    import event_rows

    scene_id = "fixture_lookout_scene"
    encounter = "hollowed_scout"
    watch = "fixture_watch"
    first = await apply(fresh_migrated_db)
    try:
        assert (await capture()).content_release_id == first
        await event_rows.load_event_rows()
        (original,) = event_rows.candidates("phase_resolved", watch, encounter)
        alternate = "Two boots drag slowly over the flagstones."
        replace_row(authored_release, "scenes", scene_id, residue=alternate)
        second = await apply(fresh_migrated_db)
        assert second != first

        await event_rows.load_event_rows()
        assert event_rows.candidates("phase_resolved", watch, encounter) == [original]
        await db.close_all()
        assert (await capture()).content_release_id == second
        await event_rows.load_event_rows()
        (updated,) = event_rows.candidates("phase_resolved", watch, encounter)
        assert updated["scene"]["residue"] == alternate
        assert original["scene"]["residue"] != alternate
    finally:
        load_runtime_catalog_fixtures()


async def test_guest_arrival_does_not_claim_event_for_disconnected_primary(reset_db_pool, monkeypatch):
    pool = await db.get_pool()
    host = await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id=PATH)
    guest = await seed_player(pool, player_id=f"event_{uuid4().hex}", location_id=PATH)
    sd = make_context(host, location_id=PATH, room=make_mock_room()).userdata
    event = authored_event(WATCH, "A shutter bangs.")
    lifecycle, _ = await connect_gate_party(sd, host, guest, monkeypatch)
    lifecycle._on_disconnected(cast(RemoteParticipant, SimpleNamespace(identity=host)))
    generation = await lifecycle.authorize(guest)
    assert generation is not None and sd.present_member_ids == (guest,)
    try:
        async with install_events(event):
            with sd._bind_authenticated_actor(guest, generation, lifecycle.require_authorized):
                away = await game_tools(sd, move_player)("move_player", destination_id=WATCH)
            assert away["moved"] and "authored_events" not in away
            assert not await pool.fetchval(
                "SELECT count(*) FROM public.event_occurrences WHERE event_id=$1", event["id"]
            )
            returning = make_context(host, location_id=WATCH, room=make_mock_room()).userdata
            move = game_tools(returning, move_player)
            await move("move_player", destination_id=PATH)
            arrival = await move("move_player", destination_id=WATCH)
            [cue] = arrival["authored_events"]["cues"]
            assert cue["description"] == event["description"] and cue["recipients"] == [host]
    finally:
        await lifecycle.aclose()
        await pool.execute("DELETE FROM public.players WHERE player_id=ANY($1)", [host, guest])
