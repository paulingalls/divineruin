"""Check seeded agent catalogs against the runtime parser contracts."""

from collections.abc import Callable
from pathlib import Path

from _gods_content import admit_gods, parse_engine_implementations
from action_sound_content import parse_action_sounds
from combat_sound_content import bundled_sound_assets, parse_combat_sounds
from unbound_autonomy import parse_unbound


def check_catalog_parsers(rows: dict, root: Path, report: Callable[[str, str, str, str], None]) -> None:
    base, assets = bundled_sound_assets(root)
    combat_ids: set[str] = set()
    try:
        combat_ids = set(parse_combat_sounds(rows.get("combat_sounds.json"), assets).values())
    except ValueError as error:
        report("combat_sounds", "<file>", "data", str(error))
    for catalog, parse in (
        (
            "action_sounds",
            lambda data: parse_action_sounds(data, combat_ids, base, assets),
        ),
        ("unbound", parse_unbound),
    ):
        try:
            parse(rows.get(f"{catalog}.json"))
        except ValueError as error:
            report(catalog, "<file>", "data", str(error))

    try:
        registry = parse_engine_implementations(rows.get("engine_implementations.json"))
    except ValueError as error:
        report("engine_implementations", "<file>", "data", str(error))
        return
    try:
        archetypes = rows.get("archetypes.json")
        if not isinstance(archetypes, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("id"), str) for row in archetypes
        ):
            raise ValueError("archetypes.json: expected archetype rows with string IDs")
        admit_gods(rows.get("gods.json"), frozenset(row["id"] for row in archetypes), registry)
    except ValueError as error:
        report("gods", "<file>", "data", str(error))
