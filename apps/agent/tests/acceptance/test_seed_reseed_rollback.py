# proof-family: catalog-seeding
"""Reseed over persisted rows: the runtime gate refuses an invalid or emptied catalog and commits nothing."""

import asyncio

import asyncpg
import pytest
from acceptance._seed_snapshot import default_mode as default_mode
from acceptance._seed_snapshot import release_history, row_counts, rows, seed_content


@pytest.mark.parametrize(
    "table, source, patch, omit, diagnostic",
    [
        (
            "locations",
            "fixture_quay",
            '{"exits":{"east":{"destination":"missing_persisted_location"}}}',
            "",
            "exits.east.destination: unknown destination 'missing_persisted_location'",
        ),
        (
            "npcs",
            "fixture_guide",
            '{"default_disposition":"unknown_disposition"}',
            "effect_shorthand",
            "/default_disposition: 'unknown_disposition' is not one of",
        ),
        (
            "scenes",
            "fixture_bell_scene",
            "{}",
            "instructions",
            "/instructions: required property is missing",
        ),
    ],
)
def test_reseed_rolls_back_on_invalid_persisted_row(
    fresh_migrated_db, monkeypatch, capsys, table, source, patch, omit, diagnostic
):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    history_before = asyncio.run(release_history(fresh_migrated_db))
    assert len(history_before) == 1
    before = asyncio.run(
        rows(
            fresh_migrated_db,
            """UPDATE locations
        SET data = data || '{"description":"before reseed"}' WHERE id = 'fixture_quay'""",
        )
    )
    seed = seed_content.seed

    async def corrupt_retained_row(connection, **kwargs):
        counts = await seed(connection, **kwargs)
        await connection.execute(
            f"UPDATE {table} SET data = (data || $2::jsonb) - $3::text WHERE id = $1", source, patch, omit
        )
        return counts

    monkeypatch.setattr(seed_content, "seed", corrupt_retained_row)
    with pytest.raises(SystemExit) as refusal:
        asyncio.run(seed_content.main())
    assert refusal.value.code == 1
    assert f"{table}.json: {source}: {diagnostic}" in capsys.readouterr().out
    assert asyncio.run(rows(fresh_migrated_db)) == before
    assert asyncio.run(release_history(fresh_migrated_db)) == history_before


@pytest.mark.parametrize(
    "table, source, patch, diagnostic",
    [
        (
            "errand_templates",
            "fixture_fetch_cord",
            '{"duration_min_seconds":false}',
            "/duration_min_seconds: must be number",
        ),
        ("inventory_pools", "fixture_supply_stock", '{"tier_1_items":false}', "/tier_1_items:"),
        (
            "archetype_abilities",
            "warrior_iron_stance",
            '{"applies_condition":"unimplemented_condition"}',
            "/applies_condition: must be equal to one of the allowed values",
        ),
    ],
)
def test_reseed_rolls_back_when_typescript_refuses_persisted_row(
    fresh_migrated_db, monkeypatch, capfd, table, source, patch, diagnostic
):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    asyncio.run(seed_content.main())
    history_before = asyncio.run(release_history(fresh_migrated_db))
    assert len(history_before) == 1
    before = asyncio.run(
        rows(
            fresh_migrated_db,
            """UPDATE locations
        SET data = data || '{"description":"before reseed"}' WHERE id = 'fixture_quay'""",
        )
    )
    seed = seed_content.seed

    async def corrupt_retained_row(connection, **kwargs):
        counts = await seed(connection, **kwargs)
        await connection.execute(f"UPDATE {table} SET data = data || $2::jsonb WHERE id = $1", source, patch)
        return counts

    monkeypatch.setattr(seed_content, "seed", corrupt_retained_row)
    with pytest.raises(ValueError, match="TypeScript runtime catalog validation failed"):
        asyncio.run(seed_content.main())
    assert f"{table}.json: {source}: {diagnostic}" in capfd.readouterr().err
    assert asyncio.run(rows(fresh_migrated_db)) == before
    assert asyncio.run(release_history(fresh_migrated_db)) == history_before


def test_seed_refuses_empty_required_runtime_table(fresh_migrated_db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    seed = seed_content.seed

    async def empty_prompt_world(connection: asyncpg.Connection, **kwargs) -> dict[str, int]:
        counts = await seed(connection, **kwargs)
        await connection.execute("DELETE FROM prompt_world")
        return counts

    monkeypatch.setattr(seed_content, "seed", empty_prompt_world)
    with pytest.raises(ValueError, match=r"^prompt_world produced no rows$"):
        asyncio.run(seed_content.main())
    assert not any(asyncio.run(row_counts(fresh_migrated_db)).values())
    assert asyncio.run(release_history(fresh_migrated_db)) == []
