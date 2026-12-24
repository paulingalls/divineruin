"""Author recognizable changes on the fixture pack for rollback acceptance."""

from pathlib import Path

from acceptance.content_plan_state import read_catalog, write_catalog
from acceptance.release_snapshot_fixtures import replace_row
from pack_files import edit_plain_words

QUAY = "fixture_quay"
ANNEX = "rollback_annex"
STORE = "fixture_exchange"
DRAUGHT = "rollback_draught"
BEACON = "rollback_beacon"
LAMPS = "fixture_lamp_rounds"
ROUND = "rollback_extra_round"


def catalog_row(content: Path, catalog: str, identity: str) -> dict:
    return next(row for row in read_catalog(content, catalog) if row["id"] == identity)


def append_row(content: Path, catalog: str, row: dict) -> None:
    write_catalog(content, catalog, [*read_catalog(content, catalog), row])


def add_place(content: Path, *, connected: bool) -> None:
    quay = catalog_row(content, "locations", QUAY)
    annex = {
        **quay,
        "id": ANNEX,
        "name": "Bell Annex",
        "map_position": {**quay["map_position"], "x": 91, "label": "Bell Annex"},
        "exits": {"quay": {"destination": QUAY}} if connected else {},
    }
    append_row(content, "locations", annex)
    edit_plain_words(content, "annex")
    if connected:
        replace_row(content, "locations", QUAY, exits={**quay["exits"], "annex": {"destination": ANNEX}})


def short_lamps(content: Path) -> dict:
    quest = catalog_row(content, "quests", LAMPS)
    stages = quest["stages"][:2]
    hints = {stage["id"]: quest["global_hints"][stage["id"]] for stage in stages}
    return replace_row(content, "quests", LAMPS, stages=stages, global_hints=hints)


def add_round(content: Path, quest: dict) -> None:
    first, last = quest["stages"]
    extra = {**first, "id": ROUND, "objective": "Trim the spare wick."}
    reward = {"item_id": "rope_hemp", "quantity": 2}
    last = {**last, "on_complete": {**last["on_complete"], "rewards": [reward]}}
    replace_row(
        content,
        "quests",
        LAMPS,
        stages=[first, extra, last],
        global_hints={**quest["global_hints"], ROUND: quest["global_hints"][first["id"]]},
    )


def author_rollback_world(content: Path, lamps: dict) -> None:
    add_place(content, connected=False)
    add_round(content, lamps)
    potion = catalog_row(content, "items", "healing_potion")
    append_row(content, "items", {**potion, "id": DRAUGHT, "name": "Bell Draught"})
    rope = catalog_row(content, "items", "rope_hemp")
    append_row(content, "items", {**rope, "id": "rollback_token", "name": "Beacon Rope"})
    pool = catalog_row(content, "inventory_pools", "fixture_exchange_stock")
    replace_row(content, "inventory_pools", pool["id"], tier_1_items=[*pool["tier_1_items"], DRAUGHT])
    voice = next(row for row in read_catalog(content, "voice_registry") if row["character_id"] == "FIXTURE_GUIDE")
    append_row(
        content,
        "voice_registry",
        {**voice, "character_id": "ROLLBACK_KEEPER", "voice_id": "ROLLBACK_KEEPER", "inworld_voice": "Bianca"},
    )
    guide = catalog_row(content, "npcs", "fixture_guide")
    giver = {
        **guide,
        "id": "rollback_keeper",
        "name": "Annex Keeper",
        "effect_shorthand": "rollback_keeper",
        "voice_id": "ROLLBACK_KEEPER",
        "knowledge": {
            **guide["knowledge"],
            "quest_triggered": {"quest": BEACON, "stage": 0, "reveals": "The bell is ready."},
        },
    }
    append_row(content, "npcs", giver)
    edit_plain_words(content, "keeper")
    replace_row(content, "npcs", "fixture_guide", knowledge={**guide["knowledge"], "free": ["Listen for B."]})
    replace_row(content, "items", "spear_common", name="Spear of B")
    quest = catalog_row(content, "quests", "fixture_beacon_watch")
    first, last = quest["stages"]
    last["on_complete"]["rewards"] = [{"item_id": "rollback_token", "quantity": 1}]
    append_row(content, "quests", {**quest, "id": BEACON, "giver": giver["id"]})
    replace_row(
        content,
        "quests",
        quest["id"],
        stages=[{**first, "objective": "Report to B."}, catalog_row(content, "quests", quest["id"])["stages"][1]],
    )
