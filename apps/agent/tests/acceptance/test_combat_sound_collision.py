# proof-family: catalog-seeding
import json

import asyncpg
import pytest

from action_sound_content import load_sound_catalogs
from production_preflight import PreflightError


@pytest.mark.asyncio
async def test_loading_combat_sounds_refuses_to_replace_a_bundled_cue(reset_db_pool: str) -> None:
    row = {"id": "success_sting", "export": "COMBAT_COLLISION", "asset": "fail_sting"}
    connection = await asyncpg.connect(reset_db_pool)
    try:
        await connection.execute(
            "INSERT INTO combat_sounds (id, data) VALUES ($1, $2::jsonb)", row["id"], json.dumps(row)
        )
        with pytest.raises(PreflightError, match="combat_sounds") as refusal:
            await load_sound_catalogs()
        assert str(refusal.value.__cause__) == "duplicate combat sound row: COMBAT_COLLISION/success_sting"
    finally:
        await connection.execute("DELETE FROM combat_sounds WHERE id = $1", row["id"])
        await connection.close()
