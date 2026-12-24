"""First-episode sessions through the product entrypoint and real room transport."""

import asyncio
import json
import time
import uuid
import wave
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from _test_steps import HANG_LIMIT, TestSteps
from acceptance._livekit_client import (
    CleanupStack,
    aclose_audio,
    aclose_room,
    cancel_and_await,
    connect_room,
    create_microphone_track,
    mint_access_token,
    play_audio_frames,
    register_data_packet_collector,
    unpublish_audio,
    wait_for_peer,
)
from acceptance.completed_tool_outputs import completed_tool_outputs
from acceptance.multiplayer_voice._harness import PLAYER_TWO_SPEECH
from acceptance.multiplayer_voice.test_guest_leaves import ToneTTS
from acceptance.voice_condition_harness import CommandSTT, ScenarioModel
from livekit import rtc
from livekit.agents import AgentSession, llm
from livekit.agents.testing import fake_job_context
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS

import agent
import db
import db_queries
import event_types as E
from release_pin import latest_content_release
from session_data import SessionData


class EpisodeStream(llm.LLMStream):
    def __init__(self, model, *, no_tools, **kwargs):
        super().__init__(model, **kwargs)
        self.model, self.no_tools = model, no_tools

    async def _run(self):
        model = self.model
        for item in completed_tool_outputs(self._chat_ctx, model.calls):
            model.receipts[item.call_id] = item
        command_index = len(model.calls)
        queued_at = model.spoken_command_queued_at.get(command_index)
        # LiveKit can prepare a background reply before the player's audio arrives.
        if (
            not self.no_tools
            and command_index < len(model.commands)
            and (
                queued_at is None
                or any(
                    message.role == "user" and message.created_at >= queued_at for message in self._chat_ctx.messages()
                )
            )
        ):
            name, arguments = model.commands[command_index]
            call_id = uuid.uuid4().hex
            preamble = model.preamble if not model.calls else None
            model.calls[call_id] = name
            delta = llm.ChoiceDelta(
                role="assistant",
                content=preamble,
                tool_calls=[
                    llm.FunctionToolCall(
                        name=name,
                        arguments=json.dumps(arguments),
                        call_id=call_id,
                    )
                ],
            )
        else:
            model.narrated = True
            content = model.render(self._chat_ctx) if model.render is not None else "The mist stirs around you."
            if model.fragment_narration:
                for character in content:
                    delta = llm.ChoiceDelta(role="assistant", content=character)
                    self._event_ch.send_nowait(llm.ChatChunk(id=uuid.uuid4().hex, delta=delta))
                return
            delta = llm.ChoiceDelta(role="assistant", content=content)
        self._event_ch.send_nowait(llm.ChatChunk(id=uuid.uuid4().hex, delta=delta))


class EpisodeModel(ScenarioModel):
    fragment_narration = False
    preamble: str | None = None
    render: Callable[[llm.ChatContext], str] | None = None

    def __init__(
        self,
        commands: list[tuple[str, dict[str, Any]]],
        *,
        checkpoint: Callable[[int, llm.FunctionCallOutput], Awaitable[None]] | None = None,
    ) -> None:
        super().__init__(commands, checkpoint=checkpoint)
        self.spoken_command_queued_at: dict[int, float] = {}

    def chat(self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, tool_choice=None, **kwargs):
        return EpisodeStream(
            self, no_tools=tool_choice == "none", chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options
        )


async def close_setup_clients() -> None:
    if db.pinned_content_release() is None and await latest_content_release(await db.get_pool()) is not None:
        await db.close_all()


async def until(predicate, describe: Callable[[], str] | None = None):
    try:
        async with asyncio.timeout(HANG_LIMIT):
            while not predicate():
                await asyncio.sleep(0.02)
    except TimeoutError as exc:
        if describe is None:
            raise
        raise TimeoutError(describe()) from exc


class Episode:
    session: AgentSession[SessionData]
    player: rtc.Room
    source: rtc.AudioSource | None
    reconnect: Callable[[], Awaitable[None]]
    connect_member: Callable[[str], Awaitable[tuple[rtc.Room, list]]]

    def __init__(self) -> None:
        self.player_id = f"episode-{uuid.uuid4().hex}"
        self.model = EpisodeModel([])
        self.requests = []
        self.events = []
        self.stt = CommandSTT()
        self.speeches = []

    def make_session(self, _model, userdata: SessionData, **session_options):
        if self.model.fragment_narration:
            session_options.setdefault("tts_text_transforms", None)
        self.session = AgentSession(
            userdata=userdata,
            stt=self.stt,
            llm=self.model,
            tts=ToneTTS(),
            turn_detection="stt",
            min_endpointing_delay=0.01,
            **session_options,
        )
        return self.session

    async def turn(self, name, **arguments):
        await until(lambda: self.session.current_speech is None)
        self.model.narrated = False
        self.model.spoken_command_queued_at[len(self.model.commands)] = time.time()
        self.model.commands.append((name, arguments))
        self.stt.epoch += 1
        assert self.source is not None
        await play_audio_frames(self.source, PLAYER_TWO_SPEECH.frames()[:150])
        await until(lambda: len(self.model.receipts) == len(self.model.commands), self.stalled_turn)
        if self.model.failure:
            raise self.model.failure
        await asyncio.sleep(0.1)
        receipt = list(self.model.receipts.values())[-1]
        assert receipt.name == name and receipt.output.strip()
        return receipt

    def stalled_turn(self) -> str:
        # A bare TimeoutError under machine load names neither the command nor the session state.
        name, arguments = self.model.commands[-1]
        return (
            f"no receipt for {name}({arguments}) after 25s: commands={len(self.model.commands)} "
            f"receipts={[r.name for r in self.model.receipts.values()][-3:]} stt_epoch={self.stt.epoch} "
            f"agent={type(self.session.current_agent).__name__} speaking={self.session.current_speech is not None} "
            f"requests={len(self.requests)} calls={len(self.model.calls)}"
        )

    async def command(self, name: str, arguments: dict, *, error: bool = False) -> Any:
        receipt = await self.turn(name, **arguments)
        assert receipt.is_error is error, receipt.output
        return receipt.output if error else json.loads(receipt.output)

    def instructed(self, text):
        return any(
            text in (getattr(item, "text_content", None) or "")
            for request in self.requests
            for item in request["chat_ctx"].items
        )

    def packets(self, event_type):
        return [event for event, sender in self.events if event["type"] == event_type and sender == "episode-agent"]


async def prepare_persisted_player(
    player_id: str,
    beat: int = 4,
    *,
    archetype: str = "warrior",
    location: str = "accord_market_square",
    companion: str = "companion_lira",
) -> None:
    import db_mutations
    import db_mutations_companion
    from creation_rules import build_character_data

    data = build_character_data("Vale", "human", archetype, "kaelen", "", created_at=datetime.now(UTC))
    data["session_count"] = 7
    data["location_id"] = location
    await db_mutations.create_player(player_id, None, data)
    await db_mutations.set_player_flag(player_id, "onboarding_beat", beat)
    if beat > 3:
        await db_mutations.set_player_flag(player_id, "companion_met", True)
        await db_mutations_companion.upsert_companion_relationship(
            player_id,
            companion,
            relationship_tier=1,
            session_count=4,
            affinity=12,
            session_memories=["Shared the rain."],
        )


async def _delete_saved_player(player_id: str) -> None:
    pool = await db.get_pool()
    try:
        await pool.execute("DELETE FROM companion_relationships WHERE player_id = $1", player_id)
    finally:
        await pool.execute("DELETE FROM players WHERE player_id = $1", player_id)


async def assert_episode_guest_join_snapshot(server: dict[str, str], tmp_path: Path) -> None:
    guest = f"episode-{uuid.uuid4().hex}"
    async with CleanupStack() as cleanup:
        await cleanup.defer_async(_delete_saved_player, guest)
        async with episode(server, tmp_path, prepare=prepare_persisted_player, initial_agent="ExplorationAgent") as run:
            await prepare_persisted_player(guest)
            _, packets = await run.connect_member(guest)
            await until(lambda: any(event["type"] == E.SESSION_INIT for event, _ in packets))
            snapshot = next(
                event for event, sender in packets if event["type"] == E.SESSION_INIT and sender == "episode-agent"
            )
            assert snapshot["character"]["player_id"] == guest
            time = snapshot["world_state"]["time"]
            assert time == "morning", time


@asynccontextmanager
async def episode(
    server,
    tmp_path,
    *,
    prepare=None,
    initial_agent="CreationAgent",
    reload_companions=False,
    player_id=None,
    room_name=None,
    preserve=False,
    tts_factory: Callable[..., ToneTTS] | None = None,
    fragment_narration: bool = False,
):
    run = Episode()
    run.model.fragment_narration = fragment_narration
    if player_id is not None:
        run.player_id = player_id
    if player_id is None:
        assert await db_queries.get_player(run.player_id) is None
    if prepare is not None:
        await prepare(run.player_id)
    await close_setup_clients()
    if reload_companions:
        from companion_profiles import set_companion_profiles

        set_companion_profiles({})
    room_name = room_name or run.player_id

    async def connect(identity, listening_room: rtc.Room | None = None):
        token = mint_access_token(
            api_key=server["api_key"], api_secret=server["api_secret"], room_name=room_name, identity=identity
        )
        if listening_room is not None:
            await listening_room.connect(server["ws_url"], token)
            return listening_room
        return await connect_room(server["ws_url"], token)

    steps = TestSteps()
    with steps.step("connect player"):
        player = run.player = await connect(run.player_id)
    with steps.step("connect episode agent"):
        room = await connect("episode-agent")
    queue = asyncio.Queue()
    unregister: Callable[[], None] | None = register_data_packet_collector(player, topic="game_events", queue=queue)
    publication: rtc.LocalTrackPublication | None
    run.source, _track, publication = await create_microphone_track(
        player,
        sample_rate=16000,
        channels=1,
        name="episode-voice",
    )
    clip = tmp_path / "prologue.wav"
    with wave.open(str(clip), "wb") as audio:
        audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        audio.writeframes(b"\0\0" * 2400)
    from background_process import BackgroundProcess

    queue_speech = BackgroundProcess._queue_speech

    def capture_speech(background, priority, instructions, **kwargs):
        run.speeches.append((priority, instructions))
        queue_speech(background, priority, instructions, **kwargs)

    chat = run.model.chat

    def capture(**kwargs):
        run.requests.append(kwargs)
        return chat(**kwargs)

    async def receive(queue=queue, events=run.events):
        while True:
            payload, sender = await queue.get()
            events.append((json.loads(payload), sender))

    async def reconnect():
        nonlocal player, publication, unregister
        owner = run.session.userdata.reconnection_owner
        assert owner is not None
        source, run.source = run.source, None
        old_publication, publication = publication, None
        async with CleanupStack() as cleanup:
            await cleanup.defer_async(aclose_room, player)
            assert source is not None and old_publication is not None
            await cleanup.defer_async(unpublish_audio, player, source, old_publication)
            if unregister is not None:
                off, unregister = unregister, None
                off()
        await until(lambda: owner.is_disconnected(run.player_id))
        player = run.player = rtc.Room()
        unregister = register_data_packet_collector(player, topic="game_events", queue=queue)
        await connect(run.player_id, player)
        run.source, _, publication = await create_microphone_track(
            player, sample_rate=16000, channels=1, name="episode-voice"
        )
        await until(lambda: not owner.is_disconnected(run.player_id))

    added_members = []

    async def connect_member(identity):
        member = await connect(identity)
        events = []
        packets = asyncio.Queue()
        off = register_data_packet_collector(member, topic="game_events", queue=packets)
        task = asyncio.create_task(receive(packets, events))
        added_members.append((member, off, task))
        owner = run.session.userdata.multiplayer_owner
        assert owner is not None
        lifecycle = owner.lifecycle
        await until(
            lambda: (
                (generation := lifecycle.current_generation(identity)) is not None
                and lifecycle.is_authorized(identity, generation)
            )
        )
        return member, events

    run.connect_member = connect_member
    run.reconnect = reconnect
    receiver = asyncio.create_task(receive())
    preserve_for_followup = False

    with (
        patch("agent._make_agent_session", side_effect=run.make_session),
        patch.object(BackgroundProcess, "_queue_speech", capture_speech),
        patch("base_agent._make_tts", side_effect=tts_factory, return_value=ToneTTS()),
        patch("session_startup.deepgram.STT", return_value=run.stt),
        patch("prologue.PROLOGUE_PATH", str(clip)),
        patch.object(run.model, "chat", side_effect=capture),
        patch("session_summary._call_llm_summary", new_callable=AsyncMock, return_value=None),
    ):
        try:
            # The first session_init can be sent during dm_session startup.
            async def see_peer(room, identity, label):
                with steps.step(label):
                    await wait_for_peer(room, identity=identity)

            await asyncio.gather(
                see_peer(room, run.player_id, "agent sees player"),
                see_peer(player, "episode-agent", "player sees episode agent"),
            )
            with fake_job_context(room=room, job_metadata=json.dumps({"player_id": run.player_id})) as ctx:
                await agent.dm_session(ctx)
                if prepare is None and player_id is None:
                    await until(
                        lambda: run.session.current_agent.__class__.__name__ == "CreationAgent" and run.requests
                    )
                else:
                    await until(lambda: run.session.current_agent is not None and run.packets("session_init"))
                    assert run.session.current_agent.__class__.__name__ == initial_agent
                yield run
                preserve_for_followup = preserve
        finally:
            async with CleanupStack() as cleanup:
                if not preserve_for_followup:
                    await cleanup.defer_async(_delete_saved_player, run.player_id)
                await cleanup.defer_async(aclose_room, room)
                await cleanup.defer_async(aclose_room, player)
                await cleanup.defer_async(aclose_audio, run.source)
                if unregister is not None:
                    cleanup.defer(unregister)
                await cleanup.defer_async(cancel_and_await, receiver)
                for member, off, task in reversed(added_members):
                    await cleanup.defer_async(aclose_room, member)
                    await cleanup.defer_async(cancel_and_await, task)
                    cleanup.defer(off)
                if hasattr(run, "session"):
                    userdata = run.session.userdata
                    already_ending = userdata.session_end_task is not None
                    try:
                        try:
                            await run.session.aclose()
                            if not already_ending and (recap := userdata.session_end_task) is not None:
                                await recap
                        finally:
                            if task := userdata.multiplayer_close_task:
                                await task
                    finally:
                        if owner := userdata.reconnection_owner:
                            await owner.aclose()


async def assert_persisted_onboarding_startup(livekit_server: dict[str, str], tmp_path: Path, beat: int) -> None:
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

    expected = "OnboardingAgent" if beat == 3 else "ExplorationAgent"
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
            assert saved["flags"]["onboarding_beat"] == state.onboarding_beat == 3
            assert state.companion is None and relationship is None
            prompt = run.session.current_agent.instructions
            assert isinstance(prompt, str)
            assert "Lira" in prompt
        else:
            assert state.onboarding_beat is None
            assert saved["flags"]["onboarding_beat"] == "complete"
            assert run.packets(E.SESSION_INIT)[0]["character"]["flags"]["onboarding_beat"] == "complete"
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
