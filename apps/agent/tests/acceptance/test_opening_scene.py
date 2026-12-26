# proof-family: sessions
"""Guided progress across rooms and concurrent primary sessions."""

import asyncio

import pytest
from acceptance._livekit_client import aclose_room, connect_room, mint_access_token, wait_for_peer
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.play_event_rows import ledger_rows
from livekit.agents.llm import FunctionTool

import db
import db_queries
import db_relationship_queries
import event_types as E

pytestmark = [pytest.mark.asyncio, pytest.mark.pack_acceptance]


@pytest.fixture
def stub_companion_hydrate_io():
    yield


@pytest.fixture
def stub_creation_companion_grant():
    yield


@pytest.mark.parametrize("beat", [3, 4, 5])
async def test_persisted_guided_startup(livekit_server, reset_db_pool, tmp_path, beat):
    import db_relationship_queries
    from exploration_agent import ExplorationAgent

    companion_id = "companion_sable" if beat == 4 else "companion_lira"

    async def prepare(player_id: str) -> None:
        await prepare_persisted_player(player_id, beat, companion=companion_id)
        pool = await db.get_pool()
        if beat == 4:
            await pool.execute(
                "UPDATE players SET data=jsonb_set(data, '{companion,assigned_id}', to_jsonb($2::text)) WHERE player_id=$1",
                player_id,
                companion_id,
            )
        else:
            await pool.execute("UPDATE players SET data=data-'companion' WHERE player_id=$1", player_id)

    expected = "GuidedSceneAgent" if beat == 3 else "ExplorationAgent"
    async with episode(livekit_server, tmp_path, prepare=prepare, initial_agent=expected) as run:
        # Gameplay startup also sends a host snapshot through PartyLifecycle.
        snapshot_count = 1 if beat == 3 else 2
        await until(lambda: len(run.packets(E.SESSION_INIT)) >= snapshot_count)
        for snapshot in run.packets(E.SESSION_INIT):
            assert snapshot["character"]["player_id"] == run.player_id
            assert snapshot["world_state"]["time"] == "morning"
            assert snapshot["companion"]["id"] == companion_id
        saved = await db_queries.get_player(run.player_id)
        assert saved is not None
        assert saved["session_count"] == 8
        assert saved["companion"]["assigned_id"] == companion_id
        state = run.session.userdata
        assert state.location_id == "accord_market_square"
        if beat > 3:
            active = run.session.current_agent
            assert isinstance(active, ExplorationAgent)
            assert active._agent_type == "city" and active._initial_location == "accord_market_square"
        relationship = await db_relationship_queries.get_companion_relationship(run.player_id, companion_id)
        if beat == 3:
            assert run.guided_agent.beat_id == "companion_meeting"
            assert state.companion is None and relationship is None
            prompt = run.session.current_agent.instructions
            assert isinstance(prompt, str)
            assert "Lira" in prompt
        else:
            assert "flags" not in run.packets(E.SESSION_INIT)[0]["character"]
            assert relationship is not None
            assert state.companion is not None
            assert state.companion.id == companion_id
            assert state.companion.session_count == relationship["session_count"] == 5
            assert state.companion.affinity == relationship["affinity"] == 12
            assert state.companion.session_memories == relationship["session_memories"] == ["Shared the rain."]
        if beat == 4:
            before = len(run.packets(E.SESSION_INIT))
            await run.reconnect()
            await until(lambda: len(run.packets(E.SESSION_INIT)) > before)
            assert run.packets(E.SESSION_INIT)[-1]["companion"]["id"] == companion_id


async def _create(run) -> None:
    await run.command("set_creation_choice", {"category": "class", "value": "warrior"})
    await run.command("set_creation_choice", {"category": "name", "value": "Vale"})
    await run.command("finalize_character", {})
    await until(lambda: run.instructed("deliver Beat 1: the Arrival"))


async def _progress(player_id: str) -> tuple[str, bool]:
    pool = await db.get_pool()
    row = await pool.fetchrow(
        "SELECT outcome, closed FROM public.scene_state WHERE player_id=$1 AND scene_id='opening'", player_id
    )
    assert row is not None
    return row["outcome"], row["closed"]


async def test_opening_resumes_all_three_objectives(livekit_server, reset_db_pool, tmp_path):
    async with episode(livekit_server, tmp_path, preserve=True) as created:
        await _create(created)
        tools = created.guided_agent.tools
        assert len(tools) == 5
        assert {tool.info.name for tool in tools if isinstance(tool, FunctionTool)} == {
            "enter_location",
            "query_info",
            "check",
            "record_story_moment",
            "advance_guided_beat",
        }
        player_id = created.player_id
    for beat_id, next_id in (("arrival", "market"), ("market", "companion_meeting"), ("companion_meeting", None)):
        async with episode(
            livekit_server,
            tmp_path,
            player_id=player_id,
            preserve=next_id is not None,
            initial_agent="GuidedSceneAgent",
        ) as run:
            assert await _progress(player_id) == (beat_id, False)
            assert run.guided_agent.beat_id == beat_id
            if beat_id == "arrival":
                await until(lambda: run.instructed("deliver Beat 1: the Arrival"))
                error = await run.command("advance_guided_beat", {"companion_choice": "soft"}, error=True)
                assert "at the companion meeting" in error
                assert await _progress(player_id) == (beat_id, False)
            else:
                assert not run.instructed("deliver Beat 1: the Arrival")
            speech_at = run.session.userdata.last_player_speech_time
            result = await run.command("advance_guided_beat", {} if next_id else {"companion_choice": "accept"})
            assert run.session.userdata.last_player_speech_time > speech_at
            assert run.instructed(f"You started at {beat_id}.")
            assert not run.instructed("declined the companion")
            if next_id:
                assert result["objective"]["id"] == next_id
            else:
                assert result["guided_scene_complete"] is True
                assert await _progress(player_id) == (beat_id, True)


async def test_opening_progress_is_owned_by_the_room_primary(livekit_server, reset_db_pool, tmp_path):
    async with episode(livekit_server, tmp_path, preserve=True) as guest:
        await _create(guest)
        await guest.command("advance_guided_beat", {})
        guest_id = guest.player_id
    async with episode(livekit_server, tmp_path, preserve=True) as host:
        await _create(host)
        token = mint_access_token(
            api_key=livekit_server["api_key"],
            api_secret=livekit_server["api_secret"],
            room_name=host.player_id,
            identity=guest_id,
        )
        room = await connect_room(livekit_server["ws_url"], token)
        try:
            await wait_for_peer(room, identity="episode-agent")
            host_room = host.session.userdata.room
            assert host_room is not None
            await wait_for_peer(host_room, identity=guest_id)
            before = await db_queries.get_player(guest_id)
            relationship = await db_relationship_queries.get_companion_relationship(guest_id, "companion_lira")
            for args in ({}, {}, {"companion_choice": "soft"}):
                await host.command("advance_guided_beat", args)
                assert await _progress(guest_id) == ("market", False)
                assert await db_queries.get_player(guest_id) == before
                assert (
                    await db_relationship_queries.get_companion_relationship(guest_id, "companion_lira") == relationship
                )
        finally:
            await aclose_room(room)
    async with episode(livekit_server, tmp_path, player_id=guest_id, initial_agent="GuidedSceneAgent") as guest:
        assert guest.guided_agent.beat_id == "market"
    async with episode(livekit_server, tmp_path, player_id=host.player_id, initial_agent="ExplorationAgent"):
        pass


async def test_failed_scene_start_rolls_back_creation(livekit_server, reset_db_pool, tmp_path, monkeypatch):
    import scene_state

    def fail_start(*args, **kwargs):
        raise RuntimeError("injected opening start failure")

    async with episode(livekit_server, tmp_path) as run:
        await run.command("set_creation_choice", {"category": "class", "value": "warrior"})
        await run.command("set_creation_choice", {"category": "name", "value": "Vale"})
        with monkeypatch.context() as patch:
            patch.setattr(scene_state, "transition", fail_start)
            reason = await run.command("finalize_character", {}, error=True)
        assert "Failed to save character" in reason
        assert await db_queries.get_player(run.player_id) is None
        assert not run.packets(E.SESSION_INIT)
        await run.command("finalize_character", {})
        assert await _progress(run.player_id) == ("arrival", False)
        pool = await db.get_pool()
        async with asyncio.timeout(1):
            while len(events := await ledger_rows(pool, run.player_id, "tool")) < 4:
                await asyncio.sleep(0.01)
        assert [event["outcome"] for _, event in events if event["name"] == "finalize_character"] == ["raised", "ok"]


async def test_stale_room_cannot_advance_a_different_open_beat(livekit_server, reset_db_pool, tmp_path):
    async with episode(livekit_server, tmp_path) as first:
        await _create(first)
        async with episode(
            livekit_server,
            tmp_path,
            player_id=first.player_id,
            room_name=first.player_id + "-stale",
            initial_agent="GuidedSceneAgent",
            preserve=True,
        ) as stale:
            await first.command("advance_guided_beat", {})
            reason = await stale.command("advance_guided_beat", {}, error=True)
            assert "Guided scene progress has changed" in reason
            assert await _progress(first.player_id) == ("market", False)
