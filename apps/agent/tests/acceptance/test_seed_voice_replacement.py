"""Reseeding replaces retired voices before admitting the persisted roster."""

import json
from pathlib import Path

import asyncpg
import pytest
from acceptance.test_creature_catalog import seed_content
from pack_files import scratch_pack


async def test_reseed_retires_old_voice_before_reusing_provider(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    path = pack / "voice_registry.json"
    authored = json.loads(path.read_text())
    narrator = next(row for row in authored if row["character_id"] == "DM_NARRATOR")
    herald = {
        **narrator,
        "character_id": "RETIRING_HERALD",
        "voice_id": "RETIRING_HERALD",
        "inworld_voice": "HeraldProbe",
    }
    authored.append(herald)
    path.write_text(json.dumps(authored))
    await seed_content.main()

    herald.update(character_id="NEW_HERALD", voice_id="NEW_HERALD")
    path.write_text(json.dumps(authored))
    await seed_content.main()

    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        assert await conn.fetchval("SELECT data FROM voice_registry WHERE character_id = 'RETIRING_HERALD'") is None
        saved = await conn.fetchval("SELECT data FROM voice_registry WHERE character_id = 'NEW_HERALD'")
        assert json.loads(saved) == herald
    finally:
        await conn.close()
