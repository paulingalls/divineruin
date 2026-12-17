"""Validated, process-cached patron content shared by agent consumers."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, cast

from world_schema import ContentSchemaError, check_vocabulary_keys, validate_world_row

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
    validate_world_row("engine_implementations", "engine_implementations.json", "engine_implementations", value)
    return cast(dict[str, str], value)


async def load_engine_implementations() -> dict[str, str]:
    from db import fetch_catalog
    from production_preflight import PreflightError

    try:
        rows = await fetch_catalog("SELECT id, data FROM engine_implementations")
        return parse_engine_implementations(rows["engine_implementations"])
    except ContentSchemaError:
        raise
    except Exception as exc:
        raise PreflightError("Content preflight failed: engine_implementations") from exc


def _fail(path: str, reason: str) -> None:
    raise ValueError(f"{path}: {reason}")


def _engine_resolution(fields: dict, path: str, registry: dict[str, str]) -> None:
    if (
        fields["status"] == "active"
        and fields.get("resolution") == "engine"
        and fields.get("implementation_id") not in registry
    ):
        _fail(f"{path}.implementation_id", "active engine effect requires a registered implementation")


def parse_gods(
    entries: object, roster: frozenset[str], registry: dict[str, str], *, row_ids: list[str] | None = None
) -> list[dict]:
    if not isinstance(entries, list) or not entries:
        raise ValueError("gods: expected nonempty array")
    patrons: set[str] = set()
    ability_ids: set[str] = set()
    for index, row in enumerate(entries):
        authored_id = row.get("god_id") if isinstance(row, dict) else None
        identity = row_ids[index] if row_ids is not None else str(authored_id or f"<row {index}>")
        validate_world_row("gods", "gods.json", identity, row)
        patron = row["god_id"]
        if patron != identity:
            raise ContentSchemaError(f"gods.json: {identity}: /god_id: does not match the catalog key")
        if patron in patrons:
            _fail(f"{patron}.god_id", "duplicate patron")
        patrons.add(patron)
        _engine_resolution(row["layer_1_gift"], f"{patron}.layer_1_gift", registry)
        for tier, fields in row["layer_3_tier_abilities"].items():
            ability_path = f"{patron}.layer_3_tier_abilities.{tier}"
            ability_id = fields["id"]
            if not re.fullmatch(re.escape(patron) + r"_[a-z0-9]+(?:_[a-z0-9]+)*", ability_id):
                _fail(f"{ability_path}.id", "expected patron-prefixed snake_case")
            if ability_id in ability_ids:
                _fail(f"{ability_path}.id", "duplicate ability id")
            ability_ids.add(ability_id)
            _engine_resolution(fields, ability_path, registry)
        path = f"{patron}.layer_4_synergy_matrix"
        matrix = row["layer_4_synergy_matrix"]
        if matrix.keys() != roster:
            _fail(
                path,
                "expected exact archetype roster; missing="
                + str(sorted(roster - matrix.keys()))
                + "; unknown="
                + str(sorted(matrix.keys() - roster)),
            )
        for archetype, entry in matrix.items():
            for i, clause in enumerate(entry["clauses"]):
                _engine_resolution(clause, f"{path}.{archetype}.clauses[{i}]", registry)
    return entries


def admit_gods(
    entries: object, roster: frozenset[str], registry: dict[str, str], *, row_ids: list[str] | None = None
) -> tuple[list[dict], dict[str, DeityData], dict[str, GodWhisperProfile], ConditionSpec]:
    from condition_catalog import CONDITION_CATALOG, iron_resolve_spec
    from creation_deities import parse_deities
    from god_whisper_data import parse_profiles

    gods = parse_gods(entries, roster, registry, row_ids=row_ids)
    try:
        iron_resolve = iron_resolve_spec(gods)
    except StopIteration as error:
        raise ValueError("missing Kaelen in the gods catalog") from error
    check_vocabulary_keys("condition_name", set(CONDITION_CATALOG) | {"iron_resolve"})
    return gods, parse_deities(gods), parse_profiles(gods), iron_resolve


def install_gods(
    entries: object, roster: frozenset[str], registry: dict[str, str], *, row_ids: list[str] | None = None
) -> None:
    from condition_catalog import CONDITION_CATALOG
    from creation_deities import DEITIES
    from god_whisper_data import GOD_WHISPER_PROFILES

    gods, deities, profiles, iron_resolve = admit_gods(entries, roster, registry, row_ids=row_ids)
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
    install_gods(list(rows.values()), loaded_roster(), await load_engine_implementations(), row_ids=list(rows))


def load_gods() -> list[dict]:
    """Return the validated patron rows for this process."""
    if not is_loaded():
        raise RuntimeError("god_agent_state catalog is not loaded")
    return _gods
