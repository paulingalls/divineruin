"""Validate Hearthfire's saved zones without loading gameplay dependencies."""

from ability_combat_registry import CombatAbility, CombatAbilityRuntime
from ability_registry import AbilityRegistration
from combat_spatial import mapping, number, point

GIFT = "aelora_hearthfire"


def _id(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _positive_integer(value: object) -> bool:
    return type(value) is int and value > 0


def _validate(record: dict, combat: dict) -> None:
    zones = record.get("zones")
    if not isinstance(zones, list) or not zones:
        raise ValueError("zones must be a nonempty list")
    players = {actor["id"] for actor in combat["participants"] if actor["type"] == "player"}
    departed = set(combat.get("departed_player_ids", []))
    for zone in zones:
        if not isinstance(zone, dict):
            raise ValueError("zone must be an object")
        point(zone.get("center"))
        if number(zone.get("radius_ft"), "radius_ft") <= 0:
            raise ValueError("radius_ft must be positive")
        if not _positive_integer(zone.get("rounds_remaining")):
            raise ValueError("rounds_remaining must be a positive integer")
        admitted = zone.get("admitted_ids")
        if not isinstance(admitted, list) or not all(map(_id, admitted)):
            raise ValueError("admitted_ids must be a list of nonblank IDs")
        failed = mapping(zone.get("failed_rounds"), "failed_rounds")
        if not all(map(_positive_integer, failed.values())):
            raise ValueError("failed_rounds must contain positive integer rounds")
        source = zone.get("source_id")
        if not _id(source):
            raise ValueError("source_id must be a nonblank ID")
        if source in departed:
            if type(zone.get("source_save_dc")) is not int:
                raise ValueError(f"departed source {source!r} requires an integer source_save_dc")
        elif source not in players:
            raise ValueError(f"unknown player source {source!r}")


def _runtime() -> CombatAbilityRuntime:
    import aelora_hearthfire

    return aelora_hearthfire


def register() -> AbilityRegistration:
    return AbilityRegistration(
        key=GIFT,
        combat=CombatAbility(validate=_validate, runtime=_runtime),
        legacy_combat_keys=dict.fromkeys(
            ("hearthfire_zones", "hearthfire_heals", "hearthfire_move", "hearthfire_entries"), "101"
        ),
    )
