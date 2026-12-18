"""Fixtures for cast wiring and shared player and spell rows."""

import json
from unittest.mock import AsyncMock, MagicMock

from sample_fixtures import make_context, make_db_mod

from session_data import CombatState
from spell_casting import _cast_spell_impl
from spells import Spell


def _player(focus: int = 10, level: int = 5, *, patron: str = "orenthel") -> dict:
    return {
        "player_id": "player_1",
        "name": "Lyra",
        "class": "mage",
        "divine_favor": {"patron": patron},
        "level": level,
        "focus": {"current": focus, "max": 10},
    }


def _spell(
    *,
    spell_id: str = "test_spell",
    focus_cost: int = 10,
    resonance: int = 6,
    concentration: bool = False,
) -> Spell:
    return Spell(
        voice_class="non_area",
        verbal=True,
        hostile=True,
        id=spell_id,
        name="Test Spell",
        source="arcane",
        spell_tier="standard",
        focus_cost=focus_cost,
        mechanics="Deals force damage to one target.",
        narration_cue="A surge of raw power snaps outward.",
        audio_cue="SFX-001",
        sound_id="spell_arcane_force",
        resonance_by_source={"arcane": resonance},
        concentration=concentration,
    )


def _known(*spell_ids: str):
    module = MagicMock()
    module.get_known = AsyncMock(return_value=[{"spell_id": spell_id} for spell_id in spell_ids])
    return module


async def _cast(
    spell: Spell,
    *,
    focus: int = 10,
    level: int = 5,
    start_resonance: int = 0,
    patron: str = "orenthel",
    spells_mod=None,
    combat_state: CombatState | None = None,
):
    """Run the cast shell with fixture IO and an optional real spell catalog."""
    ctx = make_context()
    ctx.userdata.resonance.current = start_resonance
    ctx.userdata.combat_state = combat_state
    mock_db, _conn = make_db_mod()
    queries = MagicMock()
    row = _player(focus, level, patron=patron)
    queries.get_player = AsyncMock(return_value=row)
    queries.get_players_for_update = AsyncMock(side_effect=lambda ids, *, conn=None: {i: row for i in ids})
    persistence = MagicMock()
    persistence.update_player_resources = AsyncMock()
    mutations = MagicMock()
    mutations.update_player_resonance = AsyncMock()
    events = MagicMock()
    events.publish_resonance_changed = AsyncMock()
    if spells_mod is None:
        spells_mod = MagicMock()
        spells_mod.get_spell = MagicMock(return_value=spell)
    raw = await _cast_spell_impl(
        ctx,
        spell.id,
        db_mod=mock_db,
        queries_mod=queries,
        content_mod=MagicMock(get_location_terrain=AsyncMock(return_value="forest")),
        persistence_mod=persistence,
        resonance_mutations_mod=mutations,
        resonance_events_mod=events,
        spells_mod=spells_mod,
        character_spells_mod=_known(spell.id),
    )
    return json.loads(raw), ctx, persistence, mutations, events
