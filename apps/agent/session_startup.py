import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast

from livekit.agents import AgentSession, inference, room_io, stt
from livekit.agents.voice.events import CloseEvent, CloseReason
from livekit.plugins import deepgram

from base_agent import BaseGameAgent, _make_tts
from error_line import report
from gameplay_llm import create_gameplay_llm
from multiplayer_input import MultiplayerInput
from multiplayer_transcription import MultiParticipantTranscriber
from participant_lifecycle import PartyLifecycle, _setup_party_join
from prompt_world import prompts
from reply_latency import observe_reply_latency
from session_data import SessionData
from session_limits import LimitClock, SessionLimits


def _primary_room_options(userdata: SessionData, *, audio_input: bool) -> room_io.RoomOptions:
    """Link RoomIO to the primary player and leave a drop to _setup_reconnection's grace.

    No text output: no client reads the DM's transcript, and syncing one runs a per-frame STFT
    on the audio loop that stalls playback into audible pops on slower hosts.
    """
    return room_io.RoomOptions(
        participant_identity=userdata.primary_player_id,
        audio_input=audio_input,
        text_input=False,
        text_output=False,
        close_on_disconnect=False,
    )


def gameplay_room_options(userdata: SessionData) -> room_io.RoomOptions:
    # Gameplay speech reaches the DM through MultiParticipantTranscriber's per-player sessions,
    # so this session takes no room audio of its own — it would hear the primary twice.
    return _primary_room_options(userdata, audio_input=False)


def solo_room_options(userdata: SessionData) -> room_io.RoomOptions:
    # Creation and guided scenes run before any transcriber exists, so this session is the only
    # thing listening: without room audio the player talks and the DM never answers.
    return _primary_room_options(userdata, audio_input=True)


@dataclass
class GameplayInputOwner:
    lifecycle: PartyLifecycle
    transcriber: MultiParticipantTranscriber
    input: MultiplayerInput

    async def aclose(self) -> None:
        results = await asyncio.gather(
            self.input.aclose(),
            self.transcriber.aclose(),
            self.lifecycle.aclose(),
            return_exceptions=True,
        )
        failures = [result for result in results if isinstance(result, BaseException)]
        if failures:
            raise BaseExceptionGroup("multiplayer input cleanup failed", failures)


def _observe_through_current_agent(session: AgentSession) -> Callable[[tuple[stt.SpeechEvent, ...], str, str], None]:
    """Fork player speech to whichever agent holds the floor, resolved per turn.

    An enter_combat handoff swaps the agent, and on_exit closes the outgoing agent's
    transcript logger and stops its affect analyzer: a bound method captured at startup
    would keep writing player lines into a logger with no handlers for the rest of the fight.
    """

    def observe(events: tuple[stt.SpeechEvent, ...], player_id: str, transcript: str) -> None:
        cast(BaseGameAgent, session.current_agent).observe_player_speech(events, player_id, transcript)

    return observe


def make_stt() -> deepgram.STT:
    return deepgram.STT(model="nova-3", language="en", keyterm=list(prompts().recognition_hints))


async def start_gameplay_session(
    room: Any,
    session: AgentSession,
    agent: Any,
    userdata: SessionData,
) -> GameplayInputOwner:
    speech_ready = asyncio.Event()
    lifecycle = _setup_party_join(room, userdata, agent_session=session, speech_ready=speech_ready)
    await start_session(room, session, agent, userdata, gameplay_room_options(userdata))
    speech_ready.set()
    transcriber = MultiParticipantTranscriber(
        room,
        stt=make_stt(),
        authorizer=lifecycle.authorize,
        activity=lambda identity, generation: (
            userdata.limits.player_speech()
            if userdata.limits is not None and lifecycle.is_authorized(identity, generation)
            else None
        ),
    )
    multiplayer_input = MultiplayerInput(
        transcriber,
        lifecycle,
        session,
        userdata,
        observe_player_speech=_observe_through_current_agent(session),
    )
    owner = GameplayInputOwner(lifecycle, transcriber, multiplayer_input)
    userdata.multiplayer_owner = owner
    transcriber.start()
    multiplayer_input.start()

    def close_multiplayer_input(_event: Any) -> None:
        if userdata.multiplayer_close_task is None:
            userdata.multiplayer_close_task = asyncio.create_task(owner.aclose())

    session.on("close", close_multiplayer_input)
    return owner


async def start_session(room, session, agent, userdata, options=None) -> None:
    if userdata.limits is None:
        owner = SessionLimits(session, LimitClock(), userdata)
        userdata.limits = owner
        session.on("user_input_transcribed", owner._solo_speech)
        session.on("close", owner.close)

        owner.start()
    if userdata.lifetime is not None:
        observe_reply_latency(session, userdata, userdata.lifetime.play_event_writer)
    try:
        await session.start(room=room, agent=agent, room_options=options or solo_room_options(userdata))
    except BaseException:
        await userdata.limits.aclose()
        raise
    if userdata.lifetime is not None:
        userdata.lifetime.session_running = True


def _register_speech_end_tracking(session: AgentSession) -> None:
    @session.on("agent_state_changed")
    def _on_agent_state(ev):
        if ev.old_state == "speaking":
            session.userdata.last_agent_speech_end = time.time()


def _make_agent_session(model: str, userdata: SessionData) -> AgentSession:
    session = AgentSession(
        stt=make_stt(),
        llm=create_gameplay_llm(model),
        tts=_make_tts(),
        vad=inference.VAD(model="silero", min_silence_duration=0.5),
        # LiveKit selects the full audio turn detector in cloud/dev and its local fallback
        # elsewhere; audio cues keep natural pauses from ending a turn.
        turn_handling={
            "turn_detection": inference.TurnDetector(),
            "endpointing": {"min_delay": 0.5},
            "interruption": {"enabled": True},
        },
        # LiveKit permits max_tool_steps + 1 consecutive calls and silently narrates when the
        # cap is reached. Five leaves one step beyond the longest designed chain.
        max_tool_steps=5,
        userdata=userdata,
    )

    @session.on("close")
    def report_session_error(event: CloseEvent) -> None:
        if event.reason == CloseReason.ERROR and event.error is not None:
            report("agent", "Agent session failed", event.error.error)

    _register_speech_end_tracking(session)
    return session
