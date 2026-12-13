"""Fail on missing authored inputs rather than skipping a moved or deleted catalog."""

import json

import pytest
from pack_files import pack_file

from veil_ward import VEIL_ANCHORS, WardDurationKind

# Certifies the two authored ward-anchor recipes and their described effects.
pytestmark = pytest.mark.pack_acceptance

CONTENT_DIR = pack_file("")


def _load_content(filename: str) -> list[dict]:
    """Load a content JSON file strictly — fail loud (not skip) if it's missing or moved."""
    return json.loads((CONTENT_DIR / filename).read_text())


def _find_by_id(entities: list[dict], entity_id: str, source: str) -> dict:
    """Return the entity with the given id, or fail loud naming where we looked."""
    for entity in entities:
        if entity.get("id") == entity_id:
            return entity
    raise AssertionError(f"'{entity_id}' not found in {source}")


def test_veil_ward_anchor_small_recipe_outputs_self_and_is_tool():
    anchor_recipe = _find_by_id(_load_content("recipes.json"), "veil_ward_anchor_small", "recipes.json")
    assert anchor_recipe["output_item"] == "veil_ward_anchor_small", (
        f"Recipe 'veil_ward_anchor_small' outputs '{anchor_recipe['output_item']}' instead of 'veil_ward_anchor_small'"
    )

    anchor_item = _find_by_id(_load_content("items.json"), "veil_ward_anchor_small", "items.json")
    assert anchor_item["type"] == "tool", (
        f"Item 'veil_ward_anchor_small' has type '{anchor_item['type']}' instead of 'tool'"
    )


def test_veil_ward_anchor_large_recipe_outputs_self():
    anchor_recipe = _find_by_id(_load_content("recipes.json"), "veil_ward_anchor_large", "recipes.json")
    assert anchor_recipe["output_item"] == "veil_ward_anchor_large", (
        f"Recipe 'veil_ward_anchor_large' outputs '{anchor_recipe['output_item']}' instead of 'veil_ward_anchor_large'"
    )

    anchor_item = _find_by_id(_load_content("items.json"), "veil_ward_anchor_large", "items.json")
    assert anchor_item["type"] == "tool", (
        f"Item 'veil_ward_anchor_large' has type '{anchor_item['type']}' instead of 'tool'"
    )


def test_veil_anchors_table_matches_the_item_prose():
    """Duration and consumption exist only in item effect prose; VEIL_ANCHORS translates that contract."""
    items = _load_content("items.json")

    small_item = _find_by_id(items, "veil_ward_anchor_small", "items.json")
    small_text = " ".join(e.get("description", "") for e in small_item.get("effects", []))
    small = VEIL_ANCHORS["veil_ward_anchor_small"]
    assert small.duration.kind == WardDurationKind.REAL_TIME
    assert small.duration.seconds is not None  # guaranteed by WardDuration.__post_init__
    assert f"{small.duration.seconds // 3600} hour" in small_text
    assert small.consumed is True and "consumed on use" in small_text.lower()
    assert small.dismissible is True

    large_item = _find_by_id(items, "veil_ward_anchor_large", "items.json")
    large_text = " ".join(e.get("description", "") for e in large_item.get("effects", []))
    large = VEIL_ANCHORS["veil_ward_anchor_large"]
    assert large.duration.kind == WardDurationKind.PERMANENT
    assert "permanent" in large_text.lower()
    assert large.consumed is False and "not consumed" in large_text.lower()
    assert large.dismissible is False
