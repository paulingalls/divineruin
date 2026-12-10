"""Pure Veil Ward effects, scope types, duration rules, and engine-owned sources."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

# Ward combat modifiers (spec 195-200), uniform across every ward source. Consumed by
# the cast path (story-004): generation is halved, the Hollow Echo roll gets +4, and
# spell damage/DC drop by one each while the ward is active.
WARD_ECHO_BONUS = 4
WARD_DAMAGE_DIE_PENALTY = -1
WARD_DC_PENALTY = -1


class WardScopeKind(StrEnum):
    """What a ward is attached to. Values are persisted verbatim in veil_wards.scope_kind."""

    ENCOUNTER = "encounter"  # keyed by combat_id; lives on CombatState, dies with the combat row
    LOCATION = "location"  # keyed by location_id; lives in the veil_wards table


@dataclass(frozen=True)
class WardScope:
    """The thing a ward belongs to — a place or a fight, never a person.

    A ward's effects apply to every caster in its scope, while Resonance and Hollow Echo stay
    per-caster (veil_ward_scope_model.md §1). Value semantics: two scopes naming the same place
    are the same scope, so this is a legal dict key and set member.

    ``kind`` participates in identity: encounter "x" and location "x" are different scopes.
    Note this pair is a LOOKUP key, not a ward's row identity — many wards may cover one scope
    (a 1-hour Artificer anchor coexists with a permanent Sacred site), so veil_wards is keyed
    by a surrogate ward_id and resolution is a boolean OR over covering rows (§3).
    """

    kind: WardScopeKind
    id: str

    def __post_init__(self):
        # An empty id would silently read and write the wrong rows. Fail at construction rather
        # than let a null session.location_id quietly resolve to "unwarded" forever.
        if not self.id:
            raise ValueError(f"{self.kind} scope requires a non-empty id, got {self.id!r}")

    @classmethod
    def location(cls, location_id: str) -> "WardScope":
        """The scope of a place — persisted in veil_wards, expiring lazily against NOW()."""
        return cls(WardScopeKind.LOCATION, location_id)

    @classmethod
    def encounter(cls, combat_id: str) -> "WardScope":
        """The scope of a fight — held on CombatState, never persisted in veil_wards."""
        return cls(WardScopeKind.ENCOUNTER, combat_id)


class WardDurationKind(StrEnum):
    """How a ward's lifetime is bounded (veil_ward_scope_model.md duration table)."""

    ENCOUNTER = "encounter"  # bounded by the fight; raised out of combat => until dismissed
    ROUNDS = "rounds"  # ticks at the combat WRAP beat; combat-only
    REAL_TIME = "real_time"  # absolute expires_at compared to NOW()
    PERMANENT = "permanent"  # expires_at IS NULL


@dataclass(frozen=True)
class WardDuration:
    """A ward source's lifetime rule. Exactly one of ``rounds``/``seconds`` is set, and only
    for the matching ``kind`` — ``__post_init__`` fails loud on any mismatch.
    """

    kind: WardDurationKind
    rounds: int | None = None  # required iff kind is ROUNDS, must be > 0
    seconds: int | None = None  # required iff kind is REAL_TIME, must be > 0

    def __post_init__(self):
        if self.kind == WardDurationKind.ROUNDS:
            if self.rounds is None or self.rounds <= 0:
                raise ValueError(f"ROUNDS duration requires rounds > 0, got {self.rounds}")
            if self.seconds is not None:
                raise ValueError("ROUNDS duration must not carry seconds")
        elif self.kind == WardDurationKind.REAL_TIME:
            if self.seconds is None or self.seconds <= 0:
                raise ValueError(f"REAL_TIME duration requires seconds > 0, got {self.seconds}")
            if self.rounds is not None:
                raise ValueError("REAL_TIME duration must not carry rounds")
        else:
            if self.rounds is not None or self.seconds is not None:
                raise ValueError(f"{self.kind} duration must not carry rounds or seconds")


@dataclass(frozen=True)
class WardSource:
    """Level, resource cost, and clock for a ward source."""

    min_level: int
    duration: WardDuration
    focus: int
    stamina: int


SACRED_SITE_SOURCE = WardSource(min_level=0, focus=0, stamina=0, duration=WardDuration(WardDurationKind.PERMANENT))


# Every deployed anchor's ward is sourced to the artificer who crafted it — both the hour-long
# small anchor and the permanent large one. The large anchor is a player-craftable Sacred site in
# REPRESENTATION (permanent, undismissible), not in provenance: a crafted object is not a world
# entity, and the row should say who made it.
ANCHOR_SOURCE = "artificer"


@dataclass(frozen=True)
class VeilAnchor:
    """What kind of ward a crafted Veil Anchor lays down when deployed (scope_model §Two anchors).

    ``consumed`` is the item's "consumed on use" / "not consumed" contract as data. In
    ``items.json`` that contract exists only as English inside ``effects[].description``;
    a tool branching on the item id would bury it in a conditional. It belongs beside the durations.

    ``dismissible`` is what makes AC2 true without new code: ``dismiss_ward``'s DELETE carries
    ``AND dismissible``, so a large anchor's row is never matched by ``activate_veil_ward``.
    """

    duration: WardDuration
    dismissible: bool
    consumed: bool


# Item id -> the ward it deploys. Keys are the crafted items in items.json (and the
# recipes' output_item, pinned by test_recipes_ward_anchor).
VEIL_ANCHORS: dict[str, VeilAnchor] = {
    # Tier 3, "Creates a 15 ft Veil Ward for 1 hour; consumed on use." The tactical, plannable option.
    "veil_ward_anchor_small": VeilAnchor(
        duration=WardDuration(WardDurationKind.REAL_TIME, seconds=3600),
        dismissible=True,
        consumed=True,
    ),
    # Tier 4 legendary, "Permanent 30 ft Veil Ward at a location; not consumed." Its lifecycle
    # belongs to crafting, not to the activation tool — so it is not dismissible.
    "veil_ward_anchor_large": VeilAnchor(
        duration=WardDuration(WardDurationKind.PERMANENT),
        dismissible=False,
        consumed=False,
    ),
}


def halve_generation(generated: int) -> int:
    """Halve the Resonance a cast generates while a Veil Ward is active (round down, spec 197).

    Fails loud on a negative input — generation is always non-negative (cantrips are 0).
    """
    if generated < 0:
        raise ValueError(f"generated must be non-negative, got {generated}")
    return generated // 2


def tick_ward_rounds(rounds_remaining: int | None) -> int | None:
    """Advance a ROUNDS-duration ward one combat WRAP beat, floored at 0.

    ``None`` means no round clock (ENCOUNTER/REAL_TIME/PERMANENT wards never expire by
    rounds) and passes through unchanged, mirroring ``conditions.tick_conditions``.
    """
    if rounds_remaining is None:
        return None
    if rounds_remaining < 0:
        raise ValueError(f"rounds_remaining must be non-negative, got {rounds_remaining}")
    return max(0, rounds_remaining - 1)


def ward_rounds_expired(rounds_remaining: int | None) -> bool:
    """Whether a ROUNDS-duration ward has run out. ``None`` (no round clock) never expires."""
    if rounds_remaining is None:
        return False
    return rounds_remaining <= 0


def location_expires_at(duration: WardDuration, now: datetime) -> datetime | None:
    """Compute a location-owned ward's absolute expiry from its source duration.

    PERMANENT and ENCOUNTER wards have no absolute expiry (ENCOUNTER raised outside combat
    lasts until dismissed) so both return ``None``. REAL_TIME wards expire ``seconds`` after
    ``now``. ROUNDS is combat-only and has no absolute clock — a location-owned ward can
    never carry it, so this raises rather than silently producing a nonsensical answer.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if duration.kind == WardDurationKind.ROUNDS:
        raise ValueError("ROUNDS duration has no absolute expiry; it is combat-only")
    if duration.kind == WardDurationKind.REAL_TIME:
        assert duration.seconds is not None  # guaranteed by WardDuration.__post_init__
        return now + timedelta(seconds=duration.seconds)
    return None


# A Python-side `location_ward_expired` once lived here. It never had a production caller: lazy
# expiry is enforced entirely in SQL (`expires_at IS NULL OR expires_at > NOW()` in read_active_ward),
# so a second, drifting expiry rule in Python was surface area pretending to be a mechanic.
