"""Manual deadline clock for real session jobs."""

import asyncio
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

from _task_dump import await_chain
from acceptance.first_episode_harness import until
from acceptance.fresh_recap_harness import Job, RecapHarness
from livekit import rtc
from livekit.agents import AgentSession
from livekit.agents.vad import VADEvent, VADEventType, VADStream
from livekit.agents.voice.speech_handle import SpeechHandle

if TYPE_CHECKING:
    from session_data import SessionData


def _await_chain(awaitable: object) -> str:
    chain = []
    for entry in await_chain(awaitable):
        if isinstance(entry, str):
            chain.append(f"<{entry}>")
        else:
            chain.append(f"{entry.f_code.co_name} ({Path(entry.f_code.co_filename).name}:{entry.f_lineno})")
    return " -> ".join(chain)


class ManualClock:
    def __init__(self):
        self.value = 0.0
        self.waiting = None

    def now(self):
        return self.value

    async def wait(self, deadline, wake):
        self.wake = wake
        self.waiting = deadline
        try:
            await wake.wait()
        finally:
            self.waiting = None

    async def advance_to(self, value):
        self.value = value
        if self.wake is not None:
            self.wake.set()
        await asyncio.sleep(0)

    wake = None


class ObservedVADStream:
    def __init__(self, stream: VADStream) -> None:
        self.stream = stream
        self.submitted = 0.0
        self.processed = 0.0
        self.speaking = False

    def push_frame(self, frame: rtc.AudioFrame) -> None:
        self.stream.push_frame(frame)
        self.submitted += frame.duration

    def flush(self) -> None:
        self.stream.flush()

    async def aclose(self) -> None:
        await self.stream.aclose()

    async def __aiter__(self) -> AsyncIterator[VADEvent]:
        async for event in self.stream:
            if event.type == VADEventType.INFERENCE_DONE:
                self.processed += sum(frame.duration for frame in event.frames)
                self.speaking = event.speaking
            yield event


class LimitsHarness(RecapHarness):
    async def __aenter__(self):
        await super().__aenter__()
        self.clock = ManualClock()
        self.stack.enter_context(patch("session_startup.LimitClock", return_value=self.clock))
        directory = self.stack.enter_context(TemporaryDirectory())
        clip = Path(directory) / "prologue.wav"
        with wave.open(str(clip), "wb") as audio:
            audio.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\0\0" * 2400)
        self.stack.enter_context(patch("prologue.PROLOGUE_PATH", str(clip)))
        self.requests = []
        self.handles = []
        self.detectors: dict[Job, ObservedVADStream] = {}
        original = AgentSession.generate_reply

        def request(session, **kwargs):
            self.requests.append(kwargs)
            handle = original(session, **kwargs)
            self.handles.append((kwargs, handle))
            return handle

        self.stack.enter_context(patch("livekit.agents.AgentSession.generate_reply", request))
        return self

    async def start(self, pid):
        job = Job(self.server, pid, self.microphone)
        make = job.episode.make_session

        def make_session(_model: str, userdata: "SessionData", **session_options: Any) -> AgentSession["SessionData"]:
            # Owned tone output has no acoustic echo to warm up.
            session = make(_model, userdata, **{"aec_warmup_duration": None, **session_options})
            detector = session.vad
            assert detector is not None
            stream = detector.stream

            def observe() -> ObservedVADStream:
                observed = ObservedVADStream(stream())
                self.detectors[job] = observed
                return observed

            self.stack.enter_context(patch.object(detector, "stream", observe))
            return session

        job.episode.make_session = make_session
        self.jobs.append(job)
        return await job.start()

    def instructions(self, text):
        return [r for r in self.requests if text in r.get("instructions", "")]

    async def advance(self, value):
        await self.clock.advance_to(value)
        await until(
            lambda: (
                self.clock.waiting is not None or self.jobs[-1].episode.session.userdata.session_end_task is not None
            )
        )

    async def microphone(self, job, room=None):
        from acceptance._livekit_client import aclose_audio, create_microphone_track

        if room is None and hasattr(job.episode, "source"):
            return job.episode.source
        source, _, _ = await create_microphone_track(room or job.player, sample_rate=16000, channels=1, name="limits")
        self.stack.push_async_callback(aclose_audio, source)
        if room is None:
            job.episode.source = source
        return source

    async def speech(self, job, source=None):
        from acceptance._livekit_client import play_audio_frames
        from acceptance.multiplayer_voice._harness import PLAYER_TWO_SPEECH

        session = job.episode.session
        room_audio = session.input.audio is not None
        job.episode.stt.epoch += 1
        await play_audio_frames(source or job.episode.source, PLAYER_TWO_SPEECH.frames()[:150])

        def player_recorded() -> bool:
            return session.userdata.limits.last_player == self.clock.now()

        if not room_audio:
            await until(player_recorded)
            return

        # Speech can trigger a handoff during playout. A replaced detector drops its backlog.
        detector = self.detectors[job]
        target = detector.submitted

        def describe(wait: str) -> str:
            current = self.detectors[job]
            return (
                f"speech timed out waiting for {wait}; detector target={target:.3f}s "
                f"processed={detector.processed:.3f}s replaced={current is not detector}; "
                f"detector_speaking={current.speaking} user_state={session.user_state} "
                f"agent_state={session.agent_state}; last_player={session.userdata.limits.last_player} "
                f"clock={self.clock.now()}"
            )

        await until(player_recorded, lambda: describe("player activity"))
        await until(
            lambda: detector.processed >= target or self.detectors[job] is not detector,
            lambda: describe("detector progress"),
        )
        await until(
            lambda: not self.detectors[job].speaking and session.user_state != "speaking",
            lambda: describe("player quiet"),
        )

    async def ended(self, job):
        from acceptance.test_leave_summary import wait_until

        session = job.episode.session
        sd = session.userdata
        await wait_until(lambda: sd.session_end_task is not None)
        task = sd.session_end_task
        assert task is not None

        def closing_handles() -> list[tuple[int, SpeechHandle]]:
            return [(i, h) for i, (r, h) in enumerate(self.handles) if "closing line" in r.get("instructions", "")]

        deadline = asyncio.timeout(20)
        try:
            async with deadline:
                await asyncio.shield(task)
        except TimeoutError as exc:
            if not deadline.expired():
                raise
            awaiting = "<completed>" if task.done() else _await_chain(task.get_coro())
            closing = [f"#{i} done={h.done()} interrupted={h.interrupted}" for i, h in closing_handles()]
            activity = session._activity
            silence_hold = not activity._user_silence_event.is_set() if activity is not None else "unavailable"
            raise TimeoutError(
                f"session end timed out after 20s: {task.get_name()} (done={task.done()}); "
                f"await stack: {awaiting or '<empty>'}; closing handles={closing}; "
                f"user_state={session.user_state} agent_state={session.agent_state} silence_hold={silence_hold}"
            ) from exc
        assert sd.limits.closed
        await sd.limits.aclose()
        assert sd.limits.task.done()
        closing = [h for _, h in closing_handles()]
        assert len(closing) == 1 and closing[0].done() and not closing[0].interrupted
