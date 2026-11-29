"""Background process: event loop, warm layer rebuild, proactive speech, guidance."""

from __future__ import annotations

import asyncio
import logging
import time
from functools import partial
from typing import TYPE_CHECKING, cast

import db_activity_queries
import db_content_queries
import db_queries
import db_training
import event_types as E
import first_episode
import still_dwell
from alignment_heartbeat import TRANSIENT_IO_ERRORS, AlignmentHeartbeat
from bg_event_handlers import handle_events
from bg_speech import GuidanceCue, PendingSpeech, SpeechPriority
from bg_whisper_delivery import mark_whisper, named_whisper
from companion_cue_events import publish_companion_cue
from companion_prompts import is_companion_cue
from companion_refusal import get_companion_refusal
from guidance_ladder import rank_objectives
from guidance_session import GuidanceSession, wait_for_signal
from hollowed_hallucinations import HallucinationSelections
from npc_presence import project_refused_companion
from quest_world_effects import project_quest_without_companion
from sanitize import sanitize_for_prompt
from scene_beat_hints import companion_idle, scene_beat_hint
from session_limits import LimitClock
from speaker_context import build_speaker_context
from speech_delivery import deliver_speech
from still_dwell import TIMER_FALLBACK_SECS
from task_logging import log_task_failure
from warm_prompts import build_full_prompt, build_warm_layer

if TYPE_CHECKING:
    from livekit.agents import AgentSession

    from base_agent import BaseGameAgent
    from session_data import SessionData

logger = logging.getLogger("divineruin.background")


class BackgroundProcess:
    def __init__(
        self,
        session: AgentSession,
        session_data: SessionData,
        clock: LimitClock | None = None,
    ) -> None:
        # No agent here on purpose: the process outlives every mode handoff, so it resolves
        # the CURRENT agent at injection time (_apply_warm). One built for the exploration
        # agent would keep writing the warm layer into an agent that no longer holds the floor.
        self._session = session
        self._sd = session_data
        self._task: asyncio.Task | None = None
        self._last_warm_layer: str = ""
        self._speech_queue: list[PendingSpeech] = []
        self._stop = False
        self._quest_cache: list[dict] = []
        self._scene_cache: dict[str, dict] = {}
        self._scene_hint_state: dict = {}
        self._episode = None
        self._last_static_key: tuple[str, str, str | None] | None = None
        self._cached_static: str = ""
        self._last_target: BaseGameAgent | None = None
        self._dwell_generations: dict[str, int | None] = {}
        self._warm_lock = asyncio.Lock()
        self._alignment = AlignmentHeartbeat(session_data)
        self._hallucinations = HallucinationSelections()
        self._guidance = GuidanceSession(session, session_data, clock or LimitClock())

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())
        self._task.add_done_callback(partial(log_task_failure, logger=logger, message="Background process failed"))
        # The session is the owner, so the session's end is the only thing that stops the loop —
        # an agent's on_exit is a handoff, not a session end (debt 2009d9ef).
        self._session.on("close", self._on_session_close)
        self._session.on("agent_state_changed", self._guidance.agent_state_changed)

    def _on_session_close(self, _ev: object) -> None:
        """Sync half of ``stop`` — LiveKit emits ``close`` from a sync handler chain."""
        self._stop = True
        self._guidance.close()
        self._session.off("agent_state_changed", self._guidance.agent_state_changed)
        if self._task is not None:
            self._task.cancel()

    def pause(self) -> None:
        self._guidance.paused = True
        self._guidance.ladder.revoke()
        self._drop_queued_guidance()
        self._guidance.wake.set()
        self._dwell_generations.clear()

    def resume(self) -> None:
        self._guidance.paused = False
        self._guidance.restart_wait()

    def player_activity(self) -> None:
        self._guidance.ladder.reset(self._guidance.clock.now())
        self._drop_queued_guidance()
        self._guidance.wake.set()

    def _drop_queued_guidance(self) -> None:
        self._speech_queue = [speech for speech in self._speech_queue if speech.guidance is None]

    async def primary_changed(self) -> None:
        self.player_activity()
        self._guidance.objectives = []
        self._speech_queue = [
            speech
            for speech in self._speech_queue
            if speech.recipient_id is None or speech.recipient_id in self._sd.present_member_ids
        ]
        self._quest_cache.clear()
        self._scene_cache.clear()
        self._scene_hint_state.clear()
        self._last_warm_layer = ""
        self._last_static_key = None
        self._last_target = None
        rebuilt = await self._rebuild_warm_layer()
        if not rebuilt:
            raise RuntimeError("Primary hand-off could not rebuild the warm layer")

    async def stop(self) -> None:
        """Awaitable twin of ``_on_session_close``, for callers that can wait for the loop.

        No production caller: the session's ``close`` handler is the whole shutdown path now.
        Tests use this to join the loop before the event loop goes away.
        """
        self._on_session_close(None)
        if self._task is not None:
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        if not self._guidance.paused:
            await self._advance_still(checkpoint_only=True)
        await self._rebuild_warm_layer()
        logger.info("Background process started")

        clock = self._guidance.clock
        maintenance = clock.now() + TIMER_FALLBACK_SECS
        while not self._stop:
            event, maintenance_due = await self._guidance.wait(maintenance)
            events = ([] if event is None else [event]) + self._sd.event_bus.drain()
            maintain = bool(events) or maintenance_due

            if maintain:
                drained = False
                if not self._guidance.paused:
                    drained = await self._advance_still(
                        checkpoint_only=any(e.event_type == E.COMBAT_ENDED for e in events)
                    )
                await self._process_events(events, timed_out=maintenance_due, dwell_changed=drained)
                if not self._guidance.paused:
                    await self._alignment.maybe_tick()

            if not self._guidance.paused:
                if self._guidance.objectives:
                    self._queue_guidance()
                elif maintain:
                    self._check_companion_idle()
                    self._check_scene_beat_hints()
                await self._deliver_speech()

            if maintain:
                maintenance = clock.now() + TIMER_FALLBACK_SECS

    def _queue_guidance(self) -> None:
        if self._speech_queue:
            return
        if request := self._guidance.request():
            cue, instructions = request
            self._queue_speech(SpeechPriority.ROUTINE, instructions, silence_generated=True, guidance=cue)

    async def _advance_still(self, *, checkpoint_only: bool = False) -> bool:
        owner = self._sd.multiplayer_owner
        generations = {
            pid: owner.lifecycle.current_generation(pid) if owner is not None else None
            for pid in self._sd.present_member_ids
        }
        reset = {
            pid
            for pid, current in generations.items()
            if checkpoint_only or pid not in self._dwell_generations or self._dwell_generations[pid] != current
        }
        self._dwell_generations = generations
        try:
            facts = await still_dwell.advance(self._sd, time.time, checkpoint_only=reset)
        except TRANSIENT_IO_ERRORS:
            logger.error("Still dwell advance failed", exc_info=True)
            return False
        if facts:
            self._queue_speech(SpeechPriority.CRITICAL, f"Tell the party what happened. {facts}")
        return bool(facts)

    async def _process_events(self, events: list, timed_out: bool, *, dwell_changed: bool = False) -> None:
        needs_rebuild = self._handle_events(events)
        if any(event.event_type == E.COMBAT_ENDED for event in events):
            self._guidance.restart_wait()
        if needs_rebuild or timed_out or dwell_changed:
            await self._rebuild_warm_layer()

    def _handle_events(self, events: list) -> bool:
        return handle_events(events, self._sd, self._speech_queue)

    def _check_companion_idle(self) -> None:
        if not self._idle_suppressed and (cue := companion_idle(self._sd)):
            self._queue_speech(SpeechPriority.ROUTINE, cue, silence_generated=True)

    def _check_scene_beat_hints(self) -> None:
        if not self._idle_suppressed and (
            cue := scene_beat_hint(
                self._sd, self._scene_cache, self._quest_cache, self._episode, self._scene_hint_state
            )
        ):
            self._queue_speech(SpeechPriority.IMPORTANT, cue, silence_generated=True)

    @property
    def _idle_suppressed(self) -> bool:
        return self._sd.limits is not None and self._sd.limits.suppressed

    def discard_idle_speech(self) -> None:
        self._guidance.ladder.revoke()
        self._speech_queue = [s for s in self._speech_queue if not s.silence_generated]

    def _queue_speech(
        self,
        priority: SpeechPriority,
        instructions: str,
        *,
        silence_generated: bool = False,
        guidance: GuidanceCue | None = None,
    ) -> None:
        if silence_generated and self._idle_suppressed:
            return
        self._speech_queue.append(
            PendingSpeech(
                priority=priority,
                instructions=instructions,
                silence_generated=silence_generated,
                guidance=guidance,
                recipient_id=self._sd.primary_player_id if guidance is not None else None,
            )
        )

    async def _deliver_speech(self) -> None:
        if self._idle_suppressed:
            self.discard_idle_speech()
        if not self._speech_queue:
            return

        # Combat owns the floor; dropping held one-shot cues would lose their announcements.
        speakable, held = self._speech_queue, []
        if self._sd.in_combat:
            speakable = [s for s in self._speech_queue if s.combat_safe]
            held = [s for s in self._speech_queue if not s.combat_safe]
        if not speakable:
            return

        # Keep today's newest highest-priority cue for each recipient. Other players'
        # whispers must survive the selection and await the room's single voice in turn.
        winners: dict[str, PendingSpeech] = {}
        for speech in speakable:
            if speech.recipient_id is not None and speech.recipient_id not in self._sd.present_member_ids:
                continue
            key = speech.recipient_id or self._sd.primary_player_id
            previous = winners.get(key)
            if previous is None or (speech.priority, speech.created) > (previous.priority, previous.created):
                winners[key] = speech
        ordered = sorted(winners.values(), key=lambda s: (s.priority, s.created), reverse=True)
        self._speech_queue = held + ordered
        for top in ordered:
            if not any(s is top for s in self._speech_queue):
                continue
            instructions = top.instructions
            if top.stinger_sound is not None:
                try:
                    instructions = await named_whisper(top)
                except TRANSIENT_IO_ERRORS:
                    logger.warning("Failed to read whisper recipient name", exc_info=True)
                    return
            self._speech_queue = [s for s in self._speech_queue if s is not top]
            await self._deliver_one(top, instructions)

    async def _deliver_one(self, top: PendingSpeech, instructions: str) -> None:
        revoked = None
        cue = top.guidance
        suppression = None
        if top.silence_generated and self._sd.limits is not None:
            suppression = self._sd.limits.suppression
            if suppression.is_set():
                return
            revoked = suppression.wait
        if cue is not None and not self._guidance.can_deliver(cue):
            return
        companion = self._sd.companion
        if companion and is_companion_cue(top.instructions, companion):
            await publish_companion_cue(self._sd, companion)

        # Fire stinger SFX before god whisper speech
        if top.stinger_sound is not None:
            if top.recipient_id is not None and top.recipient_id not in self._sd.present_member_ids:
                return
            from game_events import publish_game_event

            await publish_game_event(
                self._sd.room,
                E.PLAY_SOUND,
                {"sound_name": top.stinger_sound},
                event_bus=self._sd.event_bus,
            )
            await asyncio.sleep(2.0)

        if cue is not None:
            if not self._guidance.can_deliver(cue):
                return
            revoked = partial(wait_for_signal, cue.revoked, suppression)
        if suppression is not None and suppression.is_set():
            return
        if top.recipient_id is not None and top.recipient_id not in self._sd.present_member_ids:
            return
        delivered = await deliver_speech(
            self._session,
            instructions,
            logger,
            f"Proactive speech (priority={top.priority.name})",
            revoked=revoked,
            require_playout=cue is not None,
        )
        if cue is not None:
            self._guidance.ladder.finish(cue, delivered, self._guidance.clock.now())
        if not delivered:
            return

        logger.info("Proactive speech delivered (priority=%s)", top.priority.name)
        await mark_whisper(top, self._sd)
        if self._sd.companion and is_companion_cue(top.instructions, self._sd.companion):
            self._sd.companion.last_speech_time = time.time()

    async def refresh_companion_context(self) -> None:
        self.player_activity()
        if not await self._rebuild_warm_layer():
            raise RuntimeError("Could not refresh the companion context")

    async def _rebuild_warm_layer(self) -> bool:
        async with self._warm_lock:
            return await self._build_warm_layer()

    async def _build_warm_layer(self) -> bool:
        primary = self._sd.primary_player_id
        craft_members = self._sd.present_member_ids
        try:
            quests, location, npcs_raw, training, episode, (decisions, resolved) = await asyncio.gather(
                db_queries.get_active_player_quests(primary, guidance=True),
                db_content_queries.get_location(self._sd.location_id),
                db_queries.get_npcs_at_location(self._sd.location_id),
                db_training.get_player_active_training_activities(self._sd.primary_player_id),
                db_queries.get_player_flag_value(self._sd.primary_player_id, "first_episode"),
                asyncio.gather(
                    db_queries.get_player_quest_decisions(self._sd.primary_player_id),
                    asyncio.gather(
                        *(db_activity_queries.get_player_activities(pid, status="resolved") for pid in craft_members)
                    ),
                ),
            )
            # Build scene cache from quest scene_graphs
            scene_ids: list[str] = [first_episode.SCENE] if episode == "rider" else []
            for q in quests:
                for entry in q.get("scene_graph", []):
                    sid = entry.get("scene_id")
                    if sid and sid not in scene_ids:
                        scene_ids.append(sid)
            scene_cache = await db_content_queries.get_scenes_batch(scene_ids) if scene_ids else {}
        except TRANSIENT_IO_ERRORS:
            logger.error("Warm layer data fetch failed", exc_info=True)
            return False

        players = await self._refresh_speakers(quests, training)
        refused_player_ids = frozenset(
            pid for pid, player in players.items() if get_companion_refusal(player) is not None
        )

        try:
            # Update hot context caches on SessionData (read by voice loop, zero I/O)
            self._sd.cached_location_name = (location or {}).get("name", self._sd.location_id)
            self._sd.cached_npc_names = [
                sanitize_for_prompt(n.get("name", n.get("id", "?")), max_len=100) for n in (npcs_raw or [])
            ]

            present = self._sd.present_member_ids
            hallucinations = await self._hallucinations.for_present_players(players, present, self._sd.location_id)
            # Hot NPC names above are shared. Project personal encounters only into the owner-labelled warm facts.
            if (player := players.get(primary)) is not None and not self._sd.in_combat:
                npcs_raw = project_refused_companion(npcs_raw, player, self._sd.location_id)
            base = await build_warm_layer(
                self._sd.location_id,
                self._sd.primary_player_id,
                self._sd.world_time,
                companion=self._sd.companion,
                quests=quests,
                corruption_level=self._sd.corruption_level,
                location=location,
                npcs_raw=npcs_raw,
                scene_cache=scene_cache or None,
                training=training or None,
                first_episode_phase=episode,
                party_member_ids=present,
                quest_decisions=decisions,
                hallucinations=hallucinations,
                resolved_activities_by_player=dict(zip(craft_members, resolved, strict=True)),
                refused_player_ids=refused_player_ids,
            )
        except TRANSIENT_IO_ERRORS:
            logger.error("Warm layer build failed", exc_info=True)
            return False

        if primary != self._sd.primary_player_id:
            return False
        await self._apply_warm(base)
        if primary != self._sd.primary_player_id:
            return False
        self._quest_cache = quests
        self._scene_cache = scene_cache
        self._episode = episode
        self._guidance.companion_refused = primary in refused_player_ids
        guidance_quests = (
            [project_quest_without_companion(quest) for quest in quests] if primary in refused_player_ids else quests
        )
        self._guidance.objectives = rank_objectives(guidance_quests, self._sd.location_id)
        if self._guidance.ladder.observe(self._guidance.objectives, self._guidance.clock.now()):
            self._drop_queued_guidance()
            self._guidance.wake.set()
        return True

    async def _refresh_speakers(self, host_quests: list[dict], host_training: list[dict]) -> dict[str, dict]:
        member_ids = self._sd.party.member_ids
        current = self._sd.speaker_summaries
        refreshed = {pid: current[pid] for pid in member_ids if pid in current}
        players = {}
        for pid in member_ids:
            try:
                player, activities = await asyncio.gather(
                    db_queries.get_player(pid),
                    db_activity_queries.get_player_activities(pid, status="in_progress"),
                )
                if player is None:
                    logger.warning("Speaker player %s is missing", pid)
                    continue
                players[pid] = player
                if pid == self._sd.primary_player_id:
                    quests, training = host_quests, host_training
                else:
                    quests, training = await asyncio.gather(
                        db_queries.get_active_player_quests(pid),
                        db_training.get_player_active_training_activities(pid),
                    )
            except TRANSIENT_IO_ERRORS:
                logger.warning("Speaker refresh failed for %s", pid, exc_info=True)
                continue
            refreshed[pid] = build_speaker_context(pid, player, quests, activities, training)
        self._sd.speaker_summaries = refreshed
        return players

    async def apply_cached_warm(self, agent: BaseGameAgent) -> None:
        await agent.update_instructions(build_full_prompt(agent.static_prompt(self._sd), self._last_warm_layer))

    async def _apply_warm(self, warm: str) -> None:
        agent = cast("BaseGameAgent", self._session.current_agent)
        # A handoff target needs the warm layer even when its text is unchanged.
        if warm == self._last_warm_layer and agent is self._last_target:
            return

        self._last_warm_layer = warm
        self._last_target = agent
        # The static layer embeds the assigned companion's own name, voice tag and profile.
        companion = self._sd.companion
        static_key = (
            type(agent).__name__,
            self._sd.location_id,
            companion.id if self._sd.has_companion and companion else None,
        )
        if static_key != self._last_static_key:
            self._last_static_key = static_key
            self._cached_static = agent.static_prompt(self._sd)
        full_prompt = build_full_prompt(self._cached_static, warm)
        await agent.update_instructions(full_prompt)
        logger.info("Warm layer updated (%d chars) for %s", len(warm), type(agent).__name__)
