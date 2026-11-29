"""Floor timing, speech staging and wakeups for the session's guidance ladder."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from companion_prompts import build_companion_cue
from guidance_ladder import COMPANION_LEVEL, JOURNAL_LEVEL, GuidanceLadder, QuestObjective

if TYPE_CHECKING:
    from livekit.agents import AgentSession, AgentStateChangedEvent
    from livekit.agents.voice import SpeechHandle

    from bg_speech import GuidanceCue
    from event_bus import GameEvent
    from session_data import SessionData
    from session_limits import LimitClock


async def wait_for_signal(first: asyncio.Event, second: asyncio.Event | None) -> None:
    if second is None:
        await first.wait()
        return
    tasks = (asyncio.create_task(first.wait()), asyncio.create_task(second.wait()))
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class GuidanceSession:
    def __init__(self, session: AgentSession, sd: SessionData, clock: LimitClock) -> None:
        self.session = session
        self.sd = sd
        self.clock = clock
        self._wake = asyncio.Event()
        self._ladder = GuidanceLadder(clock.now())
        self._objectives: list[QuestObjective] = []
        self._paused = False
        self._companion_refused = False

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def has_objectives(self) -> bool:
        return bool(self._objectives)

    def pause(self) -> None:
        self._paused = True
        self.revoke()

    def resume(self) -> None:
        self._paused = False
        self.restart_wait()

    def reset(self, *, clear_objectives: bool = False) -> None:
        if clear_objectives:
            self._objectives = []
        self._ladder.reset(self.clock.now())
        self._wake.set()

    def set_objectives(self, objectives: list[QuestObjective], *, companion_refused: bool = False) -> bool:
        self._objectives = objectives
        self._companion_refused = companion_refused
        if self._ladder.observe(objectives, self.clock.now()):
            self._wake.set()
            return True
        return False

    def revoke(self) -> None:
        self._ladder.revoke()
        self._wake.set()

    def finish(self, cue: GuidanceCue, played: bool) -> None:
        self._ladder.finish(cue, played, self.clock.now())

    def restart_wait(self) -> None:
        self._ladder.restart_wait(self.clock.now())
        self._wake.set()

    def agent_state_changed(self, event: AgentStateChangedEvent) -> None:
        if event.old_state in ("thinking", "speaking") and event.new_state not in ("thinking", "speaking"):
            self.restart_wait()

    def _deadline(self) -> float | None:
        if self._ladder.level == JOURNAL_LEVEL or self._ladder.pending is not None:
            return None
        if not self._objectives or not self._floor_available():
            return None
        return self._ladder.deadline

    def _reply_finished(self, _speech: SpeechHandle) -> None:
        self.restart_wait()

    def _floor_available(self) -> bool:
        speech = self.session.current_speech
        # A proactive reply can already own the floor before LiveKit changes its agent state.
        if speech is not None and not speech.done():
            speech.add_done_callback(self._reply_finished)
            return False
        return (
            not self._paused
            and not self.sd.in_combat
            and (self.sd.limits is None or not self.sd.limits.suppressed)
            and self.sd.primary_player_id in self.sd.present_member_ids
            and self.session.agent_state not in ("thinking", "speaking")
        )

    async def wait(self, maintenance: float) -> tuple[GameEvent | None, bool]:
        self._wake.clear()
        deadline = self._deadline()
        target = min(deadline, maintenance) if deadline is not None else maintenance
        if target <= self.clock.now():
            return None, self.clock.now() >= maintenance
        event = asyncio.create_task(self.sd.event_bus.get(timeout=None))
        timer = asyncio.create_task(self.clock.wait(target, self._wake))
        try:
            done, _ = await asyncio.wait((event, timer), return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not event.done():
                event.cancel()
            timer.cancel()
            await asyncio.gather(event, timer, return_exceptions=True)
        received = event.result() if event in done or not event.cancelled() else None
        if timer in done and not timer.cancelled():
            timer.result()
        return received, self.clock.now() >= maintenance or (event in done and received is None)

    def close(self) -> None:
        if (speech := self.session.current_speech) is not None:
            speech.remove_done_callback(self._reply_finished)
        self._ladder.revoke()

    @property
    def _companion_can_guide(self) -> bool:
        return self.sd.companion_can_act and not self._companion_refused

    def request(self) -> tuple[GuidanceCue, str] | None:
        deadline = self._deadline()
        if deadline is None or self.clock.now() < deadline:
            return None
        cue, focus = self._ladder.begin(self._companion_can_guide, self._objectives)
        return cue, _guidance_instructions(cue.level, focus, self._objectives, self.sd)

    def can_deliver(self, cue: GuidanceCue) -> bool:
        if self._ladder.pending is not cue:
            return False
        deadline = self._ladder.deadline
        if (
            deadline is None
            or self.clock.now() < deadline
            or not self._floor_available()
            or (cue.level == COMPANION_LEVEL and not self._companion_can_guide)
        ):
            self._ladder.revoke()
            return False
        return True


def _guidance_instructions(level: int, focus: QuestObjective, objectives: list[QuestObjective], sd: SessionData) -> str:
    if level == 1:
        return f"Briefly redescribe the surroundings as ambient narration using this nudge: {focus.hint(level)}"
    if level == COMPANION_LEVEL:
        companion = sd.companion
        assert companion is not None
        return build_companion_cue(companion, f"offers this suggestion: {focus.hint(level)}", companion.emotional_state)
    if level == 3:
        others = [objective.summary for objective in objectives if objective.quest_id != focus.quest_id]
        direct = f"Give this direct pointer conversationally: {focus.hint(level)}"
        return direct + (" Other active objectives: " + "; ".join(others) if others else "")
    return "Briefly speak the quest journal in this order: " + "; ".join(o.summary for o in objectives)
