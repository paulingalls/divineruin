"""Validated, process-cached patron content shared by agent consumers."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from condition_catalog import ConditionSpec
    from creation_deities import DeityData
    from god_whisper_data import GodWhisperProfile

CATALOG_TABLE = "god_agent_state"

_gods: list[dict] = []
_roster: frozenset[str] = frozenset()
_registry: dict[str, str] = {}


def is_loaded() -> bool:
    return bool(_gods)


def archetype_ids() -> frozenset[str]:
    load_gods()
    return _roster


def engine_implementations() -> dict[str, str]:
    load_gods()
    return _registry


def parse_engine_implementations(value: object) -> dict[str, str]:
    registry = _object(value, "engine_implementations")
    if not registry:
        _fail("engine_implementations", "expected nonempty registry")
    for key, target in registry.items():
        _text(key, "engine_implementations.id")
        _text(target, f"engine_implementations.{key}")
    return registry


async def load_engine_implementations() -> dict[str, str]:
    from db import fetch_catalog
    from production_preflight import PreflightError

    try:
        rows = await fetch_catalog("SELECT id, data FROM engine_implementations")
        return parse_engine_implementations(rows["engine_implementations"])
    except Exception as exc:
        raise PreflightError("Content preflight failed: engine_implementations") from exc


_TIERS = {"acknowledged", "devoted", "exalted"}
_MODIFIERS = {
    "flickering_damage_dice": ({"arcane_flickering"}, "positive_integer"),
    "generation_delta": (
        {"combat_aid", "natural_ground", "hidden_or_stealthed", "unvisited_location"},
        "negative_integer",
    ),
    "ward_penalty_immunity": ({"inside_active_veil_ward"}, "true"),
    "primal_multiplier_steps": ({"primal_on_natural_ground"}, "negative_integer"),
    "generation_override": ({"healing", "target_at_zero_hp"}, "nonnegative_integer"),
    "generation_multiplier": ({"wrongdoer_target"}, "positive_fraction_at_most_one"),
    "echo_roll_choice": ({"overreach"}, "integer_at_least_two"),
}


def _fail(path: str, reason: str) -> None:
    raise ValueError(f"{path}: {reason}")


def _object(value: object, path: str, keys: set[str] | None = None) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected object")
    if keys is not None:
        for key in sorted(keys - value.keys()):
            _fail(f"{path}.{key}", "required field")
        for key in sorted(value.keys() - keys):
            _fail(f"{path}.{key}", "unknown field")
    return value


def _text(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{path}: expected nonblank string")
    return value


def _modifier(value: object, path: str) -> None:
    modifier = _object(value, path, {"kind", "applies_to", "value"})
    kind = _text(modifier["kind"], f"{path}.kind")
    if kind not in _MODIFIERS:
        _fail(f"{path}.kind", "unknown modifier kind")
    predicates, rule = _MODIFIERS[kind]
    predicate = _text(modifier["applies_to"], f"{path}.applies_to")
    if predicate not in predicates:
        _fail(f"{path}.applies_to", f"incompatible with {kind}")
    number = modifier["value"]
    if rule == "true":
        valid = number is True
    elif type(number) not in (int, float) or not math.isfinite(number):
        valid = False
    elif rule == "positive_fraction_at_most_one":
        valid = 0 < number <= 1
    else:
        valid = (
            number % 1 == 0
            and {
                "positive_integer": number > 0,
                "negative_integer": number < 0,
                "nonnegative_integer": number >= 0,
                "integer_at_least_two": number >= 2,
            }[rule]
        )
    if not valid:
        _fail(f"{path}.value", f"expected {rule}")


def _readiness(fields: dict, path: str, registry: dict[str, str]) -> None:
    if fields["status"] not in {"active", "pending"}:
        _fail(f"{path}.status", "unknown status")
    _engine_resolution(fields, path, registry)


def _engine_resolution(fields: dict, path: str, registry: dict[str, str]) -> None:
    if "resolution" in fields and _text(fields["resolution"], f"{path}.resolution") not in {"narrated", "engine"}:
        _fail(f"{path}.resolution", "unknown resolution")
    if "implementation_id" in fields:
        _text(fields["implementation_id"], f"{path}.implementation_id")
    if (
        fields["status"] == "active"
        and fields.get("resolution") == "engine"
        and fields.get("implementation_id") not in registry
    ):
        _fail(f"{path}.implementation_id", "active engine effect requires a registered implementation")


def _layer_1(value: object, path: str, registry: dict[str, str]) -> None:
    gift = _object(value, path)
    for field in ("id", "name", "effect", "trigger", "recharge", "status"):
        if field not in gift:
            _fail(f"{path}.{field}", "required field")
        _text(gift[field], f"{path}.{field}")
    if gift["status"] != "active":
        _fail(f"{path}.status", "unknown status")
    if gift["recharge"] not in {"always", "per_encounter", "short_rest", "long_rest"}:
        _fail(f"{path}.recharge", "unknown recharge")
    _engine_resolution(gift, path, registry)


def _context_clause(clause: dict, path: str) -> None:
    tag = _text(clause["synergy_context"], f"{path}.synergy_context")
    if tag == "none" or not re.fullmatch(r"[a-z0-9]+(?:_[a-z0-9]+)*", tag):
        _fail(f"{path}.synergy_context", "expected snake_case tag other than none")
    if clause["skill"] is not None:
        _text(clause["skill"], f"{path}.skill")
    bonus = clause["bonus"]
    if type(bonus) not in (int, float) or not bonus > 0 or bonus % 1 != 0:
        _fail(f"{path}.bonus", "expected positive integer")


def _matrix(value: object, path: str, roster: frozenset[str], registry: dict[str, str]) -> None:
    matrix = _object(value, path)
    if matrix.keys() != roster:
        _fail(
            path,
            "expected exact archetype roster; missing="
            + str(sorted(roster - matrix.keys()))
            + "; unknown="
            + str(sorted(matrix.keys() - roster)),
        )
    for archetype, entry in matrix.items():
        row_path = f"{path}.{archetype}"
        row = _object(entry, row_path, {"type", "name", "clauses"})
        if row["type"] not in ("natural", "divine", "unexpected"):
            _fail(f"{row_path}.type", "unknown synergy type")
        _text(row["name"], f"{row_path}.name")
        if not isinstance(row["clauses"], list) or not row["clauses"]:
            _fail(f"{row_path}.clauses", "expected nonempty array")
        for i, entry in enumerate(row["clauses"]):
            clause_path = f"{row_path}.clauses[{i}]"
            clause = _object(entry, clause_path)
            context = clause.get("kind") == "context_check"
            fields = {"effect", "status", "resolution"} | ({"implementation_id"} & clause.keys())
            if context:
                fields |= {"kind", "synergy_context", "skill", "bonus"}
            _object(clause, clause_path, fields)
            if context:
                _context_clause(clause, clause_path)
            _text(clause["effect"], f"{clause_path}.effect")
            _text(clause["status"], f"{clause_path}.status")
            _text(clause["resolution"], f"{clause_path}.resolution")
            _readiness(clause, clause_path, registry)


def parse_gods(entries: object, roster: frozenset[str], registry: dict[str, str]) -> list[dict]:
    if not isinstance(entries, list) or not entries:
        raise ValueError("gods: expected nonempty array")
    patrons: set[str] = set()
    ability_ids: set[str] = set()
    for index, entry in enumerate(entries):
        row = _object(entry, f"gods[{index}].god_id")
        patron = _text(row.get("god_id"), f"gods[{index}].god_id")
        if patron in patrons:
            _fail(f"{patron}.god_id", "duplicate patron")
        patrons.add(patron)
        _layer_1(row.get("layer_1_gift"), f"{patron}.layer_1_gift", registry)
        path = f"{patron}.layer_2_resonance"
        layer = _object(row.get("layer_2_resonance"), path, {"name", "effect", "modifiers"})
        for field in ("name", "effect"):
            _text(layer[field], f"{path}.{field}")
        modifiers = layer["modifiers"]
        if not isinstance(modifiers, list) or not modifiers:
            _fail(f"{path}.modifiers", "expected nonempty array")
        for i, modifier in enumerate(modifiers):
            _modifier(modifier, f"{path}.modifiers[{i}]")
        path = f"{patron}.layer_3_tier_abilities"
        tiers = _object(row.get("layer_3_tier_abilities"), path, _TIERS)
        for tier, ability in tiers.items():
            ability_path = f"{path}.{tier}"
            fields = _object(
                ability,
                ability_path,
                {"id", "name", "effect", "recharge", "status", "resolution"}
                | ({"implementation_id"} & _object(ability, ability_path).keys()),
            )
            for field, value in fields.items():
                _text(value, f"{ability_path}.{field}")
            ability_id = fields["id"]
            if not re.fullmatch(re.escape(patron) + r"_[a-z0-9]+(?:_[a-z0-9]+)*", ability_id):
                _fail(f"{ability_path}.id", "expected patron-prefixed snake_case")
            if ability_id in ability_ids:
                _fail(f"{ability_path}.id", "duplicate ability id")
            ability_ids.add(ability_id)
            if fields["recharge"] not in {"always", "short_rest", "long_rest", "per_session"}:
                _fail(f"{ability_path}.recharge", "unknown recharge")
            _readiness(fields, ability_path, registry)
        path = f"{patron}.layer_4_synergy_matrix"
        if "layer_4_synergy_matrix" not in row:
            _fail(path, "required field")
        _matrix(row["layer_4_synergy_matrix"], path, roster, registry)
    return entries


def admit_gods(
    entries: object, roster: frozenset[str], registry: dict[str, str]
) -> tuple[list[dict], dict[str, DeityData], dict[str, GodWhisperProfile], ConditionSpec]:
    from condition_catalog import iron_resolve_spec
    from creation_deities import parse_deities
    from god_whisper_data import parse_profiles

    gods = parse_gods(entries, roster, registry)
    try:
        return gods, parse_deities(gods), parse_profiles(gods), iron_resolve_spec(gods)
    except KeyError as error:
        raise ValueError(f"missing required gods projection field {error}") from error
    except StopIteration as error:
        raise ValueError("missing Kaelen in the gods catalog") from error


def install_gods(entries: object, roster: frozenset[str], registry: dict[str, str]) -> None:
    from condition_catalog import CONDITION_CATALOG
    from creation_deities import DEITIES
    from god_whisper_data import GOD_WHISPER_PROFILES

    gods, deities, profiles, iron_resolve = admit_gods(entries, roster, registry)
    DEITIES.clear()
    DEITIES.update(deities)
    GOD_WHISPER_PROFILES.clear()
    GOD_WHISPER_PROFILES.update(profiles)
    CONDITION_CATALOG["iron_resolve"] = iron_resolve
    global _gods, _roster, _registry
    _gods, _roster, _registry = gods, roster, registry


async def load_god_catalog() -> None:
    from archetypes import archetype_ids as loaded_roster
    from db import fetch_catalog

    rows = await fetch_catalog("SELECT god_id AS id, data FROM god_agent_state")
    install_gods(list(rows.values()), loaded_roster(), await load_engine_implementations())


def load_gods() -> list[dict]:
    """Return the validated patron rows for this process."""
    if not is_loaded():
        raise RuntimeError("god_agent_state catalog is not loaded")
    return _gods
