from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from livekit import rtc

from caster_state import ConcentrationState, ResonanceTrack
from combat_state import CombatParticipant as CombatParticipant
from combat_state import CombatState as CombatState
from combat_state import DeEscalationState as DeEscalationState
from event_bus import EventBus
from party_state import PartyMember, PartyState
from session_versions import SessionVersions
from token_tracker import TokenTracker

if TYPE_CHECKING:
    from background_process import BackgroundProcess
    from leave_request_handler import LeaveRequestHandler
    from participant_lifecycle import ReconnectionLifecycle
    from roll_interventions import FateOffer
    from session_ledger import LiveEndReason
    from session_lifetime import SessionLifetime
    from session_limits import SessionLimits
    from session_startup import GameplayInputOwner
    from speaker_context import SpeakerSummary

MAX_RECENT_EVENTS = 20
MAX_COMPANION_MEMORIES = 20


@dataclass(frozen=True)
class AuthenticatedActor:
    player_id: str
    generation: int
    validator: Callable[[str, int], None] = field(repr=False, compare=False)


@dataclass
class CompanionState:
    id: str
    name: str
    # Session-start snapshot: the static companion prompt is cached without level in its key.
    # Mid-session gains reach the DM through the Resolve response; this catches up next session.
    player_level: int = 1
    is_present: bool = True
    is_conscious: bool = True
    emotional_state: str = "steady"
    # HYBRID relationship model (M6.4 / story-003): session_count + affinity are the authoritative
    # inputs; the named tier is DERIVED (companion_relationship.effective_tier_rank/tier_name), never
    # stored in-memory, so there is no cached copy to drift. Persisted in companion_relationships.
    session_count: int = 0
    affinity: int = 0
    session_memories: list[str] = field(default_factory=list)
    last_speech_time: float = 0.0
    player_initiated: bool = False


@dataclass
class CreationState:
    phase: str = "prologue"  # prologue | calling | identity | complete
    race: str | None = None
    class_choice: str | None = None
    deity: str | None = None
    name: str | None = None
    backstory: str | None = None


@dataclass
class SessionData:
    player_id: str
    location_id: str
    party: PartyState = field(init=False)
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    outcome_player_id: str = ""
    versions: SessionVersions = field(default=SessionVersions(), kw_only=True, repr=False)
    lifetime: SessionLifetime | None = field(default=None, kw_only=True, repr=False)
    close_reason: LiveEndReason | None = field(default=None, init=False, repr=False)
    room: rtc.Room | None = field(default=None, repr=False)
    _actor_binding: ContextVar[AuthenticatedActor | None] = field(
        default_factory=lambda: ContextVar("actor_player_id", default=None),
        init=False,
        repr=False,
        compare=False,
    )
    event_bus: EventBus = field(default_factory=EventBus)
    combat_state: CombatState | None = None
    # HUD MIRROR of the location-scoped Veil Ward (M24 story-004): the dict read_active_ward last
    # returned for this session's location, or None. Refreshed at hydration, on tool raise/dismiss,
    # and on arrival.
    #
    # NOT the cast-path authority, and nothing correctness-bearing may read it. The cast path calls
    # ward_resolution.resolve_scope_ward, which queries the DB — that is what makes the model's lazy
    # expiry real (scope_model §"Durations need no world clock": nothing sweeps veil_wards; an expired
    # ward is simply not returned by the next read).
    #
    # Consequence, accepted by the settled model: a ward that expires mid-session leaves the HUD
    # indicator lit until the party next moves, raises, or dismisses. Casts stay correct throughout,
    # because they read the DB. M24 adds no tick loop to fire a proactive "the ward drops" event.
    location_ward: dict | None = None
    last_player_speech_time: float = 0.0
    last_agent_speech_end: float = 0.0
    recent_events: deque[str] = field(default_factory=lambda: deque(maxlen=MAX_RECENT_EVENTS))
    attempted_discoveries: set[str] = field(default_factory=set)
    companion: CompanionState | None = None
    patron_id: str = "none"
    patron_ability_entries: set[str] = field(default_factory=set)
    patron_ability_entry_locks: dict[str, asyncio.Lock] = field(default_factory=dict, repr=False, compare=False)
    favor_loss: tuple[str, int] | None = None
    displeasure_heard_by: set[str] = field(default_factory=set)
    creation_state: CreationState | None = None
    pre_combat_agent_type: str | None = None
    pre_dispatch_agent_type: str | None = None
    pre_blacksmith_agent_type: str | None = None
    pre_trade_agent_type: str | None = None
    # Serialises every path that saves or adopts a whole combat_state — start and end included — so
    # no holder writes back a snapshot that predates another holder's change. Readers do not take
    # it. Held for the WHOLE call and acquired BEFORE any DB transaction: an end released before its
    # commit lets a retried end pay the party twice, and a writer that took it inside a transaction
    # could hold a row a lock-holding resolver is waiting on. Combat is session-scoped and lives in
    # one process; a combat resumed by a second agent process would still need a DB-level token.
    fate_offer: FateOffer | None = field(default=None, repr=False, compare=False)
    fate_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)
    combat_state_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)

    # Per-encounter weapon durability state moved PER MEMBER onto PartyMember (M18 story-003):
    # a weapon takes 1 hit per encounter (2 on a crit vs a heavily-armored target), armed on the
    # SWINGING member (combat_packet) and accrued per-member at end_combat, so a non-primary
    # member's swings accrue their own weapon. See PartyMember.weapon_used / weapon_crit_vs_heavy.

    # Cached data for hot context (updated by background process, read by voice loop)
    cached_location_name: str = ""
    cached_npc_names: list[str] = field(default_factory=list)
    speaker_summaries: dict[str, SpeakerSummary] = field(default_factory=dict)
    # M6 reveal signal: element ids surfaced by check(discover) this turn, appended by the
    # E.HIDDEN_REVEALED handler. story-003's hot-layer assembly reads these to surface the
    # revealed target same-turn, then clears the list.
    recently_revealed_element_ids: list[str] = field(default_factory=list)

    # Session metrics tracking
    tokens: TokenTracker = field(default_factory=TokenTracker)
    session_xp_earned: int = 0
    session_items_found: list[str] = field(default_factory=list)
    session_quests_progressed: list[str] = field(default_factory=list)
    session_locations_visited: list[str] = field(default_factory=list)
    player_summary_metrics: dict[str, dict] = field(default_factory=dict)
    departing_player_id: str | None = None
    departure_task: asyncio.Task | None = field(default=None, repr=False, compare=False)
    player_disconnected: bool = False
    disconnect_time: float = 0.0

    # The warm-layer loop, owned by the SESSION rather than by the agent that built it: it is
    # constructed once (ExplorationAgent._enter, if absent) and survives every mode handoff,
    # so the DM keeps a warm layer while a CombatAgent holds the floor. Not serialized.
    background: BackgroundProcess | None = field(default=None, repr=False, compare=False)

    # Session-scoped, all three, because the end-of-session recap covers the SESSION and an
    # agent instance only ever sees one slice of it: a handback from combat builds a NEW
    # ExplorationAgent, so anything the recap reads off `self` restarts at every fight.
    session_start_time: float = field(default_factory=time.time)
    # One transcript file per session, seeded by the first agent to enter and appended to by
    # every agent after it (BaseGameAgent._enter). TranscriptLogger mints a fresh timestamped
    # path when given none, so per-agent handles meant the recap read only the last agent's half.
    transcript_path: str | None = None
    # The handle agent.py's on_session_end joins. AgentSession emits "close" synchronously
    # (rtc/event_emitter.py), so the handler can only spawn the work — and an unjoined task
    # races room.disconnect(), which makes publish_game_event drop the recap.
    limits: SessionLimits | None = field(default=None, repr=False, compare=False)
    session_end_task: asyncio.Task | None = field(default=None, repr=False, compare=False)
    multiplayer_owner: GameplayInputOwner | None = field(default=None, repr=False, compare=False)
    reconnection_owner: ReconnectionLifecycle | None = field(default=None, repr=False, compare=False)
    leave_owner: LeaveRequestHandler | None = field(default=None, repr=False, compare=False)
    multiplayer_close_task: asyncio.Task | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.party = PartyState.solo(self.player_id, patron_id=self.patron_id)

    def __getattribute__(self, name: str):
        if name == "player_id":
            values = object.__getattribute__(self, "__dict__")
            primary_id = values.get("player_id")
            binding = values.get("_actor_binding")
            if primary_id is not None and binding is not None:
                actor = binding.get()
                if actor is not None and not isinstance(actor, AuthenticatedActor):
                    raise RuntimeError("Invalid actor binding")
                if actor is not None and actor.player_id != primary_id:
                    raise RuntimeError(
                        "The primary player id is unavailable during another authenticated player's turn; "
                        "use acting_player_id and revalidate it at the write boundary"
                    )
        return super().__getattribute__(name)

    def __setattr__(self, name: str, value: object) -> None:
        # Per-member write contract (concern 3ec54e78cae8): resonance/veil_ward/concentration/
        # corruption_level are all @property read + setter write delegating to party.primary
        # below — ONE uniform contract over a PartyMember. patron_id is the SINGLE documented
        # exception: it stays a real dataclass field (like player_id) rather than a delegated
        # @property so pyright keeps validating every ~120 SessionData(...) construction call
        # site by name/type — a property has no positional/keyword construction slot to check.
        # party.primary is seeded from player_id/patron_id in __post_init__; this override keeps
        # the two copies from drifting afterward — player_id by rejecting public reassignment,
        # patron_id by mirroring writes into party.primary. The
        # sanctioned multi-PC write path for a non-primary caster is member_state(pid), NOT the
        # session.* facade (which always resolves to the primary member).
        if name == "player_id" and "player_id" in self.__dict__:
            raise AttributeError("player_id is write-once")
        if name == "patron_id" and isinstance(value, str) and "party" in self.__dict__:
            self.party.primary.patron_id = value
        super().__setattr__(name, value)

    # resonance/veil_ward/concentration/corruption_level below share ONE per-member write
    # contract (concern 3ec54e78cae8): @property read + setter write, each delegating to
    # party.primary.<field>. The facade resolves to the PRIMARY member — a non-primary
    # caster's state is reached via member_state(pid), the sanctioned multi-PC accessor.
    @property
    def resonance(self) -> ResonanceTrack:
        return self.party.primary.resonance

    @resonance.setter
    def resonance(self, value: ResonanceTrack) -> None:
        self.party.primary.resonance = value

    @property
    def concentration(self) -> ConcentrationState:
        return self.party.primary.concentration

    @concentration.setter
    def concentration(self, value: ConcentrationState) -> None:
        self.party.primary.concentration = value

    @property
    def corruption_level(self) -> int:
        return self.party.primary.corruption_level

    @corruption_level.setter
    def corruption_level(self, value: int) -> None:
        self.party.primary.corruption_level = value

    def member_state(self, player_id: str) -> PartyMember:
        """Return the PartyMember for ``player_id`` — the sanctioned multi-PC per-member accessor.

        Unlike the resonance/veil_ward/concentration/corruption_level facade properties (which
        always resolve to the primary member), this reaches ANY party member's isolated state,
        so a non-primary caster's writes land on their own object. Fails loud on an unknown id
        (an id not in this session's party is a caller error, not a silent default) — the SSOT is
        party.member_ids.
        """
        member = self.party.member(player_id)
        if member is None:
            raise ValueError(f"No party member with player_id {player_id!r}")
        return member

    def settle_departure(self) -> None:
        self.departing_player_id = None
        if self.leave_owner is not None:
            self.leave_owner.replay_held()

    def handoff_primary(self, departing_player_id: str) -> str:
        if self._actor_binding.get() is not None:
            raise RuntimeError("Primary hand-off cannot run during a bound actor turn")
        if departing_player_id != self.primary_player_id:
            raise ValueError("Only the current primary can hand off the table")
        if len(self.party.members) < 2 or self.party.members[0].player_id != departing_player_id:
            raise ValueError("Primary hand-off requires a remaining member in join order")
        successor = self.party.members[1]
        self.party.members.pop(0)
        object.__getattribute__(self, "__dict__")["player_id"] = successor.player_id
        self.patron_id = successor.patron_id
        return successor.player_id

    @property
    def actor_player_id(self) -> str:
        actor = self._actor_binding.get()
        if actor is None:
            raise RuntimeError("No actor is bound to the current DM turn")
        if not isinstance(actor, AuthenticatedActor):
            raise RuntimeError("Invalid actor binding")
        self.member_state(actor.player_id)
        actor.validator(actor.player_id, actor.generation)
        return actor.player_id

    @property
    def primary_player_id(self) -> str:
        return object.__getattribute__(self, "__dict__")["player_id"]

    @property
    def acting_player_id(self) -> str:
        actor = self._actor_binding.get()
        if isinstance(actor, AuthenticatedActor):
            self.member_state(actor.player_id)
            actor.validator(actor.player_id, actor.generation)
            return actor.player_id
        if actor is not None:
            raise RuntimeError("Invalid actor binding")
        return self.primary_player_id

    def validate_acting_player(self, player_id: str) -> None:
        actor = self._actor_binding.get()
        if isinstance(actor, AuthenticatedActor):
            if actor.player_id != player_id:
                raise RuntimeError(f"Authenticated actor {actor.player_id!r} cannot write for {player_id!r}")
            self.member_state(actor.player_id)
            actor.validator(actor.player_id, actor.generation)
        elif actor is not None:
            raise RuntimeError("Invalid actor binding")
        elif player_id != self.primary_player_id:
            raise RuntimeError(f"No actor is bound for player {player_id!r}")

    @contextmanager
    def _bind_authenticated_actor(
        self, player_id: str, generation: int, validator: Callable[[str, int], None]
    ) -> Iterator[None]:
        self.member_state(player_id)
        actor = AuthenticatedActor(player_id, generation, validator)
        token = self._actor_binding.set(actor)
        try:
            yield
        finally:
            self._actor_binding.reset(token)

    def require_reaction_actor(self) -> AuthenticatedActor:
        actor = self._actor_binding.get()
        if not isinstance(actor, AuthenticatedActor):
            raise RuntimeError("No authenticated actor is bound to the current DM turn")
        self.member_state(actor.player_id)
        actor.validator(actor.player_id, actor.generation)
        return actor

    @property
    def in_creation(self) -> bool:
        return self.creation_state is not None and self.creation_state.phase != "complete"

    @property
    def in_combat(self) -> bool:
        return self.combat_state is not None

    @property
    def has_companion(self) -> bool:
        return self.companion is not None and self.companion.is_present

    @property
    def present_member_ids(self) -> tuple[str, ...]:
        owner = self.multiplayer_owner
        if owner is None:
            return (self.primary_player_id,)
        return tuple(pid for pid in self.party.member_ids if owner.lifecycle.is_live(pid))

    def ally_present_for(self, actor_id: str) -> bool:
        return self.allies_present_for(actor_id) > 0

    def allies_present_for(self, actor_id: str) -> int:
        owner = self.multiplayer_owner
        others = (
            0
            if owner is None
            else sum(
                member_id != actor_id and owner.lifecycle.is_live(member_id) for member_id in self.party.member_ids
            )
        )
        return int(self.has_companion) + others

    @property
    def companion_can_act(self) -> bool:
        return self.companion is not None and self.companion.is_present and self.companion.is_conscious

    def record_event(self, description: str) -> None:
        self.recent_events.append(description)

    def record_player_metric(self, player_id: str, key: str, value: int | str) -> None:
        metrics = self.player_summary_metrics.setdefault(
            player_id,
            {"xp_earned": 0, "items_found": [], "quest_progress": [], "locations_visited": []},
        )
        if key == "xp_earned":
            metrics[key] += value
        elif value not in metrics[key]:
            metrics[key].append(value)

    def record_item_found(self, player_id: str, item_name: str) -> None:
        """The primary's mirror list feeds the saved summary, so it holds only the primary's own
        distinct finds; each member's recap reads their own metrics."""
        self.record_player_metric(player_id, "items_found", item_name)
        if player_id == self.primary_player_id and item_name not in self.session_items_found:
            self.session_items_found.append(item_name)

    def record_companion_memory(self, memory: str) -> None:
        if self.companion is None:
            return
        self.companion.session_memories.append(memory)
        if len(self.companion.session_memories) > MAX_COMPANION_MEMORIES:
            self.companion.session_memories = self.companion.session_memories[-MAX_COMPANION_MEMORIES:]
