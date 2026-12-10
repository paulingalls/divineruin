"""Apply out-of-combat conditions to players.data and in-combat conditions to the working CombatState."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents.llm import ToolError
from pack_files import pack_file
from sample_fixtures import make_context, make_db_mod

import conditions
import spell_casting
from spells import Spell, parse_spell_row

pytestmark = pytest.mark.shipped_pack_pending

_CATALOG = {row["id"]: row for row in json.loads(pack_file("spells.json").read_text())}


def test_parse_carries_applies_condition():
    spell = parse_spell_row("divine_bless", _CATALOG["divine_bless"])
    assert spell.applies_condition == "blessed"


def test_parse_without_applies_condition_defaults_none():
    spell = parse_spell_row("arcane_bolt", _CATALOG["arcane_bolt"])
    assert spell.applies_condition is None


def test_parse_unknown_applies_condition_fails_loud():
    with pytest.raises(ValueError, match="applies_condition"):
        parse_spell_row("divine_bless", {**_CATALOG["divine_bless"], "applies_condition": "not_a_condition"})


def _bless_spell(applies_condition: str | None = "blessed", *, focus_cost: int = 0) -> Spell:
    """A divine spell (resonance 0, default focus 0) that resolves past the Focus/Resonance gates
    with no side-effects but the producer hook — only applies_condition matters here. Bump
    focus_cost to exercise the affordability gate (Spell is frozen, so set it at construction)."""
    return Spell(
        voice_class="non_area",
        verbal=True,
        hostile=False,
        id="divine_bless",
        name="Bless",
        source="divine",
        spell_tier="minor",
        focus_cost=focus_cost,
        mechanics="An ally gains +1d4 on attacks and saves.",
        narration_cue="Warmth settling into bones.",
        audio_cue="",
        resonance_by_source={"divine": 0},
        concentration=False,
        applies_condition=applies_condition,
    )


def _caster(player_id: str = "caster_1", conditions_list: list | None = None) -> dict:
    return {
        "player_id": player_id,
        "name": "Caster",
        "class": "cleric",
        "level": 5,
        "focus": {"current": 10, "max": 10},
        "conditions": conditions_list if conditions_list is not None else [],
    }


async def _cast_ooc(
    spell: Spell,
    *,
    caster: dict,
    target_id: str | None = None,
    rows: dict | None = None,
    party_member_ids: list[str] | None = None,
    companion_id: str | None = None,
):
    """Drive _cast_spell_impl out of combat (make_context -> no combat_state -> in_combat False).
    Returns (packet, conditions_mutations mock, get_player mock) for producer assertions.
    ``party_member_ids`` (M4.8 story-007 party gate) must include any non-caster target — the OOC
    producer now refuses a target that is neither a party member nor the caster's companion."""
    ctx = make_context(player_id=caster["player_id"], party_member_ids=party_member_ids, companion_id=companion_id)
    mock_db, _conn = make_db_mod()
    table = {caster["player_id"]: caster, **(rows or {})}

    async def _get_player(pid, *, conn=None, for_update=False):
        return table.get(pid)

    async def _get_players_for_update(pids, *, conn=None):
        return {pid: table[pid] for pid in pids if pid in table}

    queries = MagicMock(
        get_player=AsyncMock(side_effect=_get_player),
        get_players_for_update=AsyncMock(side_effect=_get_players_for_update),
    )
    persistence = MagicMock(update_player_resources=AsyncMock())
    res_mut = MagicMock(update_player_resonance=AsyncMock())
    events = MagicMock(publish_resonance_changed=AsyncMock())
    spells_mod = MagicMock(get_spell=MagicMock(return_value=spell))
    cond_mut = MagicMock(save_many_player_conditions=AsyncMock())
    library = MagicMock(get_known=AsyncMock(return_value=[{"spell_id": spell.id}]))
    raw = await spell_casting._cast_spell_impl(
        ctx,
        spell.id,
        target_id=target_id,
        db_mod=mock_db,
        queries_mod=queries,
        persistence_mod=persistence,
        resonance_mutations_mod=res_mut,
        resonance_events_mod=events,
        spells_mod=spells_mod,
        conditions_mod=conditions,
        conditions_mutations_mod=cond_mut,
        character_spells_mod=library,
    )
    return json.loads(raw), cond_mut, queries.get_players_for_update


@pytest.mark.asyncio
async def test_ooc_cast_no_applies_condition_does_not_persist():
    packet, cond_mut, _gp = await _cast_ooc(_bless_spell(applies_condition=None), caster=_caster())

    assert "condition_applied" not in packet
    cond_mut.save_many_player_conditions.assert_not_awaited()


@pytest.mark.asyncio
async def test_ooc_cast_on_non_player_target_narrates_without_persist():
    # Regression guard (finding #1): buffing the caster's COMPANION (an allowlisted narrate-only
    # target, no players.data row) must NOT hard-error — it narrates condition_applied for the DM
    # and writes nothing (M4.8 story-007's companion allowlist, replacing the old any-absent-id
    # narrate-only fallback the party gate now closes).
    packet, cond_mut, _gp = await _cast_ooc(_bless_spell(), caster=_caster(), target_id="kael", companion_id="kael")

    assert packet["condition_applied"] == "blessed"  # DM still voices the buff
    cond_mut.save_many_player_conditions.assert_not_awaited()  # no players.data write for a companion


@pytest.mark.asyncio
async def test_ooc_unaffordable_cast_persists_nothing():
    # Finding #10: the producer is gated AFTER the Focus check, so a refused/unaffordable cast must
    # produce no condition. A focus_cost=3 spell against a 2-Focus caster raises ToolError before the
    # producer hook ever runs — nothing persisted, no packet returned.
    broke_caster = _caster("broke_1")
    broke_caster["focus"] = {"current": 2, "max": 10}
    with pytest.raises(ToolError):
        await _cast_ooc(_bless_spell(focus_cost=3), caster=broke_caster)
