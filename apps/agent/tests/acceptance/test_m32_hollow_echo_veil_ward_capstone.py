"""Use distinct player ids because the seeded database is shared."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from acceptance import seeds
from acceptance.seeds import seed_player_with_pools
from sample_fixtures import make_context

import db
import db_mutations_resonance
import db_mutations_veil_ward
import db_queries
import event_types as E
import racial_resonance
import resonance
import session_hydration
import spells
from event_bus import EventBus
from spell_casting import _cast_spell_impl
from veil_ward import WardScope

pytestmark = pytest.mark.shipped_pack_pending

# The scope this capstone raises its ward over (M24). It must be a location NO other test uses:
# a ward is scope-owned, so unlike the per-player row it replaced, a ward left at a shared
# location leaks into every other test that hydrates there (it would silently halve their casts).
_WARD_LOCATION = "cap_m32_warded_hall"

# arcane_fireball: focus_cost 5, resonance_by_source.arcane 3. Under per-round (cast-paced)
# decay (story-010) each post-first cast nets +2 (3 generated - 1 base decay), so the bands
# walk 0 -> 3 -> 5 -> 7 -> 9 over 4 casts; Overreach (9) lands on cast 4. Focus 20 funds 4 casts.
_SPELL_ID = "arcane_fireball"


async def _focus_current(player_id: str) -> int:
    """Read the Focus pool back from players.data JSONB on real PG."""
    player = await db_queries.get_player(player_id, conn=await db.get_pool())
    assert player is not None
    return player["focus"]["current"]


async def test_overreach_cast_fires_hollow_echo_and_persists(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m32_overreach"
    # 20 Focus funds 4 casts at focus 5: per-round decay (story-010) makes each post-first cast
    # net +2, so the Veil tears at Overreach on cast 4, not cast 3.
    await seed_player_with_pools(pool, player_id=player_id, focus_current=20, known_spells=(_SPELL_ID,))
    await seeds._set_race(pool, player_id, "vaelti")
    await spells.load_spells()
    await racial_resonance.load_racial_resonance()

    spell = spells.get_spell(_SPELL_ID)
    gen = spell.resonance_by_source[spell.source]  # 3 per cast (catalog SSOT)

    ctx = make_context(player_id)
    ctx.userdata.event_bus = EventBus()
    player = await db_queries.get_player(player_id, conn=pool)
    assert player is not None
    await session_hydration.hydrate_session_state(ctx.userdata, player, conn=pool)
    cumulative = 0
    casts = 4
    for cast_index in range(casts):
        packet = json.loads(await _cast_spell_impl(ctx, _SPELL_ID))
        # Cast-paced decay sheds one round (base 1 for Vaelti) before this cast
        # generates: 0 -> 3 -> 5 -> 7 -> 9, crossing stable -> flickering -> overreach.
        cumulative = resonance.apply_resonance_decay(cumulative, 0) + gen

        # The cast packet and the persisted DB Resonance agree at every step.
        persisted = await db_mutations_resonance.read_player_resonance(player_id, conn=pool)
        assert persisted["current"] == cumulative
        assert packet["state"] == persisted["state"]

        echo_events = [
            event.event_type
            for event in ctx.userdata.event_bus.drain()
            if event.event_type in (E.VAELTI_ECHO_WARNING, E.HOLLOW_ECHO_RESULT)
        ]
        if cast_index < casts - 1:
            assert not echo_events
            assert "hollow_echo" not in packet  # stable(3)/flickering(5,7) — no echo yet
        else:
            # Cast 4: Resonance 9 -> Overreach tears the Veil; a Hollow Echo is produced.
            assert echo_events == [E.VAELTI_ECHO_WARNING, E.HOLLOW_ECHO_RESULT]
            assert packet["state"] == "overreach"
            echo = packet["hollow_echo"]
            assert echo["band"] and echo["name"] and echo["effect"]

    # Focus deducted once per cast, nothing halved on the cost (the ward dampens generation).
    assert await _focus_current(player_id) == 20 - casts * spell.focus_cost


async def test_active_veil_ward_halves_resonance_generation(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m32_warded"
    await seed_player_with_pools(pool, player_id=player_id, focus_current=18, known_spells=(_SPELL_ID,))
    # Raise the ward the way activate_veil_ward leaves the world: persisted on the LOCATION SCOPE,
    # never on the player row. The cast path reads it back from the DB.
    scope = WardScope.location(_WARD_LOCATION)
    await db_mutations_veil_ward.write_ward(scope, "mage", None, dismissible=True, conn=pool)
    await spells.load_spells()

    spell = spells.get_spell(_SPELL_ID)
    base = spell.resonance_by_source[spell.source]  # 3 unwarded baseline
    assert base > 1  # halving is observable (3 -> 1, not 0 -> 0)

    # No in-memory flag to set: the cast path resolves the ward from veil_wards itself (M24
    # story-004), so this capstone now proves halving against the real row written above rather
    # than against a hand-set boolean.
    ctx = make_context(player_id, _WARD_LOCATION)

    packet = json.loads(await _cast_spell_impl(ctx, _SPELL_ID))

    assert packet["ward_active"] is True
    assert packet["resonance_generated"] == base // 2  # halved: 3 -> 1
    assert packet["state"] == "stable"  # 1 Resonance

    # The halved value (1), not the unwarded baseline (3), is what persisted.
    persisted = await db_mutations_resonance.read_player_resonance(player_id, conn=pool)
    assert persisted["current"] == base // 2
    # The ward is still up — and it lives on the scope, not on the caster's row.
    assert await db_mutations_veil_ward.read_active_ward(scope, conn=pool) is not None


async def test_expired_ward_does_not_halve_the_cast(reset_db_pool: str) -> None:
    """Wards expire lazily; certify the next cast stops halving rather than inferring it from a separate reader."""
    pool = await db.get_pool()
    player_id = "cap_m32_expired"
    location = "cap_m32_expired_hall"
    await seed_player_with_pools(pool, player_id=player_id, focus_current=18, known_spells=(_SPELL_ID,))

    scope = WardScope.location(location)
    past = datetime.now(UTC) - timedelta(hours=1)
    await db_mutations_veil_ward.write_ward(scope, "artificer", past, dismissible=False, conn=pool)
    await spells.load_spells()

    spell = spells.get_spell(_SPELL_ID)
    base = spell.resonance_by_source[spell.source]

    # Pit a STALE mirror against the expired row: the session still believes it is warded, exactly
    # as it would after the ward lapsed mid-session. Without this the test would pass vacuously —
    # the old in-memory flag was False here too. The cast must ignore the mirror and read the DB.
    ctx = make_context(player_id, location)
    ctx.userdata.location_ward = {"source": "artificer", "expires_at": past, "dismissible": False}

    packet = json.loads(await _cast_spell_impl(ctx, _SPELL_ID))

    assert packet["ward_active"] is False
    assert packet["resonance_generated"] == base  # unhalved: the ward has lapsed
    # The row is still there — the read hid it, no tick loop deleted it.
    assert await pool.fetchval("SELECT count(*) FROM veil_wards WHERE scope_id = $1", location) == 1


async def test_walking_out_of_a_warded_location_stops_the_halving(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m32_walker"
    warded, plain = "cap_m32_walk_warded", "cap_m32_walk_plain"
    await seed_player_with_pools(pool, player_id=player_id, focus_current=18, known_spells=(_SPELL_ID,))
    await db_mutations_veil_ward.write_ward(WardScope.location(warded), "cleric", None, dismissible=True, conn=pool)
    await spells.load_spells()

    spell = spells.get_spell(_SPELL_ID)
    base = spell.resonance_by_source[spell.source]

    inside = json.loads(await _cast_spell_impl(make_context(player_id, warded), _SPELL_ID))
    assert inside["ward_active"] is True
    assert inside["resonance_generated"] == base // 2

    # Same player, same spell, one location over.
    outside = json.loads(await _cast_spell_impl(make_context(player_id, plain), _SPELL_ID))
    assert outside["ward_active"] is False
    assert outside["resonance_generated"] == base
