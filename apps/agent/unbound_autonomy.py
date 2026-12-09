"""Authored autonomy awards and high-water tiers for the Unbound."""

from dataclasses import dataclass
from typing import cast

from favor_rules import apply_favor_delta
from patron_favor import tier_index
from world_schema import validate_world_row

_unbound: tuple[dict[str, int], tuple[str, ...]] | None = None


CATALOG_TABLE = "unbound"


def parse_unbound(data: object) -> tuple[dict[str, int], tuple[str, ...]]:
    validate_world_row("unbound", "unbound.json", "unbound", data)
    row = cast(dict, data)
    return {action["action"]: int(action["amount"]) for action in row["autonomy_actions"]}, tuple(row["tiers"])


def is_loaded() -> bool:
    return _unbound is not None


def install_unbound(data: object) -> None:
    global _unbound
    _unbound = parse_unbound(data)


async def load_unbound_catalog() -> None:
    from db import fetch_catalog

    install_unbound((await fetch_catalog("SELECT id, data FROM unbound"))["unbound"])


def load_unbound() -> tuple[dict[str, int], tuple[str, ...]]:
    if _unbound is None:
        raise RuntimeError("unbound catalog is not loaded")
    return _unbound


@dataclass(frozen=True)
class AutonomyGrant:
    previous_level: int
    new_level: int
    previous_tier: str
    new_tier: str
    reached_tier: str | None


SAVES = ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma")


def read_autonomy(stored: dict | None) -> dict:
    tiers = load_unbound()[1]
    state = {"level": 0, "max": 100, "tier": tiers[0]} if stored is None else dict(stored)
    level, maximum = state["level"], state.get("max", 100)
    if type(level) is not int or type(maximum) is not int:
        raise ValueError("unbound_autonomy: level and max must be integers")
    apply_favor_delta(level, maximum, 0)
    if state["tier"] not in tiers:
        raise ValueError(f"unbound_autonomy.tier: unknown tier {state['tier']!r}")
    if "save_proficiency" in state and state["save_proficiency"] not in SAVES:
        raise ValueError("unbound_autonomy.save_proficiency: unknown save")
    return dict(state, max=maximum)


def judge_autonomy(deeds: dict, stored: dict | None) -> tuple[dict, AutonomyGrant] | None:
    actions, tiers = load_unbound()
    amount = sum(amount for kind, amount in actions.items() if deeds.get(kind) == "pending")
    state = read_autonomy(stored)
    level, maximum, previous_tier = state["level"], state.get("max", 100), state["tier"]
    new_level = apply_favor_delta(level, maximum, amount)
    if not amount:
        return None
    previous_index = tiers.index(previous_tier)
    new_index = max(previous_index, tier_index(new_level, maximum))
    new_tier = tiers[new_index]
    return (
        dict(state, level=new_level, max=maximum, tier=new_tier),
        AutonomyGrant(level, new_level, previous_tier, new_tier, new_tier if new_index > previous_index else None),
    )
