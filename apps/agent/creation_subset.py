"""The first-share roster and the choices needed to enter play."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from world_schema import ContentSchemaError, validate_world_row

if TYPE_CHECKING:
    from session_data import CreationState


def remaining_choices(state: CreationState) -> list[str]:
    return [name for name, value in (("class", state.class_choice), ("name", state.name)) if not value]


CATALOG_TABLE = "creation_offer"
_creation_offer: CreationOffer | None = None


@dataclass(frozen=True)
class CreationOffer:
    offers: Mapping[str, tuple[str, ...]]
    default_race: str
    default_patrons: Mapping[str, str]


def admit_creation_offer(
    row: object, race_ids: Collection[str], class_ids: Collection[str], god_ids: Collection[str]
) -> CreationOffer:
    validate_world_row("creation_offer", "creation_offer.json", "creation_offer", row)
    data = cast(dict[str, Any], row)
    offers = {category: tuple(ids) for category, ids in data["offers"].items()}
    default_race = data["default_race"]
    default_patrons = data["default_patrons"]

    def refuse(pointer: str, message: str) -> ContentSchemaError:
        return ContentSchemaError(f"creation_offer.json: creation_offer: {pointer}: {message}")

    for category, known_ids in (("race", race_ids), ("class", class_ids), ("deity", god_ids)):
        for index, identity in enumerate(offers[category]):
            if identity not in known_ids:
                raise refuse(f"/offers/{category}/{index}", f"unknown {category} {identity!r}")
    if default_race not in offers["race"]:
        raise refuse("/default_race", f"race {default_race!r} is not offered")
    for class_id in offers["class"]:
        if class_id not in default_patrons:
            raise refuse(f"/default_patrons/{class_id}", "offered class has no default patron")
    for class_id, patron in default_patrons.items():
        if patron not in offers["deity"]:
            pointer = class_id.replace("~", "~0").replace("/", "~1")
            raise refuse(f"/default_patrons/{pointer}", f"patron {patron!r} is not offered")

    return CreationOffer(MappingProxyType(offers), default_race, MappingProxyType(dict(default_patrons)))


def install_creation_offer(offer: CreationOffer) -> None:
    global _creation_offer
    _creation_offer = offer


def is_loaded() -> bool:
    return _creation_offer is not None


def creation_offer() -> CreationOffer:
    if _creation_offer is None:
        raise RuntimeError("creation_offer catalog is not loaded")
    return _creation_offer


async def load_creation_offer() -> None:
    from db import fetch_catalog

    global _creation_offer
    _creation_offer = None
    rows = await fetch_catalog("SELECT id, data FROM creation_offer")
    if "creation_offer" not in rows:
        raise ContentSchemaError("creation_offer.json: creation_offer: /: required row is missing")
    races = await fetch_catalog("SELECT id, data FROM racial_resonance_bonuses")
    classes = await fetch_catalog("SELECT id, data FROM archetypes")
    gods = await fetch_catalog("SELECT god_id AS id, data FROM god_agent_state")
    install_creation_offer(admit_creation_offer(rows["creation_offer"], races, classes, gods))
