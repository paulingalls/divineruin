# proof-family: magic
"""Resolve the actual TypeScript registry under Bun; the Python key mirror cannot certify bundled asset resolution."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from acceptance.seeds import seed_known_spells
from sample_fixtures import make_context, make_mock_room, published_payloads

import db
import db_mutations_resonance
import db_queries
import event_types as E
import spells
from spell_casting import _cast_spell_impl

# Checks every shipped spell sound against the bundled asset registry.
pytestmark = pytest.mark.pack_acceptance

# tests/acceptance/<this file> -> parents[3] is the repo's apps/ dir.
_APPS_DIR = Path(__file__).resolve().parents[3]
_SOUNDS_DIR = _APPS_DIR / "mobile" / "assets" / "sounds"  # bundled copy the app loads
_MOBILE_DIR = _APPS_DIR / "mobile"

# One clean cantrip per spell source (focus_cost 0, non-concentration) so the real
# cast resolves without a target/gate; together they exercise the ice/radiant/nature
# palette families across arcane/divine/primal.
_CANTRIPS_BY_SOURCE = ("arcane_frost_touch", "divine_sacred_flame", "primal_thorn_whip")


async def _seed_player(pool, player_id: str, *, known_spells: tuple[str, ...] = (), **overrides) -> None:
    """Upsert a living players.data row with a full Focus pool (mirrors the M11 capstone)."""
    data = {"player_id": player_id, "class": "cleric", "level": 5, "focus": {"current": 10, "max": 10}}
    data.update(overrides)
    await pool.execute(
        "INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (player_id) DO UPDATE SET data = $2::jsonb",
        player_id,
        json.dumps(data),
    )
    await seed_known_spells(pool, player_id, known_spells)


def _all_spells() -> list[spells.Spell]:
    """The full loaded catalog, flattened across the closed source vocabulary."""
    return [s for src in ("arcane", "divine", "primal") for s in spells.get_spells_by_source(src)]


# --- 1. Every spell -> registry-valid key -> committed bundled asset on disk (AC1) ---


async def test_every_spell_maps_to_registry_key_and_bundled_asset(reset_db_pool: str) -> None:
    await spells.load_spells()
    catalog = _all_spells()
    assert catalog, "spell catalog is empty -- seed_content.seed() did not run"

    for spell in catalog:
        assert spell.sound_id in spells.SPELL_SOUND_KEYS, (
            f"{spell.id}: sound_id {spell.sound_id!r} is not a registry key"
        )
        asset = _SOUNDS_DIR / f"{spell.sound_id}.mp3"
        assert asset.exists(), f"{spell.id}: bundled asset missing at {asset}"


# --- 2. The TS registry resolves every catalog sound_id to a bundled asset (AC1, "against the registry") ---


def test_registry_resolves_every_catalog_sound_id_via_bun() -> None:
    """Execute the TypeScript registry rather than comparing a hand-copied Python model."""
    bun = shutil.which("bun")
    if bun is None:
        pytest.skip("bun not on PATH; the sound-registry.test.ts guard also runs in `bun run test:all`")
    result = subprocess.run(
        [bun, "test", "src/__tests__/sound-registry.test.ts"],
        cwd=_MOBILE_DIR,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, (
        f"TS registry<->catalog guard failed:\n--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )


# --- 3. A real cast deterministically emits PLAY_SOUND with a registry-valid key, no LLM (AC2 + E2E) ---


@pytest.mark.parametrize("spell_id", (*_CANTRIPS_BY_SOURCE, "arcane_fireball"))
async def test_real_cast_emits_deterministic_play_sound(reset_db_pool: str, spell_id: str) -> None:
    pool = await db.get_pool()
    caster_id = f"cap_m17_{spell_id}"
    await _seed_player(pool, caster_id, known_spells=(spell_id,))
    await spells.load_spells()
    spell = spells.get_spell(spell_id)

    room = make_mock_room()
    ctx = make_context(player_id=caster_id, room=room)

    async def observe_sound(data: bytes, **_transport: object) -> None:
        if json.loads(data)["type"] != E.PLAY_SOUND:
            return
        async with db.transaction() as observer:
            player = await db_queries.get_player(caster_id, conn=observer)
            track = await db_mutations_resonance.read_player_resonance(caster_id, conn=observer)
        assert player is not None
        assert player["focus"]["current"] == 10 - spell.focus_cost
        assert track["current"] == ctx.userdata.resonance.current == spell.resonance_by_source[spell.source]

    room.local_participant.publish_data.side_effect = observe_sound
    # The real cast entry point cast_spell delegates to -- no spells_mod injection, no LLM.
    await _cast_spell_impl(ctx, spell_id)

    play_sounds = [p for p in published_payloads(ctx.userdata.room) if p["type"] == E.PLAY_SOUND]
    assert len(play_sounds) == 1, (
        f"expected exactly one PLAY_SOUND for {spell_id}, "
        f"got types {[p['type'] for p in published_payloads(ctx.userdata.room)]}"
    )
    emitted = play_sounds[0]["sound_name"]
    # The whole chain ties here: cast -> emit -> registry-valid key -> committed asset.
    assert emitted == spell.sound_id
    assert emitted in spells.SPELL_SOUND_KEYS
    assert (_SOUNDS_DIR / f"{emitted}.mp3").exists()
