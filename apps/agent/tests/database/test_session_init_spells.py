"""Tests for the spells section of get_session_init_payload (story-007).

The character sheet shows the player's spells (magic.md:299). The payload carries
both the always-known CORE spells (archetype_abilities, spell-backed) and the
learned/prepared ELECTIVE spells (character_spells), each enriched from the catalog
to {spell_id, name, spell_tier, focus_cost, is_prepared}. Core rows are always
prepared; a learned spell that is also core is deduped out of `learned`.
"""

import json
from unittest.mock import AsyncMock, patch

import pytest
from inventory_snapshot_fixture import snapshot_query
from sample_fixtures import patch_location_reads

import db_session_queries
from abilities import Ability, Cost
from spells import Spell, SpellTier


def _spell(spell_id: str, name: str, tier: SpellTier, focus: int) -> Spell:
    return Spell(
        voice_class="non_area",
        verbal=True,
        hostile=True,
        id=spell_id,
        name=name,
        source="arcane",
        spell_tier=tier,
        focus_cost=focus,
        mechanics="m",
        narration_cue="n",
    )


def _core_ability(spell_id: str) -> Ability:
    return Ability(
        voice_class="spell",
        id=f"mage_{spell_id}",
        archetype_id="mage",
        name="core",
        ability_type="core",
        level_requirement=1,
        cost=Cost(stamina=0, focus=0, scaling=None),
        effect="e",
        narration_cue="n",
        spell_id=spell_id,
    )


_CATALOG = {
    "arcane_bolt": _spell("arcane_bolt", "Arcane Bolt", "cantrip", 0),
    "arcane_fireball": _spell("arcane_fireball", "Fireball", "major", 5),
}


def _mage_pool() -> AsyncMock:
    pool = AsyncMock()
    pool.fetchrow = AsyncMock(
        return_value={
            "data": json.dumps({"name": "Lyra", "location_id": "tavern", "class": "mage"}),
            "patron_revision": 0,
        }
    )
    pool.fetch = AsyncMock(return_value=[])
    return pool


class TestSessionInitSpells:
    @pytest.mark.asyncio
    async def test_no_spells_yields_empty_sections(self):
        with (
            patch("db.get_pool", return_value=_mage_pool()),
            patch("db_queries.get_inventory_snapshot", snapshot_query([], revision="0")),
            patch_location_reads({"id": "tavern"}),
            patch("character_spells.get_known", AsyncMock(return_value=[])),
            patch("abilities.get_archetype_abilities", return_value=()),
            patch("spells.get_spell", side_effect=lambda sid: _CATALOG[sid]),
        ):
            result = await db_session_queries.get_session_init_payload("p1", world_time="evening")

        assert result["spells"] == {"core": [], "learned": []}

    @pytest.mark.asyncio
    async def test_unresolvable_spell_is_skipped_not_fatal(self):
        # A character_spells row whose catalog entry is missing must not blank the whole
        # session payload — it is skipped (logged), the rest of the payload survives.
        known = [
            {"spell_id": "ghost_spell", "acquisition_track": "training", "is_prepared": True, "bonus_variant": None},
            {
                "spell_id": "arcane_fireball",
                "acquisition_track": "training",
                "is_prepared": True,
                "bonus_variant": None,
            },
        ]

        def lookup(sid: str) -> Spell:
            if sid not in _CATALOG:
                raise ValueError(f"Unknown spell: {sid!r}")
            return _CATALOG[sid]

        with (
            patch("db.get_pool", return_value=_mage_pool()),
            patch("db_queries.get_inventory_snapshot", snapshot_query([], revision="0")),
            patch_location_reads({"id": "tavern"}),
            patch("character_spells.get_known", AsyncMock(return_value=known)),
            patch("abilities.get_archetype_abilities", return_value=()),
            patch("spells.get_spell", side_effect=lookup),
        ):
            result = await db_session_queries.get_session_init_payload("p1", world_time="evening")

        assert [s["spell_id"] for s in result["spells"]["learned"]] == ["arcane_fireball"]
        assert "character" in result  # rest of the payload intact
