# proof-family: magic
"""Read the real seeded racial table rather than the JSON fixture."""

from __future__ import annotations

from acceptance.seeds import seed_player_with_pools
from sample_fixtures import make_context

import db
import db_mutations_concentration
import racial_resonance
import spells
from spell_casting import _cast_spell_impl


async def test_second_concentration_cast_replaces_the_first(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m34_concentration"
    await seed_player_with_pools(
        pool,
        player_id=player_id,
        focus_current=18,
        known_spells=("arcane_fly", "arcane_invisibility"),
    )
    await spells.load_spells()

    ctx = make_context(player_id)  # one session -> concentration carried across casts

    await _cast_spell_impl(ctx, "arcane_fly")  # concentration spell, focus 3
    first = await db_mutations_concentration.read_player_concentration(player_id, conn=pool)
    assert first["spell_id"] == "arcane_fly"

    await _cast_spell_impl(ctx, "arcane_invisibility")  # second concentration spell, focus 3
    second = await db_mutations_concentration.read_player_concentration(player_id, conn=pool)
    assert second["spell_id"] == "arcane_invisibility"  # the first ended; one active concentration
    assert ctx.userdata.concentration.spell_id == "arcane_invisibility"


async def test_racial_table_loads_every_race_from_db(reset_db_pool: str) -> None:
    await racial_resonance.load_racial_resonance()  # read the table FROM THE DB (not a fixture)

    get = racial_resonance.get_racial_resonance_modifier
    assert get("human", "decay_bonus") == 1
    assert get("korath", "primal_reduction") == 1
    assert get("thessyn", "flickering_threshold_bonus") == 1
    assert get("fennick", "echo_save_advantage") is True
    assert get("draethar", "inner_fire_resonance_reduction") == 3
    assert get("draethar", "inner_fire_self_damage") == "1d6"
    assert get("elari", "veil_sense") is True
    assert get("elari", "resonance_arcana_bonus") == 1
