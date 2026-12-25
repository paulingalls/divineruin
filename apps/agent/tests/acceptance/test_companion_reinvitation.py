# proof-family: sessions
"""Refused companions rejoin through the voiced invitation and durable player state."""

import json
from contextlib import asynccontextmanager
from functools import partial
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from _prompt_render_fixtures import text_instructions
from acceptance._idle_chatter import player_id_for_companion_chatter
from acceptance._livekit_client import create_microphone_track, unpublish_audio
from acceptance._server import mint_server_jwt, start_server
from acceptance.first_episode_harness import _delete_saved_player, episode, prepare_persisted_player, until
from acceptance.session_limits_harness import ManualClock
from acceptance.test_guidance_ladder import QUEST, start_quest, step
from acceptance.test_leave_summary import join_end, send

import aethos_clock
import db
import db_activity_queries
import db_content_queries
import db_mutations
import db_mutations_companion
import db_queries
import db_quest_queries
import db_relationship_queries
import event_types as E
from companion_profiles import get_companion_profile
from dice import scripted_rolls
from npc_presence import project_refused_companion

# Exercises the authored guild-hall and refusal travel sites.
pytestmark = [pytest.mark.asyncio, pytest.mark.pack_acceptance]

HALL = "accord_guild_hall"
MARKET = "accord_market_square"
ROAD = "greyvale_south_road"
SOFT_LOCATIONS = {"millhaven", "greyvale_ruins_exterior", "greyvale_ruins_entrance"}
LEAD = "There was someone asking about you at the guild hall."
INITIATED = "The player initiated this relationship."


@pytest.fixture
def stub_companion_hydrate_io():
    yield


@pytest.fixture
def stub_creation_companion_grant():
    yield


@pytest.fixture(scope="module")
def server(migrated_db):
    yield from start_server(migrated_db)


def selection(companion_id, option):
    return {"choice_id": f"companion_reinvitation:{companion_id}", "option": option}


async def move(run, destination):
    scene = await run.command("move_player", {"destination_id": destination})
    assert scene["moved"]
    return scene


async def snapshot(run, companion_id):
    player = await db_queries.get_player(run.player_id)
    assert player is not None
    return (
        player,
        await db_relationship_queries.get_companion_relationship(run.player_id, companion_id),
        await db_activity_queries.get_player_activities(run.player_id),
        run.session.userdata.companion,
        len(run.packets(E.SESSION_INIT)),
    )


async def refused(run, action, reason, companion_id):
    before = await snapshot(run, companion_id)
    assert reason in await run.command("select", action, error=True)
    assert await snapshot(run, companion_id) == before


def latest_prompt(run):
    return "\n".join(getattr(item, "text_content", None) or "" for item in run.requests[-1]["chat_ctx"].items)


@asynccontextmanager
async def guest_isolation(run, companion_id, location, *, guest_refused):
    guest_id = run.player_id + "-visitor"
    try:
        if not guest_refused:
            await prepare_persisted_player(guest_id, beat=3)
        guest, events = await run.connect_member(guest_id)
        source, _, publication = await create_microphone_track(guest, sample_rate=16000, channels=1, name="visitor")
        try:
            await until(lambda: any(e["type"] == E.SESSION_INIT for e, _ in events))
            arrival = await move(run, location) if guest_refused else None
            guest_before = await db_queries.get_player(guest_id)
            assert guest_before is not None
            if guest_refused:
                assert guest_before["location_id"] == location
            with patch.object(run, "source", source):
                scene = await run.command("enter_location", {"location_id": location})
                assert companion_id not in json.dumps(scene) and LEAD not in json.dumps(scene)
                nearby = [line for line in latest_prompt(run).splitlines() if line.startswith("[NPCs nearby:")]
                assert all(get_companion_profile(companion_id).name not in line for line in nearby)
                reason = await run.command("query_info", {"kind": "npc", "target_id": companion_id}, error=True)
                assert "not found" in reason
                for option in ("invite", "seek"):
                    await refused(run, selection(companion_id, option), "primary player", companion_id)
            assert await db_queries.get_player(guest_id) == guest_before
            player = await db_queries.get_player(guest_id)
            assert player is not None
            for place in SOFT_LOCATIONS | {HALL}:
                npcs = project_refused_companion(await db_queries.get_npcs_at_location(place), player, place)
                assert (companion_id in {npc["id"] for npc in npcs}) is (guest_refused and place in SOFT_LOCATIONS)
            yield events, arrival
        finally:
            await unpublish_audio(guest, source, publication)
            try:
                await depart(run, guest, guest_id)
            finally:
                await guest.disconnect()
    finally:
        await _delete_saved_player(guest_id)


async def depart(run, guest, guest_id):
    sd = run.session.userdata
    await send(guest)
    await until(lambda: not sd.party.contains(guest_id) and sd.departing_player_id is None)


async def guest_asks_torin(run):
    guest_id = run.player_id + "-hall-guest"
    try:
        await prepare_persisted_player(guest_id)
        await db_mutations.update_player_location(guest_id, HALL)
        guest, _ = await run.connect_member(guest_id)
        try:
            source, _, publication = await create_microphone_track(
                guest, sample_rate=16000, channels=1, name="hall-guest"
            )
            try:
                with patch.object(run, "source", source):
                    torin = await run.command("query_info", {"kind": "npc", "target_id": "guildmaster_torin"})
                assert LEAD not in torin["knowledge"] and "reinvitation_action" not in torin
            finally:
                await unpublish_audio(guest, source, publication)
            await depart(run, guest, guest_id)
        finally:
            await guest.disconnect()
    finally:
        await _delete_saved_player(guest_id)


async def seek_at_hall(run, companion_id, set_aethos_clock):
    scene = await move(run, HALL)
    facts = scene["companion_reinvitation"]
    assert facts["lead"] == LEAD
    seek = facts["action"]
    assert seek == selection(companion_id, "seek")
    await assert_presence(run, companion_id, set())
    await guest_asks_torin(run)
    torin = await run.command("query_info", {"kind": "npc", "target_id": "guildmaster_torin"})
    assert LEAD in torin["knowledge"] and LEAD in latest_prompt(run)
    assert torin["reinvitation_action"] == seek
    await db_mutations.update_player_location(run.player_id, MARKET)
    try:
        stale_scene = await run.command("query_info", {"kind": "npc", "target_id": "guildmaster_torin"})
        assert LEAD not in stale_scene["knowledge"] and "reinvitation_action" not in stale_scene
    finally:
        await db_mutations.update_player_location(run.player_id, HALL)

    holder = "alternate_lead_" + uuid4().hex
    pool = await db.get_pool()
    await pool.execute(
        "INSERT INTO npcs (id, data) SELECT $1, data || jsonb_build_object('id', $1::text) FROM npcs WHERE id = $2",
        holder,
        "guildmaster_torin",
    )
    try:
        alternate = await run.command("query_info", {"kind": "npc", "target_id": holder})
        assert alternate["reinvitation_action"] == seek and LEAD in alternate["knowledge"]
        player = await db_queries.get_player(run.player_id)
        assert player is not None
        scoped = project_refused_companion(await db_queries.get_npcs_at_location(HALL), player, HALL)
        (alternate_scene,) = [npc for npc in scoped if npc["id"] == holder]
        assert alternate_scene["reinvitation"] == {"lead": LEAD, "action": seek}
        await pool.execute(
            "UPDATE npcs SET data=jsonb_set(data, '{schedule}', $2::jsonb) WHERE id=$1",
            holder,
            json.dumps({"00:00-24:00": HALL}),
        )
        set_aethos_clock(23)
        torin = await run.command("query_info", {"kind": "npc", "target_id": "guildmaster_torin"})
        assert LEAD not in torin["knowledge"] and "reinvitation_action" not in torin

    finally:
        await pool.execute("DELETE FROM npcs WHERE id = $1", holder)
    set_aethos_clock(23)
    await run.session.userdata.background.refresh_companion_context()
    hall = await run.command("enter_location", {"location_id": HALL})
    assert hall["companion_reinvitation"] is None
    assert LEAD not in latest_prompt(run)
    torin = await run.command("query_info", {"kind": "npc", "target_id": "guildmaster_torin"})
    assert LEAD not in torin["knowledge"] and "reinvitation_action" not in torin
    await refused(run, seek, "someone with the lead is here", companion_id)

    quarters = await move(run, "torin_quarters")
    player = await db_queries.get_player(run.player_id)
    assert player is not None and player["location_id"] == "torin_quarters"
    assert quarters["companion_reinvitation"]["action"] == seek
    assert quarters["companion_reinvitation"]["lead"] == LEAD
    await until(lambda: LEAD in text_instructions(run.session.current_agent))
    torin = await run.command("query_info", {"kind": "npc", "target_id": "guildmaster_torin"})
    assert torin["reinvitation_action"] == seek and LEAD in torin["knowledge"]
    assert LEAD in latest_prompt(run)

    invite = selection(companion_id, "invite")
    await refused(run, invite, "not present", companion_id)
    before_seek = await snapshot(run, companion_id)
    receipt = await run.command("select", seek)
    assert receipt["player_id"] == run.player_id and not receipt["joined"]
    assert receipt["location_id"] == "torin_quarters" and "guild hall" in receipt["narration"]
    assert get_companion_profile(companion_id).name in receipt["narration"]
    before = await snapshot(run, companion_id)
    assert before[0]["flags"]["companion_refusal"] == {
        "kind": "hard",
        "companion_id": companion_id,
        "asked_at_guild_hall": True,
    }
    assert before[0]["flags"] == {
        **before_seek[0]["flags"],
        "companion_refusal": before[0]["flags"]["companion_refusal"],
    }
    assert before[1:] == before_seek[1:]
    assert "companion_player_initiated" not in before[0]["flags"]
    await refused(run, invite, "not present", companion_id)
    assert (await move(run, HALL))["companion_reinvitation"]["action"] == invite
    next_day = aethos_clock.aethos_day(aethos_clock.now()) + 1
    set_aethos_clock(aethos_clock.dial_instant(next_day, 10 * 60))
    before_repeat = await snapshot(run, companion_id)
    assert (await run.command("select", seek))["joined"] is False
    assert await snapshot(run, companion_id) == before_repeat
    set_aethos_clock(aethos_clock.dial_instant(next_day, 23 * 60))
    await move(run, MARKET)
    remote = await run.command("enter_location", {"location_id": HALL})
    assert companion_id not in json.dumps(remote) and LEAD not in json.dumps(remote)
    await refused(run, seek, "only seek a hard-refused", companion_id)
    await refused(run, invite, "not present", companion_id)
    torin = await run.command("query_info", {"kind": "npc", "target_id": "guildmaster_torin"})
    assert LEAD not in torin["knowledge"] and "reinvitation_action" not in torin
    assert (await move(run, HALL))["companion_reinvitation"]["action"] == invite
    await run.reconnect()
    scene = await run.command("enter_location", {"location_id": HALL})
    assert companion_id in {npc["id"] for npc in scene["npcs"]}
    await assert_presence(run, companion_id, {HALL})


async def end_session(run):
    ended = len(run.packets(E.SESSION_END))
    await send(run.player)
    await until(lambda: len(run.packets(E.SESSION_END)) > ended)
    await join_end(run.session.userdata)


async def assert_presence(run, companion_id, expected):
    present = set()
    player = await db_queries.get_player(run.player_id)
    assert player is not None
    for location_id in await db_content_queries.get_all_locations():
        npcs = await db_queries.get_npcs_at_location(location_id)
        scoped = project_refused_companion(npcs, player, location_id)
        if companion_id in {npc["id"] for npc in scoped}:
            present.add(location_id)
        assert companion_id not in {npc["id"] for npc in npcs}
    assert present == expected


async def joined(run, clock, client, headers, choice, companion_id, invite, guest_events):
    profile = get_companion_profile(companion_id)
    npc = await run.command("query_info", {"kind": "npc", "target_id": companion_id})
    assert npc["name"] == profile.name and npc["reinvitation_action"] == invite
    assert npc["current_location"]["id"] == run.session.userdata.location_id
    assert ("non-verbal" in npc["voice_notes"]) is profile.non_verbal
    assert profile.non_verbal or profile.voice_id in npc["voice_notes"]
    before = await snapshot(run, companion_id)
    assert before[3] is None and run.packets(E.SESSION_INIT)[-1]["companion"] is None
    guest_id = run.player_id + "-visitor"
    guest_before = await db_queries.get_player(guest_id)
    guest_packets = len(guest_events)
    result = await run.command("select", invite)
    assert result["player_id"] == run.player_id and result["companion_id"] == companion_id
    assert result["joined"] and result["refusal_cleared"] and profile.name in result["narration"]
    assert result["player_initiated"] is (choice == "hard")
    await until(lambda: len(run.packets(E.SESSION_INIT)) > before[4])
    after = await snapshot(run, companion_id)
    assert await db_queries.get_player(guest_id) == guest_before
    assert not any(e["type"] == E.SESSION_INIT for e, _ in guest_events[guest_packets:])
    expected_flags = dict(before[0]["flags"])
    del expected_flags["companion_refusal"]
    if choice == "hard":
        expected_flags["companion_player_initiated"] = companion_id
    assert after[0]["flags"] == expected_flags
    assert after[3].id == run.packets(E.SESSION_INIT)[-1]["companion"]["id"] == companion_id
    portrait = run.packets(E.SESSION_INIT)[-1]["portraits"]["companion"]
    assert profile.portrait is not None
    assert portrait["primary"].endswith("/" + profile.portrait.primary)
    assert portrait["alert"].endswith("/" + profile.portrait.alert)
    assert after[1] is not None
    rel = before[1]
    assert rel is not None
    assert after[1]["session_count"] == rel["session_count"] + 1
    assert after[1]["affinity"] == rel["affinity"] and after[1]["session_memories"] == rel["session_memories"]
    assert f"## Companion — {profile.name}" in latest_prompt(run)
    assert (INITIATED in latest_prompt(run)) is (choice == "hard")
    await until(lambda: run.session.current_speech is None and clock.waiting is not None)
    (quest,) = await db_quest_queries.get_active_player_quests(run.player_id)
    stage = quest["stages"][quest["current_stage"]]
    nudge, hint, _ = quest["global_hints"][stage["id"]]
    await step(run, clock, clock.now() + 18, nudge)
    suggestion = await step(run, clock, clock.now() + 18, hint)
    await until(lambda: run.packets(E.COMPANION_CUE))
    assert run.packets(E.COMPANION_CUE)[-1]["voice_id"] == profile.voice_id
    if profile.non_verbal:
        assert f"{profile.name} is non-verbal" in suggestion and f"[{profile.voice_id}," not in suggestion

    await refused(run, invite, "no saved refusal", companion_id)
    await run.reconnect()
    await until(lambda: len(run.packets(E.SESSION_INIT)) > after[4])
    assert run.packets(E.SESSION_INIT)[-1]["companion"]["id"] == companion_id
    assert await db_relationship_queries.get_companion_relationship(run.player_id, companion_id) == after[1]
    scene = await run.command("enter_location", {"location_id": after[0]["location_id"]})
    assert scene.get("companion_reinvitation") is None and companion_id not in {npc["id"] for npc in scene["npcs"]}
    reply = await client.get("/api/catchup", headers=headers)
    assert reply.status_code == 200
    (idle,) = [item for item in reply.json()["items"] if item["type"] == "companion_idle"]
    pool = await db.get_pool()
    profile_row = json.loads(await pool.fetchval("SELECT data FROM companions WHERE id = $1", companion_id))
    assert idle["summary"] in profile_row["idle_chatter"]
    params = {"companion_id": companion_id, "errand_type": "scout", "destination": "millhaven"}
    if choice == "soft":
        await run.command("enter_mode", {"mode": "dispatch", "encounter_id": ""})
        await until(lambda: run.session.current_agent.__class__.__name__ == "DispatchAgent")
        await run.command("begin_activity", {"activity": {"kind": "companion_errand", **params}})
    else:
        reply = await client.post(
            "/api/activities", headers=headers, json={"type": "companion_errand", "parameters": params}
        )
        assert reply.is_success, reply.text
    (activity,) = await db_activity_queries.get_player_activities(run.player_id)
    saved = await db_activity_queries.get_activity(activity["id"])
    assert saved is not None and saved["player_id"] == run.player_id
    assert activity["activity_type"] == "companion_errand"
    assert activity["parameters"]["errand_type"] == "scout" and activity["parameters"]["destination"] == "millhaven"


@pytest.mark.parametrize(
    ("choice", "archetype", "companion_id"),
    [
        ("soft", "warrior", "companion_lira"),
        ("hard", "spy", "companion_sable"),
    ],
)
async def test_reinvitation_journey(
    livekit_server, reset_db_pool, tmp_path, server, monkeypatch, choice, archetype, companion_id, set_aethos_clock
):
    for key, field in (("LIVEKIT_URL", "ws_url"), ("LIVEKIT_API_KEY", "api_key"), ("LIVEKIT_API_SECRET", "api_secret")):
        monkeypatch.setenv(key, livekit_server[field])
    pool = await db.get_pool()
    companion_lines = json.loads(
        await pool.fetchval("SELECT data->'idle_chatter' FROM companions WHERE id = $1", companion_id)
    )
    ambient_lines = json.loads(
        await pool.fetchval("SELECT data->'ambient_idle_chatter' FROM prompt_world WHERE id = 'prompt_world'")
    )
    player_id = player_id_for_companion_chatter(
        len(companion_lines), len(companion_lines) + len(ambient_lines), companion=True
    )
    prepare = partial(prepare_persisted_player, beat=3, archetype=archetype)
    clock = ManualClock()
    with patch("background_process.LimitClock", return_value=clock):
        async with (
            httpx.AsyncClient(base_url=server["base_url"]) as client,
            episode(
                livekit_server,
                tmp_path,
                player_id=player_id,
                prepare=prepare,
                initial_agent="GuidedSceneAgent",
                preserve=True,
            ) as run,
        ):
            await start_quest(run.player_id)
            await db_mutations.set_player_flag(run.player_id, "reinvitation_test_marker", True)
            await db_mutations_companion.upsert_companion_relationship(
                run.player_id,
                companion_id,
                relationship_tier=1,
                session_count=4,
                affinity=12,
                session_memories=["Shared the rain."],
            )
            receipt = await run.command("advance_guided_beat", {"companion_choice": choice})
            assert receipt["companion_refusal"]["companion_id"] == companion_id
            current = await run.command("enter_location", {"location_id": MARKET})
            assert companion_id not in json.dumps(current) and LEAD not in json.dumps(current)
            headers = {"Authorization": "Bearer " + mint_server_jwt(run.player_id)}
            reply = await client.get("/api/catchup", headers=headers)
            assert reply.status_code == 200 and all(item["type"] != "companion_idle" for item in reply.json()["items"])

        if choice == "soft":
            async with episode(
                livekit_server,
                tmp_path,
                player_id=run.player_id + "-visitor",
                prepare=prepare,
                initial_agent="GuidedSceneAgent",
                preserve=True,
            ) as guest:
                receipt = await guest.command("advance_guided_beat", {"companion_choice": "soft"})
                assert receipt["companion_refusal"]["companion_id"] == companion_id
        # The agent's turn tasks inherit a roll scope only if it is open when the episode starts (ADR 0009).
        with scripted_rolls({20: 20}):
            async with (
                httpx.AsyncClient(base_url=server["base_url"]) as client,
                episode(livekit_server, tmp_path, player_id=run.player_id, initial_agent="ExplorationAgent") as fresh,
            ):
                invite = None
                if choice == "soft":
                    hall = await move(fresh, HALL)
                    assert hall.get("companion_reinvitation") is None
                    await refused(fresh, selection(companion_id, "seek"), "only seek a hard-refused", companion_id)
                    await move(fresh, MARKET)
                    await move(fresh, ROAD)
                    location = "millhaven"
                else:
                    await seek_at_hall(fresh, companion_id, set_aethos_clock)
                    location = HALL
                    scene = await fresh.command("enter_location", {"location_id": location})
                    [traveler] = [npc for npc in scene["npcs"] if npc["id"] == companion_id]
                    assert traveler["voice_id"] is None, "A non-verbal companion must not be given a dialogue tag"
                    invite = scene["companion_reinvitation"]["action"]
                async with guest_isolation(fresh, companion_id, location, guest_refused=choice == "soft") as (
                    guest_events,
                    arrival,
                ):
                    if choice == "soft":
                        assert arrival is not None
                        invite = arrival["companion_reinvitation"]["action"]
                        assert invite == selection(companion_id, "invite")
                        assert companion_id in {npc["id"] for npc in arrival["npcs"]}
                        await assert_presence(fresh, companion_id, SOFT_LOCATIONS)
                        await move(fresh, ROAD)
                        await refused(fresh, invite, "not present", companion_id)
                        await move(fresh, "millhaven")
                        await refused(fresh, selection("companion_sable", "invite"), "saved companion", companion_id)
                        for stage in (2, 3):
                            await fresh.command("update_quest", {"quest_id": QUEST, "new_stage_id": stage})
                        await move(fresh, "greyvale_wilderness_north")
                        for location in ("greyvale_ruins_exterior", "greyvale_ruins_entrance"):
                            scene = await move(fresh, location)
                            assert scene["companion_reinvitation"]["action"] == invite
                            assert companion_id in {npc["id"] for npc in scene["npcs"]}
                            await fresh.command("enter_location", {"location_id": location})
                            assert invite["choice_id"] in latest_prompt(fresh)
                        for skill, target, found in (
                            ("investigation", "fallen shelf", "ruins_journal_fragment"),
                            ("arcana", "archway", "veythar_seal_mark"),
                        ):
                            roll = {
                                "kind": "discover",
                                "skill": skill,
                                "target": target,
                                "hearing_only": False,
                                "synergy_context": "none",
                            }
                            assert (await fresh.command("check", {"roll": roll}))["element_id"] == found
                        await fresh.command("update_quest", {"quest_id": QUEST, "new_stage_id": 5})
                        inner = await move(fresh, "greyvale_ruins_inner")
                        assert inner.get("companion_reinvitation") is None and companion_id not in {
                            npc["id"] for npc in inner["npcs"]
                        }
                        assert (await move(fresh, "greyvale_ruins_entrance"))["companion_reinvitation"][
                            "action"
                        ] == invite
                    assert invite is not None
                    await joined(fresh, clock, client, headers, choice, companion_id, invite, guest_events)
                if choice == "hard":
                    await end_session(fresh)
