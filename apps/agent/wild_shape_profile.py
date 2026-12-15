"""Authored Wild Shape profile shared by the agent and seed script."""

from collections.abc import Mapping, Sequence
from typing import TypedDict

from catalog_parse import parse_int

PRIMAL_SPELL = "primal_wild_shape"


class FormOption(TypedDict):
    creature_id: str
    min_level: int


class WildShapeProfile(TypedDict):
    stamina_cost: int
    forms: list[FormOption]


def positive_int(value: object, ctx: str) -> int:
    result = parse_int(value, ctx)
    if result < 1:
        raise ValueError(f"{ctx} must be positive")
    return result


def wild_shape_profile(spell_id: str, raw: dict | None) -> WildShapeProfile | None:
    if raw is None:
        return None
    forms: list[FormOption] = [
        {"creature_id": form["creature_id"], "min_level": int(form["min_level"])} for form in raw["forms"]
    ]
    if len({form["creature_id"] for form in forms}) != len(forms):
        raise ValueError(f"spell {spell_id!r} wild_shape has a repeated creature id")
    return {"stamina_cost": int(raw["stamina_cost"]), "forms": forms}


def validate_form_catalog(spell_id: str, profile: WildShapeProfile, creatures: Sequence[Mapping]) -> None:
    beast_ids = {row["id"] for row in creatures if row["category"] == "beast"}
    for form in profile["forms"]:
        if form["creature_id"] not in beast_ids:
            raise ValueError(
                f"spell {spell_id!r} wild_shape creature {form['creature_id']!r} must name a catalog beast"
            )
