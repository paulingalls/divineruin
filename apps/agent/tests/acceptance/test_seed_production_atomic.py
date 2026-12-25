# proof-family: catalog-seeding
"""Atomic seed policy for deployment over live player data."""

import asyncio
import json

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import row_counts, rows, seed_content
from pack_files import scratch_pack

from db_content_queries import get_gathering_nodes_at_location
from db_mutations_gathering import deplete_node_quantity, mark_node_discovered
from db_queries import get_targets_at_location


@pytest.mark.asyncio
async def test_production_reseed_preserves_rows_and_deploys_authored_edits(
    fresh_migrated_db, tmp_path, monkeypatch, capsys
):
    pack = scratch_pack(tmp_path, monkeypatch)
    npc_file = pack / "npc_state.json"
    node_file = pack / "gathering_nodes.json"
    npcs = json.loads(npc_file.read_text())
    nodes = json.loads(node_file.read_text())
    npc = npcs[0]
    node = nodes[0]
    moved_npc = dict(npc, location="fixture_path", hp=dict(npc["hp"], current=3))
    new_npc = dict(npc, npc_id="fixture_new_guide", name="Ari", location=moved_npc["location"])
    new_respawn_days = node["respawn_days"] + 1

    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    monkeypatch.setenv("SEED_PRODUCTION", "1")
    await seed_content.main()
    assert "production" in capsys.readouterr().out
    initial = await rows(fresh_migrated_db)
    assert initial["creatures"] and initial["locations"]
    assert initial["players"] == initial["player_map_progress"] == []
    await rows(
        fresh_migrated_db,
        """
        INSERT INTO players (player_id, data) VALUES ('live_player', '{"name":"Live","level":3}');
        INSERT INTO player_map_progress (player_id, location_id, data)
        VALUES ('live_player', 'fixture_quay', '{"connections":["live"]}');
        """,
    )
    conn = await asyncpg.connect(fresh_migrated_db)
    try:
        assert npc in await get_targets_at_location(npc["location"], conn=conn)
        # NPC state has no gameplay writer yet.
        await conn.execute(
            "UPDATE npc_state SET data = $2::jsonb WHERE npc_id = $1", npc["npc_id"], json.dumps(moved_npc)
        )
        await mark_node_discovered(node["id"], conn=conn)
        await deplete_node_quantity(node["id"], node["quantity"], conn=conn)
        assert moved_npc in await get_targets_at_location(moved_npc["location"], conn=conn)
        before = await rows(fresh_migrated_db)

        await seed_content.main()
        assert moved_npc in await get_targets_at_location(moved_npc["location"], conn=conn)
        assert all(
            target["npc_id"] != npc["npc_id"] for target in await get_targets_at_location(npc["location"], conn=conn)
        )
        depleted_node = dict(node, quantity=0, discovered=True)
        assert depleted_node in await get_gathering_nodes_at_location(node["location_id"], conn=conn)
        assert await rows(fresh_migrated_db) == before

        location = before["locations"][0]
        await conn.execute(
            """UPDATE locations SET data = data || '{"description":"stale"}' WHERE id = $1""", location["id"]
        )
        node["respawn_days"] = new_respawn_days
        node_file.write_text(json.dumps(nodes))
        npc_file.write_text(json.dumps([*npcs, new_npc]))

        await seed_content.main()
        targets = await get_targets_at_location(moved_npc["location"], conn=conn)
        assert new_npc in targets
        assert moved_npc in targets
        assert all(
            target["npc_id"] != npc["npc_id"] for target in await get_targets_at_location(npc["location"], conn=conn)
        )
        edited_node = dict(depleted_node, respawn_days=new_respawn_days)
        assert edited_node in await get_gathering_nodes_at_location(node["location_id"], conn=conn)
        after = await rows(fresh_migrated_db)
    finally:
        await conn.close()

    for table in before.keys() - {"locations", "gathering_nodes", "npc_state"}:
        assert after[table] == before[table]
    assert {row["id"]: row["data"] for row in after["locations"]} == {
        row["id"]: row["data"] for row in before["locations"]
    }
    assert [row for row in after["locations"] if row["id"] != location["id"]] == before["locations"][1:]
    stored_npcs = {row["npc_id"]: row for row in after["npc_state"]}
    assert stored_npcs.pop(new_npc["npc_id"])["data"] == new_npc
    assert stored_npcs == {row["npc_id"]: row for row in before["npc_state"]}
    expected_nodes = {row["id"]: row["data"] for row in before["gathering_nodes"]}
    expected_nodes[node["id"]] = edited_node
    assert {row["id"]: row["data"] for row in after["gathering_nodes"]} == expected_nodes
    assert [row for row in after["gathering_nodes"] if row["id"] != node["id"]] == [
        row for row in before["gathering_nodes"] if row["id"] != node["id"]
    ]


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
