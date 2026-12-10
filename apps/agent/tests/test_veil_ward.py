"""Veil Ward scope, duration, and deterministic effects."""

from datetime import UTC, datetime, timedelta

import pytest

import veil_ward
from veil_ward import WardDuration, WardDurationKind, WardScope, WardScopeKind


def test_ward_duration_encounter():
    duration = WardDuration(WardDurationKind.ENCOUNTER)
    assert duration.rounds is None
    assert duration.seconds is None


def test_ward_duration_permanent():
    duration = WardDuration(WardDurationKind.PERMANENT)
    assert duration.rounds is None
    assert duration.seconds is None


def test_ward_duration_rounds():
    duration = WardDuration(WardDurationKind.ROUNDS, rounds=3)
    assert duration.rounds == 3


def test_ward_duration_real_time():
    duration = WardDuration(WardDurationKind.REAL_TIME, seconds=3600)
    assert duration.seconds == 3600


@pytest.mark.parametrize(
    "kind,rounds,seconds",
    [
        (WardDurationKind.ROUNDS, None, None),  # ROUNDS w/o rounds
        (WardDurationKind.ROUNDS, 0, None),  # ROUNDS rounds<=0
        (WardDurationKind.ROUNDS, -1, None),
        (WardDurationKind.REAL_TIME, None, None),  # REAL_TIME w/o seconds
        (WardDurationKind.REAL_TIME, None, 0),  # REAL_TIME seconds<=0
        (WardDurationKind.REAL_TIME, None, -1),
        (WardDurationKind.ENCOUNTER, 3, None),  # ENCOUNTER carrying rounds
        (WardDurationKind.PERMANENT, None, 3600),  # PERMANENT carrying seconds
    ],
)
def test_ward_duration_fails_loud_on_malformed_combos(kind, rounds, seconds):
    with pytest.raises(ValueError):
        WardDuration(kind, rounds=rounds, seconds=seconds)


@pytest.mark.parametrize(
    "generated,expected",
    [
        (5, 2),  # 5 // 2
        (4, 2),
        (1, 0),  # round down to nothing
        (0, 0),
        (10, 5),
        (7, 3),
    ],
)
def test_halve_generation_rounds_down(generated, expected):
    assert veil_ward.halve_generation(generated) == expected


def test_halve_generation_fails_loud_on_negative():
    with pytest.raises(ValueError):
        veil_ward.halve_generation(-1)


def test_ward_modifier_constants():
    assert veil_ward.WARD_ECHO_BONUS == 4
    assert veil_ward.WARD_DAMAGE_DIE_PENALTY == -1
    assert veil_ward.WARD_DC_PENALTY == -1


def test_sacred_site_source_is_a_free_permanent_hook():
    source = veil_ward.SACRED_SITE_SOURCE
    assert source.focus == 0
    assert source.stamina == 0
    assert source.duration == WardDuration(WardDurationKind.PERMANENT)
    assert source.min_level == 0


def test_tick_ward_rounds_none_passes_through():
    assert veil_ward.tick_ward_rounds(None) is None


@pytest.mark.parametrize(
    "rounds_remaining,expected",
    [
        (3, 2),
        (1, 0),
        (0, 0),  # floored at 0, doesn't go negative
    ],
)
def test_tick_ward_rounds_decrements_and_floors(rounds_remaining, expected):
    assert veil_ward.tick_ward_rounds(rounds_remaining) == expected


def test_tick_ward_rounds_fails_loud_on_negative():
    with pytest.raises(ValueError):
        veil_ward.tick_ward_rounds(-1)


def test_ward_rounds_expired_none_never_expires():
    assert veil_ward.ward_rounds_expired(None) is False


@pytest.mark.parametrize(
    "rounds_remaining,expected",
    [
        (1, False),
        (0, True),
        (-1, True),
    ],
)
def test_ward_rounds_expired(rounds_remaining, expected):
    assert veil_ward.ward_rounds_expired(rounds_remaining) == expected


_NOW = datetime(2026, 7, 8, 12, 0, 0, tzinfo=UTC)


def test_location_expires_at_permanent_is_none():
    assert veil_ward.location_expires_at(WardDuration(WardDurationKind.PERMANENT), _NOW) is None


def test_location_expires_at_encounter_is_none():
    assert veil_ward.location_expires_at(WardDuration(WardDurationKind.ENCOUNTER), _NOW) is None


def test_location_expires_at_real_time_offsets_now():
    duration = WardDuration(WardDurationKind.REAL_TIME, seconds=3600)
    assert veil_ward.location_expires_at(duration, _NOW) == _NOW + timedelta(seconds=3600)


def test_location_expires_at_rounds_raises():
    duration = WardDuration(WardDurationKind.ROUNDS, rounds=3)
    with pytest.raises(ValueError):
        veil_ward.location_expires_at(duration, _NOW)


def test_location_expires_at_fails_loud_on_naive_now():
    duration = WardDuration(WardDurationKind.PERMANENT)
    with pytest.raises(ValueError):
        veil_ward.location_expires_at(duration, datetime(2026, 7, 8, 12, 0, 0))


def test_ward_scope_kinds():
    assert WardScopeKind.ENCOUNTER == "encounter"
    assert WardScopeKind.LOCATION == "location"
    assert len(list(WardScopeKind)) == 2


def test_ward_scope_location_constructor():
    scope = WardScope.location("thornwatch_keep")
    assert scope.kind is WardScopeKind.LOCATION
    assert scope.id == "thornwatch_keep"


def test_ward_scope_encounter_constructor():
    scope = WardScope.encounter("combat_42")
    assert scope.kind is WardScopeKind.ENCOUNTER
    assert scope.id == "combat_42"


def test_ward_scope_is_frozen():
    scope = WardScope.location("thornwatch_keep")
    with pytest.raises(AttributeError):
        scope.id = "elsewhere"  # type: ignore[misc]


def test_ward_scope_equality_and_hash():
    a = WardScope.location("thornwatch_keep")
    b = WardScope.location("thornwatch_keep")
    assert a == b
    assert hash(a) == hash(b)
    assert len({a, b}) == 1


def test_ward_scope_kind_participates_in_identity():
    assert WardScope.location("x") != WardScope.encounter("x")


@pytest.mark.parametrize("bad_id", ["", None])
def test_ward_scope_fails_loud_on_empty_id(bad_id):
    """An empty scope id can silently resolve the wrong rows as unwarded."""
    with pytest.raises(ValueError):
        WardScope.location(bad_id)
    with pytest.raises(ValueError):
        WardScope.encounter(bad_id)
