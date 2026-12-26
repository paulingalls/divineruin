# proof-family: sessions
"""A voiced companion choice survives the room and the session."""

from unittest.mock import patch

import httpx
import pytest
from acceptance._livekit_client import create_microphone_track, unpublish_audio
from acceptance._server import mint_server_jwt, start_server
from acceptance.first_episode_harness import _delete_saved_player, episode, prepare_persisted_player, until
from acceptance.session_limits_harness import ManualClock
from acceptance.test_guidance_ladder import JOURNAL, NUDGE, POINTER, QUEST, SUGGESTION, queued, start_quest, step

import db
import db_activity_queries
import db_mutations
import db_queries
import db_quest_queries
import db_relationship_queries
import event_types as E
from dice import scripted_rolls
from rules_engine import XP_FOR_LEVEL

# Exercises first-share companion assignment and refusal.
pytestmark = [pytest.mark.asyncio, pytest.mark.pack_acceptance]


@pytest.fixture
def stub_companion_hydrate_io():
    yield


@pytest.fixture
def stub_creation_companion_grant():
    yield


@pytest.fixture(scope="module")
def server(migrated_db):
    yield from start_server(migrated_db)


@pytest.mark.parametrize(
    ("choice", "archetype", "companion_id"),
    [("soft", "warrior", "companion_lira"), ("hard", "spy", "companion_sable")],
)
async def test_refusal_survives_reentry(
    livekit_server, reset_db_pool, tmp_path, server, choice, archetype, companion_id
):
    async def prepare_hard_refusal(player_id: str) -> None:
        await prepare_persisted_player(player_id, beat=3, archetype="warrior")
        pool = await db.get_pool()
        await pool.execute(
            "UPDATE players SET data=jsonb_set(data, '{companion,assigned_id}', to_jsonb($2::text)) WHERE player_id=$1",
            player_id,
            companion_id,
        )

    prepare = prepare_hard_refusal if choice == "hard" else None
    async with (
        httpx.AsyncClient(base_url=server["base_url"]) as client,
        episode(livekit_server, tmp_path, prepare=prepare, initial_agent="GuidedSceneAgent", preserve=True) as run,
    ):
        player_id = run.player_id
        if prepare is None:
            for category, value in (("class", archetype), ("name", "Vale")):
                await run.command("set_creation_choice", {"category": category, "value": value})
            await run.command("finalize_character", {})
            await until(lambda: run.instructed("deliver Beat 1: the Arrival"))
            for beat in ("market", "companion_meeting"):
                assert (await run.command("advance_guided_beat", {}))["beat_id"] == beat

        await start_quest(player_id)
        await db_mutations.set_player_flag(player_id, "refusal_test_marker", True)
        relationship = await db_relationship_queries.get_companion_relationship(player_id, companion_id)
        assert (relationship is None) is (prepare is not None)
        initial = len(run.packets(E.SESSION_INIT))
        args = {
            "kind": "companion_errand",
            "companion_id": companion_id,
            "errand_type": "scout",
            "destination": "millhaven",
        }
        parameters = {key: value for key, value in args.items() if key != "kind"}
        headers = {"Authorization": "Bearer " + mint_server_jwt(player_id)}
        payload = {"type": "companion_errand", "parameters": parameters}
        if prepare is not None:
            reply = await client.post("/api/activities", headers=headers, json=payload)
            assert reply.status_code == 400 and "has not met" in reply.json()["error"]

        result = await run.command("advance_guided_beat", {"companion_choice": choice})
        refusal = {"kind": choice, "companion_id": companion_id}
        saved = await db_queries.get_player(player_id)
        assert saved is not None and saved["flags"]["companion_refusal"] == refusal
        assert saved["flags"]["companion_met"] is True and saved["flags"]["refusal_test_marker"] is True
        assert result["guided_scene_complete"] and result["companion_refusal"] == refusal
        assert "did not join" in result["narration"]
        await until(lambda: len(run.packets(E.SESSION_INIT)) > initial)
        assert run.session.current_agent.__class__.__name__ == "ExplorationAgent"
        assert run.session.userdata.companion is None
        assert_snapshot(run)
        assert any(
            "did not join" in (getattr(item, "text_content", None) or "")
            for item in run.session.current_agent.chat_ctx.items
        )

        initial = len(run.packets(E.SESSION_INIT))
        await run.reconnect()
        await until(lambda: len(run.packets(E.SESSION_INIT)) > initial)
        assert_snapshot(run)
        assert run.session.userdata.companion is None
        assert await db_relationship_queries.get_companion_relationship(player_id, companion_id) == relationship

        activities = await db_activity_queries.get_player_activities(player_id)
        await run.command("enter_mode", {"mode": "dispatch", "encounter_id": ""})
        await until(lambda: run.session.current_agent.__class__.__name__ == "DispatchAgent")
        reason = await run.command("begin_activity", {"activity": args}, error=True)
        assert "declined their companion" in reason
        reply = await client.post("/api/activities", headers=headers, json=payload)
        assert reply.status_code == 400 and "declined their companion" in reply.json()["error"]
        assert await db_activity_queries.get_player_activities(player_id) == activities == []
        reply = await client.get("/api/catchup", headers=headers)
        assert reply.status_code == 200 and all(item["type"] != "companion_idle" for item in reply.json()["items"])

        if choice == "soft":
            control = player_id + "-accepted"
            try:
                await prepare_persisted_player(control, archetype=archetype)
                control_headers = {"Authorization": "Bearer " + mint_server_jwt(control)}
                reply = await client.get("/api/catchup", headers=control_headers)
                assert reply.status_code == 200 and any(
                    item["type"] == "companion_idle" for item in reply.json()["items"]
                )
            finally:
                await _delete_saved_player(control)

    clock = ManualClock()
    # The agent's turn tasks inherit a roll scope only if it is open when the episode starts (ADR 0009).
    with patch("background_process.LimitClock", return_value=clock), scripted_rolls({20: 20}):
        async with episode(livekit_server, tmp_path, player_id=player_id, initial_agent="ExplorationAgent") as fresh:
            assert fresh.session.userdata.companion is None
            assert_snapshot(fresh)
            restored = await db_queries.get_player(player_id)
            assert restored is not None and restored["flags"]["companion_refusal"] == refusal
            assert await db_relationship_queries.get_companion_relationship(player_id, companion_id) == relationship
            await until(lambda: fresh.session.current_speech is None and clock.waiting is not None)
            for deadline, expected in ((18, NUDGE), (36, POINTER), (54, JOURNAL)):
                await step(fresh, clock, deadline, expected)
            await clock.advance_to(90)
            await until(lambda: clock.waiting is not None and clock.waiting > 90)
            assert len(fresh.speeches) == 3 and not queued(fresh, SUGGESTION)
            assert not fresh.packets(E.COMPANION_CUE)
            assert fresh.instructed("There is no companion in the party.")
            assert not fresh.instructed("SESSION COMPANION —") and not fresh.instructed("## Companion —")

            if choice == "soft":
                async with db.transaction() as conn:
                    await db_mutations.update_player_xp(
                        player_id,
                        XP_FOR_LEVEL[20] - 50,
                        19,
                        conn=conn,
                        award=("fixture", XP_FOR_LEVEL[20] - 50 - restored.get("xp", 0), restored.get("level", 1)),
                    )
                result = await fresh.command("update_quest", {"quest_id": QUEST, "new_stage_id": 1})
                player = await db_queries.get_player(player_id)
                assert player is not None and player["level"] == 20 and player["xp"] == XP_FOR_LEVEL[20]
                assert result["milestone_grants"] and all(
                    "Legendary Companion" not in grant["name"] for grant in result["milestone_grants"]
                )
                await exercise_artifact_choice(fresh, clock, companion_id)
            else:
                guest_id = player_id + "-unmet"
                try:
                    await prepare_persisted_player(guest_id, beat=3, archetype=archetype)
                    guest, _ = await fresh.connect_member(guest_id)
                    source, _, publication = await create_microphone_track(
                        guest, sample_rate=16000, channels=1, name="unmet-guest"
                    )
                    try:
                        await fresh.command("enter_mode", {"mode": "dispatch", "encounter_id": ""})
                        await until(lambda: fresh.session.current_agent.__class__.__name__ == "DispatchAgent")
                        with patch.object(fresh, "source", source):
                            reason = await fresh.command("begin_activity", {"activity": args}, error=True)
                        assert "has not met" in reason
                        assert await db_activity_queries.get_player_activities(guest_id) == []
                    finally:
                        await unpublish_audio(guest, source, publication)
                finally:
                    await _delete_saved_player(guest_id)


def assert_snapshot(run):
    packet = run.packets(E.SESSION_INIT)[-1]
    assert packet["companion"] is None and packet["portraits"]["companion"] is None
    (quest,) = [quest for quest in packet["quests"] if quest["quest_id"] == QUEST]
    assert quest["stages"][0]["objective"] and quest["hints"] == []


async def exercise_artifact_choice(run, clock, companion_id):
    for destination in ("greyvale_south_road", "millhaven"):
        assert (await run.command("move_player", {"destination_id": destination}))["moved"]
    assert run.instructed("Region: Wilderness")
    for stage in (2, 3):
        await run.command("update_quest", {"quest_id": QUEST, "new_stage_id": stage})
    for destination in ("greyvale_wilderness_north", "greyvale_ruins_exterior", "greyvale_ruins_entrance"):
        assert (await run.command("move_player", {"destination_id": destination}))["moved"]
    await until(lambda: "Region: Dungeon" in run.session.current_agent.instructions)
    for skill, target, found in (
        ("investigation", "fallen shelf", "ruins_journal_fragment"),
        ("arcana", "archway", "veythar_seal_mark"),
    ):
        args = {
            "kind": "discover",
            "skill": skill,
            "target": target,
            "hearing_only": False,
            "synergy_context": "none",
        }
        assert (await run.command("check", {"roll": args}))["element_id"] == found
    assert run.instructed("Region: Dungeon") and not run.instructed("SESSION COMPANION —")
    await run.command("update_quest", {"quest_id": QUEST, "new_stage_id": 5})
    arrival = await run.command("move_player", {"destination_id": "greyvale_ruins_inner"})
    (reveal,) = arrival["quest_updates"]
    assert reveal["new_stage"] == 6 and "companion" not in reveal["objective"].lower()
    await until(lambda: run.packets(E.QUEST_UPDATED)[-1]["new_stage"] == 6)
    assert run.packets(E.QUEST_UPDATED)[-1]["members"][run.player_id]["objective"] == reveal["objective"]
    await until(lambda: 'option_id="keep_artifact"' in run.session.current_agent.instructions)
    assert 'option_id="show_companion"' not in run.session.current_agent.instructions
    assert "The Greyvale Anomaly: Decide what to do with the artifact." in run.session.current_agent.instructions
    disposition = await db_relationship_queries.get_npc_disposition(companion_id, run.player_id)
    args = {"quest_id": QUEST, "new_stage_id": 7}
    reason = await run.command("update_quest", {**args, "option_id": "show_companion"}, error=True)
    assert "declined their companion" in reason
    assert run.instructed("quest step: The Greyvale Anomaly: Decide what to do with the artifact.")
    await until(lambda: run.session.current_speech is None and clock.waiting is not None)
    for level in ("using this nudge", "Give this direct pointer", JOURNAL):
        assert "companion" not in (await step(run, clock, clock.now() + 18, level)).lower()
    assert not await db_quest_queries.get_player_flag(run.player_id, "companion_knows_artifact")
    assert await db_relationship_queries.get_npc_disposition(companion_id, run.player_id) == disposition
    assert (await run.command("update_quest", {**args, "option_id": "keep_artifact"}))["new_stage"] == 7
    assert await db_quest_queries.get_player_flag(run.player_id, "player_has_veythar_artifact")
