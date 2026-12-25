# proof-family: catalog-seeding
import asyncio
import copy
import json

import asyncpg
import pytest
from acceptance.test_creature_catalog import seed_content

# isort: split
import seed_policy  # type: ignore[import-not-found]
from pack_files import pack_file, scratch_pack


def test_seed_rejects_invalid_creature_terrains(fresh_migrated_db, tmp_path, monkeypatch):
    pack = scratch_pack(tmp_path, monkeypatch)
    authored = json.loads((pack_file("creatures.json")).read_text())
    cases = [
        (None, "/terrains: required property is missing"),
        ("forest", "/terrains: 'forest' is not of type 'array'"),
        ([], "/terrains: [] should be non-empty"),
        (["forest", "atlantis"], "terrains[1]: unknown terrain"),
        ([{}], "/terrains/0: {} is not of type 'string'"),
    ]

    async def check():
        conn = await asyncpg.connect(fresh_migrated_db)
        try:
            for value, diagnostic in cases:
                rows = copy.deepcopy(authored)
                if value is None:
                    rows[0].pop("terrains", None)
                else:
                    rows[0]["terrains"] = value
                (pack / "creatures.json").write_text(json.dumps(rows))
                with pytest.raises(seed_policy.InvalidContent) as error:
                    async with conn.transaction():
                        await seed_content.seed(conn)
                assert f"creatures.json: {rows[0]['id']}: {diagnostic}" in str(error.value).splitlines()
        finally:
            await conn.close()

    asyncio.run(check())
