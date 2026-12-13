import json
from pathlib import Path
from uuid import uuid4

import pytest
from pack_files import pack_file

import db
from archetypes import parse_archetype_row
from db_content_queries import get_item
from weapon_proficiency import has_weapon_proficiency

pytestmark = pytest.mark.shipped_pack_pending

ROOT = Path(__file__).resolve().parents[3]

FIXTURE = json.loads((ROOT / "packages/shared/fixtures/weapon_proficiency.json").read_text())

WEAPONS = [row for row in json.loads((pack_file("items.json")).read_text()) if row["type"] == "weapon"]

ARCHETYPES = json.loads((pack_file("archetypes.json")).read_text())


def mutate(row: dict, mutation: dict) -> dict:
    return {key: value for key, value in (row | mutation["set"]).items() if key not in mutation["delete"]}


@pytest.mark.parametrize("case", [case for case in FIXTURE["malformed_weapons"] if case.endswith("_unknown")])
async def test_invalid_weapon_read(dev_db_pool, monkeypatch, case: str) -> None:
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", "")
    item_id = f"invalid_weapon_{uuid4().hex}"
    key = f"item:{item_id}"
    mutation = FIXTURE["malformed_weapons"][case]
    valid = {**WEAPONS[0], "id": item_id}
    data = json.dumps(mutate(valid, mutation))
    match = rf"{item_id}.*{mutation['field']}"
    redis = await db.get_redis()
    try:
        async with dev_db_pool.acquire() as conn:
            transaction = conn.transaction()
            await transaction.start()
            try:
                await conn.execute("INSERT INTO items (id, data) VALUES ($1, $2::jsonb)", item_id, data)
                with pytest.raises(ValueError, match=match):
                    await get_item(item_id, conn=conn)
                assert await db._cache_get(key) is None
            finally:
                await transaction.rollback()
    finally:
        await redis.delete(key)


@pytest.mark.parametrize("case", FIXTURE["malformed_proficiencies"])
def test_invalid_proficiency_row(case: str) -> None:
    row = mutate(ARCHETYPES[0], FIXTURE["malformed_proficiencies"][case])
    with pytest.raises(ValueError, match=r"bad_archetype.*weapon_proficiencies"):
        parse_archetype_row("bad_archetype", row)


@pytest.mark.parametrize("case", FIXTURE["token_cases"], ids=lambda case: case["token"])
def test_proficiency_tokens(case: dict) -> None:
    chassis = parse_archetype_row("token_case", ARCHETYPES[0] | {"weapon_proficiencies": [case["token"]]})
    assert has_weapon_proficiency(chassis.weapon_proficiencies, case["weapon"]) is case["expected"]
