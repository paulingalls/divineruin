"""Read the authored overlay and compare it with the operator's releases."""

import base64
import json
from pathlib import Path

import asyncpg
from acceptance.release_pickup_operator import Operator
from content_release import digest  # type: ignore[import-not-found]
from media_rows import asset_path, byte_facts, object_key  # type: ignore[import-not-found]

EDITION = Path(__file__).with_name("fixtures") / "region_edition"
ROOT = Path(__file__).resolve().parents[4]
QUAY = "fixture_quay"
ROWS = {
    "regions.json": "region_edition_regions.json",
    "locations.json": "region_edition_locations.json",
    "npcs.json": "region_edition_npcs.json",
    "npc_state.json": "region_edition_npc_state.json",
    "voice_registry.json": "region_edition_voice_registry.json",
    "quests.json": "region_edition_quests.json",
    "encounter_templates.json": "region_edition_encounter_templates.json",
    "gathering_nodes.json": "region_edition_gathering_nodes.json",
    "scenes.json": "region_edition_scenes.json",
    "events.json": "region_edition_events.json",
    "audio_manifest.json": "region_edition_audio_manifest.json",
}
CLIPS = {
    "region_edition_lantern_day.mp3",
    "region_edition_lantern_night.mp3",
    "region_edition_tide_day.mp3",
    "region_edition_tide_night.mp3",
    "region_edition_brass_day.mp3",
    "region_edition_brass_night.mp3",
    "region_edition_watch_day.mp3",
    "region_edition_watch_night.mp3",
    "region_edition_breakwater_day.mp3",
    "region_edition_breakwater_night.mp3",
}


def read_rows() -> dict[str, list[dict]]:
    rows = {catalog: json.loads((EDITION / filename).read_text()) for catalog, filename in ROWS.items()}
    assert len(rows["npcs.json"]) == len(rows["voice_registry.json"]) == 6
    assets = {row["asset"] for row in rows["audio_manifest.json"]}
    assert {Path(asset).name for asset in assets} == CLIPS
    assert {str(path.relative_to(EDITION)) for path in EDITION.rglob("*") if path.is_file()} == assets | set(
        ROWS.values()
    )
    return rows


def apply_overlay(content: Path, rows: dict[str, list[dict]]) -> None:
    for catalog, additions in rows.items():
        path = content / catalog
        original = json.loads(path.read_text())
        if catalog == "locations.json":
            merged = [additions[0] if row["id"] == QUAY else row for row in original] + additions[1:]
        else:
            merged = original + additions
        path.write_text(json.dumps(merged))
    for row in rows["audio_manifest.json"]:
        target = content.parent / row["asset"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((EDITION / row["asset"]).read_bytes())


async def assert_release_delta(operator: Operator, base_id: int, edition_id: int, rows: dict[str, list[dict]]) -> None:
    conn = await asyncpg.connect(operator.dsn)
    try:
        before, after = artifacts = [
            json.loads((operator.tmp / f"{label}.json").read_text()) for label in ("region-base", "region-edition")
        ]
        for release_id, artifact in zip((base_id, edition_id), artifacts, strict=True):
            stored = await conn.fetchrow(
                "SELECT version, hash, catalogs FROM public.content_releases WHERE id=$1", release_id
            )
            assert stored is not None
            assert stored["version"] == artifact["version"]
            assert stored["hash"] == artifact["hash"] == digest(artifact["catalogs"])
            assert json.loads(stored["catalogs"]) == artifact["catalogs"]
    finally:
        await conn.close()

    assert before["catalogs"].keys() == after["catalogs"].keys()
    for catalog, original in before["catalogs"].items():
        actual = after["catalogs"][catalog]
        if catalog not in rows:
            assert actual == original, catalog
            continue
        additions = rows[catalog]
        if catalog == "locations.json":
            replacement, *additions = additions
            original_quay = next(row for row in original if row["id"] == QUAY)
            way = replacement["exits"].keys() - original_quay["exits"].keys()
            assert len(way) == 1
            assert {
                **replacement,
                "exits": {key: value for key, value in replacement["exits"].items() if key not in way},
            } == original_quay
            assert [row for row in actual[: len(original)] if row["id"] != QUAY] == [
                row for row in original if row["id"] != QUAY
            ]
            assert actual[original.index(original_quay)] == replacement
        else:
            assert actual[: len(original)] == original, catalog
        assert actual[len(original) :] == additions, catalog

    media = {}
    for row in rows["audio_manifest.json"]:
        data = asset_path(ROOT, EDITION, "audio_manifest", row).read_bytes()
        assert byte_facts(data) == {field: row[field] for field in ("size_bytes", "sha256")}
        media[object_key("audio_manifest", row)] = data
    old_media = {key: base64.b64decode(value) for key, value in before["media"].items()}
    assert media.keys().isdisjoint(old_media)
    assert {key: base64.b64decode(value) for key, value in after["media"].items()} == old_media | media
