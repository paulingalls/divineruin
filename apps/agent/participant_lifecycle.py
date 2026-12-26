"""Room participant lifecycle wiring for the DM session (extracted from agent.py to keep it
focused and under the module-size limit).

Two setup functions register LiveKit ``room.on`` handlers over a live session's participants:

- ``_setup_reconnection`` — per-member disconnect/grace-timeout/reconnect. The background
  process pauses when every member is absent; a reconnect within grace resumes and re-greets.
- ``_setup_party_join`` — the live multi-PC trigger (M18 story-001): a SECOND participant joining
  the room becomes a PartyMember with its own hydrated per-member state. It returns the
  ``PartyLifecycle`` that owns the party roster AND the per-connection authorization gate the
  transcription/input path asks before any player speech reaches the DM.

Both are wired by agent.dm_session; the party-join trigger is wired at gameplay start only.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from livekit import rtc
from livekit.agents import Agent, AgentSession

import concealment
import db_mutations_concentration
import db_mutations_resonance
import db_queries
import db_session_queries
import event_types as E
import game_events
import play_events
import session_hydration
from caster_state import ConcentrationState, ResonanceTrack
from party_state import PartyMember
from session_data import SessionData
from session_end import run_guest_departure
from speech_delivery import deliver_speech

logger = logging.getLogger("divineruin.dm")

RECONNECT_GRACE_S = 120  # 2 minutes


def _build_reconnect_instruction(sd: SessionData) -> str:
    """Build a context-rich reconnection greeting instruction."""
    parts = ["The player reconnected after a brief drop."]
    loc_name = sd.cached_location_name or sd.location_id
    if loc_name:
        parts.append(f"They are at {loc_name}.")
    if sd.companion and sd.companion.is_present:
        parts.append(f"{sd.companion.name} is with them.")
    if sd.combat_state:
        parts.append("They are in combat.")
    parts.append("Welcome them back naturally in one short sentence and remind them where they were.")
    return " ".join(parts)


async def _publish_player_snapshot(room: rtc.Room, userdata: SessionData, identity: str) -> None:
    payload = await db_session_queries.get_session_init_payload(
        identity, present_member_ids=userdata.present_member_ids
    )
    await game_events.publish_game_event(
        room, E.SESSION_INIT, payload, userdata.event_bus, destination_identities=[identity]
    )


class ReconnectionLifecycle:
    def __init__(
        self,
        room: rtc.Room,
        session: AgentSession,
        userdata: SessionData,
        agent: Agent,
        *,
        sleep: Callable[[float], Awaitable[None]],
    ) -> None:
        self.room = room
        self.session = session
        self.userdata = userdata
        self.agent = agent
        self.sleep = sleep
        self._deadlines: dict[str, asyncio.Task[None]] = {}
        self._disconnected: set[str] = set()
        self._departure_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self.close_task: asyncio.Task[None] | None = None
        self._grace_closer: asyncio.Task[None] | None = None
        self._closed = False
        userdata.reconnection_owner = self
        room.on("participant_disconnected", self._on_disconnect)
        room.on("participant_connected", self._on_reconnect)
        session.on("close", self._on_session_close)

    def _on_session_close(self, _event: object) -> None:
        if self.close_task is None:
            self.close_task = asyncio.create_task(self.aclose())
            self.close_task.add_done_callback(self._report_close)

    def _report_close(self, task: asyncio.Task[None]) -> None:
        # The job runner joins only the recap and the multiplayer inputs
        # (agent._join_session_end), so nothing reads this task: an unread cleanup failure
        # would reach the log as asyncio's GC-time "never retrieved" warning, or not at all.
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error(
                "Reconnect cleanup failed for %r",
                self.userdata.player_id,
                exc_info=(type(error), error, error.__traceback__),
            )

    def _on_disconnect(self, participant: rtc.RemoteParticipant) -> None:
        self.member_dropped(participant.identity)

    def member_dropped(self, identity: str) -> None:
        if not self.userdata.party.contains(identity) or identity in self._disconnected:
            return
        self._disconnected.add(identity)
        if identity == self.userdata.primary_player_id:
            self.userdata.player_disconnected = True
            self.userdata.disconnect_time = time.time()
        if self.userdata.background and len(self._disconnected) == len(self.userdata.party.members):
            self.userdata.background.pause()
        self._arm_grace(identity)

    def is_disconnected(self, identity: str) -> bool:
        return identity in self._disconnected

    def member_departed(self, identity: str) -> None:
        self._disconnected.discard(identity)
        self.userdata.player_disconnected = self.userdata.primary_player_id in self._disconnected
        deadline = self._deadlines.pop(identity, None)
        if deadline is not None and deadline is not asyncio.current_task():
            deadline.cancel()

    def _arm_grace(self, identity: str) -> None:
        deadline = asyncio.create_task(self._grace_timeout(identity))
        self._deadlines[identity] = deadline
        self._tasks.add(deadline)

    def _on_reconnect(self, participant: rtc.RemoteParticipant) -> None:
        identity = participant.identity
        if identity not in self._disconnected:
            return
        self._disconnected.remove(identity)
        if identity == self.userdata.primary_player_id:
            self.userdata.player_disconnected = False
        deadline = self._deadlines.pop(identity, None)
        task = asyncio.create_task(self._finish_reconnect(identity, deadline))
        self._tasks.add(task)

    async def _finish_reconnect(self, identity: str, deadline: asyncio.Task[None] | None) -> None:
        if deadline is not None:
            deadline.cancel()
            try:
                await deadline
            except asyncio.CancelledError:
                pass
        if identity in self._disconnected:
            return
        if self.userdata.background:
            self.userdata.background.resume()
        reconnect_reply = self.session.generate_reply(instructions=_build_reconnect_instruction(self.userdata))
        fire = getattr(self.agent, "_fire_and_forget", None)
        if fire:
            fire(reconnect_reply)
        # The party owner publishes multiplayer snapshots. A solo player's location first
        # becomes available after character creation succeeds.
        if self.userdata.location_id and self.userdata.multiplayer_owner is None:
            try:
                await _publish_player_snapshot(self.room, self.userdata, identity)
            except Exception:
                logger.exception("Failed to publish session_init on reconnect for %s", identity)

    async def _grace_timeout(self, identity: str) -> None:
        await self.sleep(RECONNECT_GRACE_S)
        async with self._departure_lock:
            if identity not in self._disconnected or not self.userdata.party.contains(identity):
                return
            if self.userdata.departing_player_id is not None:
                # A goodbye owns departing_player_id until its departure finishes; taking it
                # here would fail that goodbye or run two departures over one party.
                self._arm_grace(identity)
                return
            logger.info("Reconnect grace period expired for %s", identity)
            if len(self.userdata.party.members) == 1:
                self._grace_closer = asyncio.current_task()
                self.userdata.close_reason = self.userdata.close_reason or "disconnect"
                try:
                    await self.session.aclose()
                finally:
                    self._grace_closer = None
                return
            self.userdata.departing_player_id = identity
            try:
                await run_guest_departure(self.userdata, identity, self.session)
            except Exception:
                self._arm_grace(identity)
                raise
            if self.userdata.background and len(self._disconnected) < len(self.userdata.party.members):
                self.userdata.background.resume()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.userdata.reconnection_owner is self:
            self.userdata.reconnection_owner = None
        self.room.off("participant_disconnected", self._on_disconnect)
        self.room.off("participant_connected", self._on_reconnect)
        self.session.off("close", self._on_session_close)
        current = asyncio.current_task()
        # LiveKit emits close inside the grace task's session.aclose(); canceling that task
        # here would cancel the session close that triggered this cleanup.
        tasks = tuple(task for task in self._tasks if task is not current and task is not self._grace_closer)
        for task in tasks:
            if not task.done():
                task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        failures = [result for result in results if isinstance(result, Exception)]
        if failures:
            raise BaseExceptionGroup("reconnection cleanup failed", failures)


def _setup_reconnection(
    room: rtc.Room,
    session: AgentSession,
    userdata: SessionData,
    agent: Agent,
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> ReconnectionLifecycle:
    return ReconnectionLifecycle(room, session, userdata, agent, sleep=sleep)


class PartyLifecycle:
    """The room's party membership, and the authorization gate over it (M18 story-001).

    Membership is PERSISTENT: a PartyMember appended here survives a disconnect, because the
    party is the campaign's roster, not the room's attendance. Authorization is not — each
    live connection for an identity gets a monotonic *generation*, so a transcript captured
    before a drop cannot speak for the identity that reconnected behind it.

    ``queries`` + the read-helper modules are injectable so a MagicMock-room unit test can
    supply AsyncMocks.
    """

    def __init__(
        self,
        room: rtc.Room,
        userdata: SessionData,
        *,
        agent_session: AgentSession | None = None,
        speech_ready: asyncio.Event | None = None,
        queries: Any,
        resonance_mod: Any,
        concentration_mod: Any,
    ) -> None:
        self.room = room
        self.userdata = userdata
        self.agent_session = agent_session
        self.speech_ready = speech_ready
        self.queries = queries
        self.resonance_mod = resonance_mod
        self.concentration_mod = concentration_mod
        self._live: dict[str, int] = {}
        self._last_generation: dict[str, int] = {}
        self._revocations: dict[tuple[str, int], asyncio.Event] = {}
        self._pending_joins: dict[str, asyncio.Task[None]] = {}
        self._admission_lock = asyncio.Lock()
        # Retain a strong reference to EVERY spawned join task until it finishes. asyncio only
        # holds a weak reference, so an unreferenced create_task() can be garbage-collected
        # mid-await — silently dropping the member append/hydrate (a fail-silent violation of
        # the fail-loud rule). _pending_joins alone is not that reference: a reconnect while a
        # join is still in flight overwrites its entry under the same identity.
        self._spawned_joins: set[asyncio.Task[None]] = set()
        self._join_failures: dict[str, tuple[int, BaseException]] = {}
        self._closed = False

        room.on("participant_connected", self._on_connected)
        room.on("participant_disconnected", self._on_disconnected)
        for participant in list(room.remote_participants.values()):
            self._on_connected(participant)

    def current_generation(self, identity: str) -> int | None:
        return self._live.get(identity)

    def is_live(self, identity: str) -> bool:
        return identity in self._live

    def is_authorized(self, identity: str, generation: int) -> bool:
        return (
            identity != self.userdata.departing_player_id
            and self.userdata.party.contains(identity)
            and self._live.get(identity) == generation
        )

    def require_authorized(self, identity: str, generation: int) -> None:
        if not self.is_authorized(identity, generation):
            raise RuntimeError(f"Authenticated actor {identity!r} generation {generation} is stale")

    async def wait_until_revoked(self, identity: str, generation: int) -> None:
        if self._live.get(identity) != generation:
            return
        await self._revocations[(identity, generation)].wait()

    async def authorize(self, identity: str) -> int | None:
        generation = self._live.get(identity)
        if generation is None:
            return None
        pending = self._pending_joins.get(identity)
        if pending is not None:
            try:
                # The speech input drops its wait when the player disconnects; the join still finishes.
                await asyncio.shield(pending)
            except Exception as exc:
                raise RuntimeError(f"party hydration failed for {identity!r}") from exc
        failure = self._join_failures.get(identity)
        if failure is not None and failure[0] == generation:
            raise RuntimeError(f"party hydration failed for {identity!r}") from failure[1]
        if not self.is_authorized(identity, generation):
            return None
        return generation

    def _on_connected(self, participant: rtc.RemoteParticipant) -> None:
        identity = participant.identity
        if identity in self._live:
            return
        generation = self._last_generation.get(identity, 0) + 1
        self._last_generation[identity] = generation
        self._join_failures.pop(identity, None)
        self._live[identity] = generation
        self._revocations[(identity, generation)] = asyncio.Event()
        if self.userdata.party.contains(identity):
            task = asyncio.create_task(self._publish_member_snapshot(identity))
        else:
            task = asyncio.create_task(self._hydrate_member(identity, generation))
        self._pending_joins[identity] = task
        self._spawned_joins.add(task)
        task.add_done_callback(self._spawned_joins.discard)
        task.add_done_callback(lambda completed, pid=identity, gen=generation: self._join_finished(pid, gen, completed))

    def _on_disconnected(self, participant: rtc.RemoteParticipant) -> None:
        self._revoke(participant.identity)

    def _revoke(self, identity: str) -> None:
        generation = self._live.pop(identity, None)
        if generation is not None:
            self._revocations[(identity, generation)].set()

    def mark_departed(self, identity: str) -> None:
        self._revoke(identity)

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.room.off("participant_connected", self._on_connected)
        self.room.off("participant_disconnected", self._on_disconnected)
        for identity in tuple(self._live):
            self._revoke(identity)
        for task in self._spawned_joins:
            if not task.done():
                task.cancel()
        results = await asyncio.gather(*self._spawned_joins, return_exceptions=True)
        self._spawned_joins.clear()
        failures = [result for result in results if isinstance(result, Exception)]
        if failures:
            raise BaseExceptionGroup("party lifecycle cleanup failed", failures)

    def _join_finished(self, identity: str, generation: int, task: asyncio.Task[None]) -> None:
        if self._pending_joins.get(identity) is task:
            self._pending_joins.pop(identity, None)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            self._join_failures[identity] = (generation, error)
            logger.error(
                "Party-join hydration failed for %r",
                identity,
                exc_info=(type(error), error, error.__traceback__),
            )

    async def _publish_member_snapshot(self, identity: str) -> None:
        await _publish_player_snapshot(self.room, self.userdata, identity)

    async def _hydrate_member(self, identity: str, generation: int) -> None:
        row = await self.queries.get_player(identity)
        if row is None:
            # Boundary/external-input case: a stray participant with no players row must NOT
            # fail-loud the whole room (unlike combat_init's internal-SSOT fail-loud). Drop its
            # live generation so nothing it says can ever be authorized, then log + skip.
            if self._live.get(identity) == generation:
                self._revoke(identity)
            logger.warning("Party-join: no players row for %r; skipping append", identity)
            return
        if not self.userdata.in_combat:
            await concealment.expire_orphaned_gift(identity, row)
        await session_hydration.hydrate_patron_ability_session(self.userdata, identity)
        res = await self.resonance_mod.read_player_resonance(identity)
        conc = await self.concentration_mod.read_player_concentration(identity)
        async with self._admission_lock:
            if self.userdata.party.contains(identity):
                return
            async with play_events.bind(self.userdata.lifetime):
                row, relocation = await session_hydration.admit_player_places(identity, row)
            if self.userdata.lifetime is not None:
                await self.userdata.lifetime.member_joined(identity)
            member = PartyMember(
                player_id=identity,
                resonance=ResonanceTrack(current=res["current"], flickering_bonus=res["flickering_bonus"]),
                concentration=ConcentrationState.from_record(conc),
            )
            divine_favor = row.get("divine_favor") or {}
            member.patron_id = divine_favor.get("patron", "none")
            # Joiners inherit the live room's corruption because it is not persisted on the player.
            member.corruption_level = self.userdata.party.primary.corruption_level
            self.userdata.party.members.append(member)
            # Their disconnect came before they were a member, so it started no grace.
            if not self.is_live(identity) and self.userdata.reconnection_owner is not None:
                self.userdata.reconnection_owner.member_dropped(identity)
        favor_loss = await session_hydration.apply_session_favor_decay(self.userdata, identity)
        await self._publish_member_snapshot(identity)
        if favor_loss or relocation:
            if self.speech_ready is not None:
                await self.speech_ready.wait()
            if self.agent_session is None:
                raise RuntimeError("party join notice has no voice session")
            instructions = relocation
            if favor_loss:
                patron, loss = favor_loss
                name = row.get("name") or identity
                instructions = (
                    f"{relocation} The joining player {name} lost {loss} favor with {patron} to neglect. "
                    f"Let {name} hear {patron}'s displeasure in one short sentence."
                )
            await deliver_speech(
                self.agent_session,
                instructions=instructions.strip(),
                logger=logger,
                description=f"Party join notice for player {identity}",
                failure_level=logging.ERROR,
            )
        logger.info("Party-join: appended %r; party now %s", identity, self.userdata.party.member_ids)


def _setup_party_join(
    room: rtc.Room,
    userdata: SessionData,
    *,
    agent_session: AgentSession | None = None,
    speech_ready: asyncio.Event | None = None,
    queries: Any = db_queries,
    resonance_mod: Any = db_mutations_resonance,
    concentration_mod: Any = db_mutations_concentration,
) -> PartyLifecycle:
    return PartyLifecycle(
        room,
        userdata,
        agent_session=agent_session,
        speech_ready=speech_ready,
        queries=queries,
        resonance_mod=resonance_mod,
        concentration_mod=concentration_mod,
    )
