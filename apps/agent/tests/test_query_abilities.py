import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from archetype_abilities_config_fixture import load_fixture_config, marshal_order_targets
from combat._helpers import place_actors
from livekit.agents.llm import ToolError
from livekit.agents.voice import RunContext

import abilities
import spells
import wild_shape
from combat_phase import advance_combat_phase
from combat_spatial import add_smoke, position, require_spatial
from query_tools import _query_abilities_impl
from session_data import CombatParticipant, CombatState, SessionData

pytestmark = pytest.mark.shipped_pack_pending


def _solo_player_state() -> CombatState:
    return place_actors(
        CombatState(
            combat_id="query-declarability",
            participants=[
                CombatParticipant(
                    id="test_player",
                    name="Test Player",
                    type="player",
                    initiative=10,
                    hp_current=10,
                    hp_max=10,
                    ac=10,
                )
            ],
            initiative_order=["test_player"],
        )
    )


@pytest.fixture
def mock_context():
    context = AsyncMock(spec=RunContext)
    session_data = AsyncMock(spec=SessionData)
    session_data.player_id = "test_player"
    session_data.acting_player_id = "test_player"
    session_data.location_id = "test_location"
    context.userdata = session_data
    return context


class TestQueryAbilities:
    def _dependencies(self, *, player=None, known=None, active_variant=None):
        queries = MagicMock()
        queries.get_player = AsyncMock(return_value=player)
        persistence = MagicMock()
        persistence.get_character_abilities = AsyncMock(return_value=known or [])
        persistence.get_active_variant = AsyncMock(return_value=active_variant)
        library = MagicMock()
        library.get_known = AsyncMock(return_value=[])
        return queries, persistence, library

    async def _read(self, context, dependencies):
        queries, persistence, library = dependencies
        return await _query_abilities_impl(
            context, queries=queries, persistence=persistence, character_spells_mod=library
        )

    @pytest.mark.asyncio
    async def test_surfaces_class_catalog_owned_elective_and_active_variant(self, mock_context):
        queries, persistence, library = self._dependencies(
            player={"class": "warrior", "level": 8},
            known=[{"ability_id": "warrior_cleaving_blow", "equipped": True}],
            active_variant="warrior_cleaving_blow_drathian",
        )

        payload = json.loads(await self._read(mock_context, (queries, persistence, library)))
        rows = {row["id"]: row for row in payload["abilities"]}
        catalog = abilities.get_archetype_abilities("warrior")
        expected_ids = {
            ability.id
            for ability in catalog
            if ability.ability_type in ("core", "reaction") or ability.id == "warrior_cleaving_blow"
        }

        assert set(rows) == expected_ids
        assert all(rows[ability.id]["name"] == ability.name for ability in catalog if ability.id in rows)
        reactions = [ability for ability in catalog if ability.ability_type == "reaction"]
        assert reactions
        assert all(rows[ability.id]["window"] == ability.window for ability in reactions)
        assert rows["warrior_cleaving_blow"]["active_variant_id"] == "warrior_cleaving_blow_drathian"
        assert rows["warrior_cleaving_blow"]["combat"] is True

    @pytest.mark.asyncio
    async def test_spell_backed_row_names_its_combat_spell_id(self, mock_context):
        dependencies = self._dependencies(player={"class": "cleric", "level": 1})

        payload = json.loads(await self._read(mock_context, dependencies))
        rows = {row["id"]: row for row in payload["abilities"]}

        assert rows["cleric_heal_wounds"]["spell_id"] == "divine_heal_wounds"

    @pytest.mark.asyncio
    async def test_every_emitted_row_agrees_with_declaration_gate(self, mock_context):
        catalog = load_fixture_config()
        assert catalog, "ability catalog walk produced no rows"
        emitted_ids = set()
        state = _solo_player_state()
        state.participants.append(CombatParticipant("foe", "Foe", "enemy", 5, 100, 100, 10))
        state.participants.append(CombatParticipant("ally", "Ally", "companion", 6, 100, 100, 10))
        state.participants.append(CombatParticipant("second_ally", "Second Ally", "companion", 7, 100, 100, 10))
        state.participants.append(CombatParticipant("player_ally", "Player Ally", "player", 8, 100, 100, 10))
        state.initiative_order.extend(("foe", "ally", "second_ally", "player_ally"))
        order_targets = marshal_order_targets("foe")
        actor = state.participants[0]
        actor.action_pool = [{"name": "Longsword", "damage": "1d8"}]
        place_actors(state)
        add_smoke(state, actor.id)
        step_destination = position(require_spatial(state), actor.id)

        archetype_ids = {ability.archetype_id for ability in catalog.values()}
        for archetype_id in sorted(archetype_ids):
            class_abilities = [ability for ability in catalog.values() if ability.archetype_id == archetype_id]
            known = [
                {"ability_id": ability.id, "equipped": True}
                for ability in class_abilities
                if ability.ability_type == "elective"
            ]
            for level in sorted({ability.level_requirement for ability in class_abilities}):
                actor.archetype_id = archetype_id
                actor.level = level
                dependencies = self._dependencies(player={"class": archetype_id, "level": level}, known=known)
                payload = json.loads(await self._read(mock_context, dependencies))

                for row in payload["abilities"]:
                    emitted_ids.add(row["id"])
                    published_declarable = row["ability_type"] != "reaction" and row.get("combat") is not False
                    action = row.get("spell_id", row["id"])
                    # The gate resolves an ACTION, and accepts every id it cannot resolve — so for a
                    # spell-backed row (the prompt tells the DM to declare its spell_id) acceptance
                    # alone certifies nothing: a row naming no real spell would pass here and blow up
                    # at resolution instead. Pin the id on the spell catalog the cast path reads.
                    declaration = {"type": "ability", "action": action, **order_targets.get(action, {})}
                    if action == wild_shape.DRUID_ABILITY:
                        declaration["argument_type"] = wild_shape.druid_profile()["forms"][0]["creature_id"]
                    if row["id"] == "warrior_rallying_shout":
                        declaration["target_id"] = "ally"
                    if row["id"] in (
                        "warrior_devastating_strike",
                        "warrior_cleaving_blow",
                        "rogue_dirty_trick",
                        "warrior_taunt",
                        "rogue_exploit_weakness",
                        "rogue_blade_flurry",
                    ):
                        declaration["target_id"] = "foe"
                    if row["id"] in (
                        "rogue_dirty_trick",
                        "rogue_vanish",
                        "rogue_smoke_bomb",
                        "warrior_taunt",
                        "warrior_iron_stance",
                        "marshal_war_cry",
                    ):
                        assert row["combat"] is True
                    if row["id"] in ("warrior_precision_strike", "warrior_reckless_assault"):
                        assert row["combat"] is True
                        assert row["declaration"] == {"kind": "attack", "rider": row["id"].removeprefix("warrior_")}
                    if row["id"] == "rogue_crippling_strike":
                        assert row["combat"] is True
                        assert row["declaration"] == {"kind": "attack", "rider": "crippling_strike"}
                    if row["id"] in ("rogue_exploit_weakness", "rogue_blade_flurry"):
                        assert row["combat"] is True and "declaration" not in row
                    recipe = row.get("declaration")
                    if recipe and recipe["kind"] == "ability_move":
                        declaration["destination"] = step_destination
                        declaration["action"] = row.get("active_variant_id", action)
                    elif recipe and recipe["kind"] == "attack":
                        declaration = {
                            "type": recipe["kind"],
                            "action": "Longsword",
                            "target_id": "foe",
                            "rider": recipe.get("rider") or recipe["riders"][0],
                        }
                        if modes := recipe.get("quick_fingers_mode"):
                            declaration["quick_fingers_mode"] = modes[0]
                    elif recipe:
                        assert recipe == {"kind": "ability", "targets": []}
                    if "spell_id" in row:
                        spell = spells.get_spell(row["spell_id"])
                        if spell.combat_damage:
                            declaration["target_id"] = "foe"
                            declaration["argument_type"] = next(iter(spell.combat_damage.get("choices", [])), "")
                    try:
                        advance_combat_phase(
                            state,
                            {"test_player": declaration},
                        )
                    except ValueError:
                        gate_accepted = False
                    else:
                        gate_accepted = True

                    assert gate_accepted is published_declarable, (
                        archetype_id,
                        level,
                        row["id"],
                    )

        assert "marshal_war_cry" in emitted_ids
        assert emitted_ids == set(catalog)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("player", [None, {}, {"class": None}])
    async def test_missing_player_or_class_fails_loud(self, mock_context, player):
        queries, persistence, _library = self._dependencies(player=player)

        with pytest.raises(ToolError, match="class"):
            await _query_abilities_impl(mock_context, queries=queries, persistence=persistence)

    @pytest.mark.asyncio
    async def test_class_with_no_catalog_abilities_fails_loud(self, mock_context):
        queries, persistence, library = self._dependencies(player={"class": "not_an_archetype", "level": 1})

        with pytest.raises(ToolError, match="not_an_archetype"):
            await self._read(mock_context, (queries, persistence, library))

    @pytest.mark.asyncio
    async def test_unknown_persisted_elective_is_a_tool_error(self, mock_context):
        queries, persistence, library = self._dependencies(
            player={"class": "warrior", "level": 8},
            known=[{"ability_id": "missing_catalog_ability", "equipped": True}],
        )

        with pytest.raises(ToolError, match="missing_catalog_ability"):
            await self._read(mock_context, (queries, persistence, library))

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("level", "expected"),
        [
            (1, {"bard_inspire"}),
            (9, {"bard_inspire", "bard_mass_inspire"}),
        ],
    )
    async def test_filters_catalog_abilities_by_player_level(self, mock_context, level, expected):
        queries, persistence, library = self._dependencies(player={"class": "bard", "level": level})

        payload = json.loads(await self._read(mock_context, (queries, persistence, library)))
        rows = {row["id"]: row for row in payload["abilities"]}
        ids = set(rows)

        assert expected <= ids
        assert ("bard_mass_inspire" in ids) is (level >= 9)
        assert rows["bard_inspire"]["combat"] is True
