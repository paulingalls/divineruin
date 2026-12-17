import json
import subprocess
import sys
from pathlib import Path

import pytest
from pack_files import pack_file

import role_archetypes
from role_archetypes import (
    create_npc_from_archetype,
    get_role_archetype,
    is_loaded,
    parse_role_archetype_row,
    set_role_archetypes,
    shift_disposition,
)

_CONTENT_PATH = pack_file("role_archetypes.json")

_RAW = json.loads(_CONTENT_PATH.read_text())

_COMBATANTS = {"fixture_watchkeeper", "fixture_smith"}

_NON_COMBATANTS = {"fixture_quay_vendor", "merchant_traveling"}


def _row(rid: str) -> dict:
    return next(e for e in _RAW if e["id"] == rid)


class TestParse:
    @pytest.mark.parametrize(
        "traits",
        [[], ["alert"] * 8, ["alert", "patient", "dry", "loyal", "direct", "wary", "calm", ""]],
    )
    def test_personality_traits_reject_short_duplicate_or_blank_pools(self, traits):
        bad = {**_row("fixture_watchkeeper"), "personality_traits": traits}
        with pytest.raises(ValueError, match="fixture_watchkeeper"):
            parse_role_archetype_row("fixture_watchkeeper", bad)

    def test_missing_personality_traits_fails_loud(self):
        bad = {k: v for k, v in _row("fixture_watchkeeper").items() if k != "personality_traits"}
        with pytest.raises(ValueError, match="fixture_watchkeeper"):
            parse_role_archetype_row("fixture_watchkeeper", bad)

    def test_combatants_carry_combat_stats(self):
        for rid in _COMBATANTS:
            a = parse_role_archetype_row(rid, _row(rid))
            assert a.combat_stats is not None
            assert isinstance(a.combat_stats.hp, int)
            assert a.combat_stats.action_pool  # non-empty

    def test_non_combatants_have_null_combat_stats(self):
        for rid in _NON_COMBATANTS:
            a = parse_role_archetype_row(rid, _row(rid))
            assert a.combat_stats is None

    def test_missing_required_field_fails_loud(self):
        bad = {k: v for k, v in _row("fixture_watchkeeper").items() if k != "default_disposition"}
        with pytest.raises(ValueError, match="fixture_watchkeeper"):
            parse_role_archetype_row("fixture_watchkeeper", bad)

    def test_wrong_typed_field_fails_loud(self):
        bad = {**_row("fixture_smith"), "price_modifier": "cheap"}
        with pytest.raises(ValueError, match="fixture_smith"):
            parse_role_archetype_row("fixture_smith", bad)

    def test_malformed_nested_combat_stats_fails_loud(self):
        bad = {**_row("fixture_watchkeeper"), "combat_stats": {"hp": "lots", "ac": 14}}
        with pytest.raises(ValueError, match="fixture_watchkeeper"):
            parse_role_archetype_row("fixture_watchkeeper", bad)

    def test_malformed_service_fails_loud(self):
        bad = {**_row("fixture_quay_vendor"), "services": [{"name": "lodging"}]}  # missing cost/cost_unit
        with pytest.raises(ValueError, match="fixture_quay_vendor"):
            parse_role_archetype_row("fixture_quay_vendor", bad)


class TestAccessors:
    def test_get_role_archetype_returns_loaded(self):
        assert is_loaded()
        guard = get_role_archetype("fixture_watchkeeper")
        assert guard.id == "fixture_watchkeeper"
        assert guard.role_type == "military"

    def test_get_unknown_role_fails_loud(self):
        with pytest.raises(ValueError, match="unknown_role"):
            get_role_archetype("unknown_role")

    def test_set_role_archetypes_seam(self):
        only = {"fixture_watchkeeper": parse_role_archetype_row("fixture_watchkeeper", _row("fixture_watchkeeper"))}
        set_role_archetypes(only)
        assert is_loaded()
        assert get_role_archetype("fixture_watchkeeper").id == "fixture_watchkeeper"
        with pytest.raises(ValueError):
            get_role_archetype("fixture_smith")
        set_role_archetypes({e["id"]: parse_role_archetype_row(e["id"], e) for e in _RAW})

    def test_module_globals_present(self):
        assert hasattr(role_archetypes, "load_role_archetypes")
        assert hasattr(role_archetypes, "create_npc_from_archetype")


class TestCreateNpcFromArchetype:
    def test_combatants_emit_combat_stats_as_plain_dict(self):
        for rid in _COMBATANTS:
            npc = create_npc_from_archetype(rid)
            cs = npc["combat_stats"]
            assert isinstance(cs, dict)  # plain dict, not a dataclass
            assert isinstance(cs.get("hp"), int)
            assert isinstance(cs.get("ac"), int)
            assert isinstance(cs.get("attributes"), dict)
            assert isinstance(cs.get("action_pool"), list)

    def test_non_combatants_emit_null_combat_stats(self):
        for rid in _NON_COMBATANTS:
            assert create_npc_from_archetype(rid)["combat_stats"] is None

    def test_combat_variants_propagated_when_present(self):
        npc = create_npc_from_archetype("fixture_watchkeeper")
        assert isinstance(npc["combat_variants"], list)
        assert any(v["name"] == "Elite Guard" for v in npc["combat_variants"])

    def test_overrides_win_and_supply_identity(self):
        npc = create_npc_from_archetype(
            "fixture_smith",
            {"id": "fixture_artisan", "name": "Ollo", "default_disposition": "friendly"},
        )
        assert npc["id"] == "fixture_artisan"
        assert npc["name"] == "Ollo"
        assert npc["default_disposition"] == "friendly"  # override beats archetype "neutral"
        assert npc["role_archetype"] == "fixture_smith"  # archetype link still recorded

    def test_tuple_carrying_override_normalizes_to_list(self):
        npc = create_npc_from_archetype("fixture_watchkeeper", {"knowledge_domains": ("a", "b")})
        assert npc["knowledge_domains"] == ["a", "b"]
        assert isinstance(npc["knowledge_domains"], list)

    def test_unknown_role_fails_loud(self):
        with pytest.raises(ValueError, match="unknown_role"):
            create_npc_from_archetype("unknown_role")


class TestShiftDisposition:
    def test_shifts_within_ladder(self):
        assert shift_disposition("neutral", -1) == "unfriendly"
        assert shift_disposition("neutral", 1) == "friendly"

    def test_clamps_at_both_ends(self):
        assert shift_disposition("hostile", -3) == "hostile"
        assert shift_disposition("trusted", 5) == "trusted"

    def test_rank_and_shift_follow_schema_order(self, tmp_path: Path) -> None:
        agent_dir = Path(role_archetypes.__file__).resolve().parent
        schema_path = agent_dir.parents[1] / "schema" / "role_archetypes.schema.json"
        schema = json.loads(schema_path.read_text())
        ladder = schema["$defs"]["disposition"]["enum"]
        ladder.append("scratch_exalted")
        (tmp_path / schema_path.name).write_text(json.dumps(schema))

        result = subprocess.check_output(
            [
                sys.executable,
                "-I",
                "-c",
                """
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import world_schema

world_schema._SCHEMA_DIR = Path(sys.argv[2])
from role_archetypes import DISPOSITIONS, disposition_rank, shift_disposition

ladder = json.loads(sys.argv[3])
print(json.dumps({
    "ladder": DISPOSITIONS,
    "ranks": [disposition_rank(tier) for tier in ladder],
    "zero_shifts": [shift_disposition(tier, 0) for tier in DISPOSITIONS],
    "last_shift": shift_disposition(ladder[-2], 1),
}))
""",
                str(agent_dir),
                str(tmp_path),
                json.dumps(ladder),
            ],
            text=True,
        )
        observed = json.loads(result)
        assert observed["ranks"][-1] == len(ladder) - 1
        assert observed["last_shift"] == ladder[-1]
        assert observed["ladder"] == ladder
        assert observed["ranks"] == list(range(len(ladder)))
        assert observed["zero_shifts"] == ladder

    def test_off_ladder_base_fails_loud(self):
        with pytest.raises(ValueError):
            shift_disposition("wary", 1)

    def test_off_ladder_raise_is_the_default(self):
        with pytest.raises(ValueError):
            shift_disposition("wary", 1, off_ladder="raise")


class TestShiftDispositionNeutralMode:
    """The unknown-disposition-contract decision tolerates corrupt live values as neutral."""

    def test_shifts_within_ladder(self):
        assert shift_disposition("neutral", 1, off_ladder="neutral") == "friendly"
        assert shift_disposition("neutral", -1, off_ladder="neutral") == "unfriendly"

    def test_clamps_at_both_ends(self):
        assert shift_disposition("trusted", 2, off_ladder="neutral") == "trusted"
        assert shift_disposition("hostile", -1, off_ladder="neutral") == "hostile"

    def test_unknown_base_defaults_to_neutral(self):
        assert shift_disposition("unknown", 1, off_ladder="neutral") == "friendly"
        assert shift_disposition("cautious", 1, off_ladder="neutral") == "friendly"

    def test_case_insensitive(self):
        assert shift_disposition("Neutral", 1, off_ladder="neutral") == "friendly"


class TestVoiceIds:
    def test_missing_voice_id_fails_loud(self):
        bad = {k: v for k, v in _row("fixture_watchkeeper").items() if k != "voice_id"}
        with pytest.raises(ValueError, match="fixture_watchkeeper"):
            parse_role_archetype_row("fixture_watchkeeper", bad)

    @pytest.mark.parametrize("value", ["role_guard", "GUARD", "", 123, None])
    def test_malformed_voice_id_fails_loud(self, value):
        bad = {**_row("fixture_watchkeeper"), "voice_id": value}
        with pytest.raises(ValueError, match="voice_id"):
            parse_role_archetype_row("fixture_watchkeeper", bad)

    def test_stat_block_carries_the_role_voice_and_an_override_beats_it(self):
        assert create_npc_from_archetype("fixture_watchkeeper")["voice_id"] == "ROLE_FIXTURE_WATCHKEEPER"
        override = create_npc_from_archetype("fixture_smith", {"voice_id": "FIXTURE_ARTISAN"})
        assert override["voice_id"] == "FIXTURE_ARTISAN"
