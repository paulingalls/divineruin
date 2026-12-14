"""Seed real alternate-owner rows while keeping the authored encounter templates."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from acceptance._postgres_fixtures import migrated_database
from acceptance.test_creature_catalog import seed_content
from catalog_fixtures import install_session_catalogs, install_test_catalogs
from db_reset import reset_db_globals
from pack_files import scratch_pack

from encounter_registry_catalog import load_encounter_families
from production_preflight import production_preflight


@pytest.fixture(scope="module")
def alternate_owner_seed(
    postgres_container: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[str, Path]]:
    directory = tmp_path_factory.mktemp("alternate_owner_pack")
    with migrated_database(postgres_container) as dsn:
        try:
            with pytest.MonkeyPatch.context() as env:
                content = scratch_pack(directory, env)
                mapping = json.loads((content / "encounter_families.json").read_text())
                creatures_path = content / "creatures.json"
                creatures = json.loads(creatures_path.read_text())
                renamed = {}
                for creature in creatures:
                    if (family := creature.get("encounter_family")) in mapping:
                        renamed[creature["id"]] = creature["id"] = f"alternate_{family}"
                creatures_path.write_text(json.dumps(creatures))
                templates_path = content / "encounter_templates.json"
                templates = json.loads(templates_path.read_text())
                for row in templates:
                    for enemy in row["enemies"]:
                        if enemy["creature_id"] in renamed:
                            enemy["creature_id"] = renamed[enemy["creature_id"]]
                templates_path.write_text(json.dumps(templates))
                env.setenv("DATABASE_URL", dsn)
                env.setenv("SEED_PRODUCTION", "0")
                asyncio.run(seed_content.main())
                asyncio.run(production_preflight("agent"))
        finally:
            install_session_catalogs()
            install_test_catalogs()
        yield dsn, directory


@pytest.fixture
async def alternate_owner_pack(alternate_owner_seed: tuple[str, Path], reset_db_pool: str) -> AsyncIterator[None]:
    dsn, directory = alternate_owner_seed
    try:
        with pytest.MonkeyPatch.context() as env:
            env.setenv("DATABASE_URL", dsn)
            env.setenv("GAME_PACK_DIR", str(directory))
            await reset_db_globals()
            await load_encounter_families()
            yield
    finally:
        await reset_db_globals()
        install_session_catalogs()
        install_test_catalogs()
