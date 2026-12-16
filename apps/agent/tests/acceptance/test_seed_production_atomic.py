"""Atomic seed policy for deployment over live player data."""

import asyncio
import json

import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import row_counts, rows
from acceptance.test_creature_catalog import seed_content
from pack_files import scratch_pack


def test_production_reseed_preserves_rows_and_deploys_authored_edits(fresh_migrated_db, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    asyncio.run(seed_content.main())
    assert "production" in capsys.readouterr().out
    initial = asyncio.run(rows(fresh_migrated_db))
    assert initial["creatures"] and initial["locations"] and initial["gathering_nodes"]
    assert initial["players"] == initial["player_map_progress"] == []
    before = asyncio.run(
        rows(
            fresh_migrated_db,
            """
        INSERT INTO players (player_id, data) VALUES ('live_player', '{"name":"Live","level":3}');
        INSERT INTO player_map_progress (player_id, location_id, data)
        VALUES ('live_player', 'fixture_quay', '{"connections":["live"]}');
        UPDATE gathering_nodes SET data = data || '{"quantity":0,"discovered":true}';
    """,
        )
    )
    asyncio.run(seed_content.main())
    assert asyncio.run(rows(fresh_migrated_db)) == before
    location = before["locations"][0]
    node = before["gathering_nodes"][0]
    asyncio.run(
        rows(
            fresh_migrated_db,
            f"""
        UPDATE locations SET data = data || '{{"description":"stale"}}' WHERE id = '{location["id"]}';
        UPDATE gathering_nodes SET data = data || '{{"respawn_days":999}}' WHERE id = '{node["id"]}';
    """,
        )
    )
    asyncio.run(seed_content.main())
    after = asyncio.run(rows(fresh_migrated_db))
    # Authored changes deploy while the node's depleted quantity and discovery survive.
    for actual, original in zip(after["locations"], before["locations"], strict=True):
        if actual["id"] == location["id"]:
            assert actual["data"] == original["data"]
        else:
            assert actual == original
    for table in before.keys() - {"locations", "gathering_nodes"}:
        assert after[table] == before[table]
    for actual, original in zip(after["gathering_nodes"], before["gathering_nodes"], strict=True):
        assert actual["data"] == original["data"]
        if actual["id"] != node["id"]:
            assert actual == original


@pytest.mark.parametrize("contamination", ["players", "progress"])
def test_production_refuses_named_fixtures_atomically(fresh_migrated_db, tmp_path, monkeypatch, capsys, contamination):
    pack = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    fixtures = json.loads((pack / "players.json").read_text())
    fixtures.append(dict(fixtures[0], player_id="second_fixture"))
    (pack / "players.json").write_text(json.dumps(fixtures))
    asyncio.run(seed_content.main())
    if contamination == "progress":
        asyncio.run(
            rows(
                fresh_migrated_db,
                """
            ALTER TABLE player_map_progress DROP CONSTRAINT fk_player_map_progress_player;
            DELETE FROM players;
        """,
            )
        )
    before = asyncio.run(rows(fresh_migrated_db))
    capsys.readouterr()
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code != 0
    output = capsys.readouterr().out
    assert "fixture" in output
    assert all(p["player_id"] in output for p in fixtures)
    assert asyncio.run(rows(fresh_migrated_db)) == before


@pytest.mark.parametrize("fixtures", [None, [], [{"player_id": ""}]])
def test_production_requires_fixture_inventory(fresh_migrated_db, tmp_path, monkeypatch, capsys, fixtures):
    pack = scratch_pack(tmp_path, monkeypatch, copy=False)
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    if fixtures is not None:
        (pack / "players.json").write_text(json.dumps(fixtures))
    with pytest.raises(SystemExit):
        asyncio.run(seed_content.main())
    expected = (
        "players.json: missing bound pack file"
        if fixtures is None
        else "players.json: <file>: /: expected nonempty world corpus"
        if not fixtures
        else "players.json: <row 0>: /player_id:"
    )
    assert expected in capsys.readouterr().out
    assert all(count == 0 for count in asyncio.run(row_counts(fresh_migrated_db)).values())
