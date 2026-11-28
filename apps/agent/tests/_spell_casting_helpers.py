"""Shared fixtures for the spell-casting suites, split out of test_spell_casting.py.

Every ``_cast*`` helper here drives a tool's ``_impl`` directly with a mock RunContext plus
injected mock db/queries/persistence/resonance-mutations mods (the sample_fixtures seam, the
ability_tools precedent) — our own seams only. spells/resonance/leveling run REAL: the
seed_spells autouse fixture in tests/conftest.py supplies the live catalog, and resonance +
cantrip dice are pure. Casts needing a precise focus_cost/source inject a controlled Spell via
a mock spells_mod so the arithmetic is independent of catalog tuning; pass the real module
(TestCastSpellRealCatalog) to exercise the catalog end-to-end.
"""

import json
from unittest.mock import AsyncMock, MagicMock

from sample_fixtures import make_context, make_db_mod

from session_data import CombatState
from spell_casting import _cast_spell_impl
from spells import Spell, SpellSource, SpellTier


def _player(focus: int = 10, level: int = 5) -> dict:
    return {
        "player_id": "player_1",
        "name": "Lyra",
        "class": "mage",
        "divine_favor": {"patron": "orenthel"},
        "level": level,
        "focus": {"current": focus, "max": 10},
    }


def _spell(
    *,
    spell_id: str = "test_spell",
    source: SpellSource = "arcane",
    tier: SpellTier = "standard",
    focus_cost: int = 10,
    name: str = "Test Spell",
    resonance: int = 6,
    concentration: bool = False,
) -> Spell:
    # resonance_by_source carries the designed per-spell Resonance the cast path reads
    # (decision resonance-by-source-ssot); default 6 keeps the canonical "flickering"
    # fixture. Pass resonance= to control it (0 for cantrips, a formula-deviating value
    # to prove the catalog wins). concentration= flags a concentration spell (story-006).
    return Spell(
        verbal=True,
        hostile=True,
        id=spell_id,
        name=name,
        source=source,
        spell_tier=tier,
        focus_cost=focus_cost,
        mechanics="Deals force damage to one target.",
        narration_cue="A surge of raw power snaps outward.",
        audio_cue="SFX-001",
        resonance_by_source={source: resonance},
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
    player: dict | None = None,
    spells_mod=None,
    combat_state: CombatState | None = None,
):
    """Invoke _cast_spell_impl with mock db/queries/persistence/mutations.

    Returns (parsed_packet, ctx, persistence_mock, mutations_mock, events_mock).
    spells_mod defaults to a mock returning `spell`; pass the real module for
    catalog tests. Notably this injects NO ward_resolution_mod, so the cast
    resolves its ward through the production default path; pass combat_state to
    put a scope ward in front of it.
    """
    ctx = make_context()
    ctx.userdata.resonance.current = start_resonance
    ctx.userdata.combat_state = combat_state
    mock_db, _conn = make_db_mod()
    queries = MagicMock()
    _lock_row = player if player is not None else _player(focus, level)
    queries.get_player = AsyncMock(return_value=_lock_row)
    # story-008: the OOC caster row now comes from the id-ordered get_players_for_update batch.
    queries.get_players_for_update = AsyncMock(side_effect=lambda ids, *, conn=None: {i: _lock_row for i in ids})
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
