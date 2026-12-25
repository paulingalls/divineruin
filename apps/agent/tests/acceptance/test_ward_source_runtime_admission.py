# proof-family: catalog-seeding
"""Agent startup names an archetype's invalid ward in the seeded catalog."""

import logging

import pytest
from acceptance.catalog_row_corruption import corrupt_row

import prompt_world
from archetypes import load_archetypes
from production_preflight import production_preflight


@pytest.mark.parametrize(
    ("field", "value", "diagnostic"),
    [
        ("min_level", 0, "min_level"),
        ("min_level", 21, "min_level"),
        ("min_level", 1.5, "min_level"),
        ("focus", -1, "focus"),
        ("focus", True, "focus"),
        ("stamina", -1, "stamina"),
        ("stamina", True, "stamina"),
        ("natural_terrain_only", "yes", "natural_terrain_only"),
        ("terrain_focus", [], "terrain_focus"),
        ("terrain_focus", {"forest": -1}, "terrain_focus/forest"),
        ("terrain_focus", {"ancient_foerst": 3}, "terrain_focus/ancient_foerst"),
        ("terrain_focus", {"forest": 1.5}, "terrain_focus/forest"),
        ("minimum_level", 8, "minimum_level"),
        ("duration/kind", "unknown", "duration/kind"),
        ("duration", {"kind": "rounds"}, "duration"),
        ("duration/rounds", 1.5, "duration/rounds"),
        ("duration/rounds_remaining", 4, "duration/rounds_remaining"),
        ("duration", {"kind": "real_time", "seconds": 2.5}, "duration/seconds"),
    ],
)
async def test_agent_startup_refuses_corrupt_ward(
    reset_db_pool: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    field: str,
    value: object,
    diagnostic: str,
) -> None:
    monkeypatch.delenv("AGENT_ENV", raising=False)
    row_id = "paladin"
    ward: dict = {"min_level": 10, "focus": 3, "stamina": 3, "duration": {"kind": "rounds", "rounds": 3}}
    parent, _, key = field.rpartition("/")
    if parent:
        ward[parent][key] = value
    else:
        ward[key] = value
    try:
        async with corrupt_row(reset_db_pool, "archetypes", row_id, "/veil_ward", ward):
            with (
                prompt_world.cleared_prompt_world(),
                caplog.at_level(logging.INFO, logger="divineruin.preflight"),
                pytest.raises(SystemExit) as refusal,
            ):
                await production_preflight("agent")
            assert refusal.value.code == 1
            assert f"Content preflight failed: archetypes.json: {row_id}: /veil_ward/{diagnostic}:" in caplog.text
            assert "preflight complete" not in caplog.text
    finally:
        await load_archetypes()
