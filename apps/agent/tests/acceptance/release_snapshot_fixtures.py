"""Apply checked scratch releases for snapshot acceptance."""

import asyncio
import base64
import hashlib
import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
from acceptance._seed_snapshot import production_mode, release_history, seed_content
from acceptance._server import mint_server_jwt
from pack_files import scratch_pack

import db

ROOT = Path(__file__).resolve().parents[4]


@pytest.fixture
async def authored_release(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Path]:
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    # Independent databases allocate the same release ids but share the test Valkey.
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"release-test-{uuid4().hex}:")
    production_mode(monkeypatch)
    try:
        yield pack
    finally:
        await db.close_all()


async def apply(dsn: str) -> int:
    await seed_content.main()
    return (await release_history(dsn))[-1]["id"]


def replace_row(content: Path, catalog: str, row_id: str, **fields: object) -> dict:
    path = content / f"{catalog}.json"
    rows = json.loads(path.read_text())
    row = next(row for row in rows if row["id"] == row_id)
    row.update(fields)
    path.write_text(json.dumps(rows))
    return row


def replace_fixture_loop(content: Path) -> tuple[bytes, bytes]:
    rows = json.loads((content / "audio_manifest.json").read_text())
    row = next(row for row in rows if row["id"] == "dungeon_ancient_hum")
    alternate = next(row for row in rows if row["id"] == "harbor_quiet")
    target = content.parent / row["asset"]
    original = target.read_bytes()
    changed = (content.parent / alternate["asset"]).read_bytes()
    assert original != changed
    target.write_bytes(changed)
    replace_row(
        content,
        "audio_manifest",
        row["id"],
        sha256=hashlib.sha256(changed).hexdigest(),
        size_bytes=len(changed),
        duration_ms=alternate["duration_ms"],
    )
    return original, changed


async def playback_bytes(server: dict[str, str], packet: dict) -> bytes | None:
    player = packet["character"]["player_id"]
    child = await asyncio.create_subprocess_exec(
        "bun",
        "--no-env-file",
        "--preload",
        "./test-preload.ts",
        "src/__tests__/replay-release-media.ts",
        cwd=ROOT / "apps/mobile",
        env={
            **os.environ,
            "EXPO_PUBLIC_API_URL": server["base_url"],
            "RELEASE_REPLAY_PLAYER": player,
            "RELEASE_REPLAY_TOKEN": mint_server_jwt(player),
        },
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(child.communicate(json.dumps(packet).encode()), 15)
    assert child.returncode == 0, stderr.decode()
    for line in stdout.splitlines():
        if line.startswith(b"media-bytes:"):
            return base64.b64decode(line.removeprefix(b"media-bytes:"))
    diagnostic = f"Release {packet['release_id']} lookup refused (HTTP 404)"
    if diagnostic.encode() in stderr:
        return None
    raise AssertionError(f"Mobile replay produced no remote source: {stdout.decode()}\n{stderr.decode()}")


async def assert_live_opening_refusal(dsn, content, server, tmp_path, capsys, change):
    from acceptance._seed_snapshot import release_history
    from acceptance.first_episode_harness import episode

    first = await apply(dsn)
    async with episode(server, tmp_path) as run:
        pool = await db.get_pool()
        assert not await pool.fetchval(
            "SELECT EXISTS (SELECT FROM public.scene_state WHERE player_id=$1)", run.player_id
        )
        path = content / "scenes.json"
        rows = json.loads(path.read_text())
        beats = next(row["guided"]["beats"] for row in rows if row["id"] == "fixture_opening")
        if change == "removed":
            beats.pop()
            reason = "held beat removed"
        else:
            beats.reverse()
            reason = "companion meeting changed relative to held beat"
        path.write_text(json.dumps(rows))
        before = await release_history(dsn)
        capsys.readouterr()
        with pytest.raises(SystemExit) as refusal:
            await seed_content.main()
        assert refusal.value.code == 1
        diagnostic = f"guided scene fixture_opening/listen (live release {first}): {reason}"
        assert diagnostic in capsys.readouterr().out
        assert await release_history(dsn) == before
