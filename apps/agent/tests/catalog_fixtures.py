"""Install authored catalogs for agent tests."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from ability_variants_config_fixture import setup_ability_variants_config_fixture
from archetype_abilities_config_fixture import setup_archetype_abilities_config_fixture
from archetype_milestones_config_fixture import setup_archetype_milestones_config_fixture
from archetypes_config_fixture import setup_archetypes_config_fixture
from companion_profiles_config_fixture import setup_companion_profiles_config_fixture
from npcs_config_fixture import setup_npcs_config_fixture
from pack_files import FIXTURE_PACK, pack_file
from racial_resonance_config_fixture import setup_racial_resonance_config_fixture
from role_archetypes_config_fixture import setup_role_archetypes_config_fixture
from settlement_templates_config_fixture import setup_settlement_templates_config_fixture
from spells_config_fixture import setup_spells_config_fixture
from training_config_fixture import setup_training_config_fixture

import creation_subset
from world_row_catalog import WorldRowCatalog

_world_rows: list[tuple[WorldRowCatalog, dict[str, dict]]] = []


def load_world_row_fixtures() -> None:
    from world_cultures import catalog as cultures
    from world_regions import catalog as regions

    _world_rows.clear()
    for catalog in (regions, cultures):
        file = pack_file(f"{catalog.table}.json")
        catalog.replace({row["id"]: row for row in json.loads(file.read_text())})
        _world_rows.append((catalog, catalog.rows))


def load_runtime_catalog_fixtures() -> None:
    from _gods_content import install_gods, parse_engine_implementations
    from ability_registry import admit_ability_modules
    from ability_registry import install as install_ability_modules
    from action_sound_content import install_sound_catalogs, parse_sound_catalogs
    from aethos_clock import install_world_clock
    from creature_loot_catalog import install_loot_ids
    from encounter_registry import install
    from encounter_registry_catalog import admit_encounter_families
    from event_rows import active as active_event
    from event_rows import install as install_event_rows
    from prompt_world import install_prompt_world
    from scene_encounter_registry import admit_scene_encounters
    from scene_encounter_registry import install as install_scene_encounters
    from unbound_autonomy import install_unbound
    from voices import admit_voices, install_voices

    content = pack_file("")

    def read(name: str):
        return json.loads((content / f"{name}.json").read_text())

    def index(name: str, key: str = "id") -> dict[str, dict]:
        return {row[key]: row for row in read(name)}

    indexes = {
        "voice_registry": index("voice_registry", "character_id"),
        "npcs": index("npcs"),
        "companions": index("companions"),
        "role_archetypes": index("role_archetypes"),
        "gods": index("gods", "god_id"),
    }
    install_voices(*admit_voices(indexes))
    install_gods(
        read("gods"),
        frozenset(row["id"] for row in read("archetypes")),
        parse_engine_implementations(read("engine_implementations")),
    )
    install_ability_modules(admit_ability_modules(read("ability_modules")))
    install_prompt_world(read("prompt_world"))
    install_sound_catalogs(*parse_sound_catalogs(read("combat_sounds"), read("action_sounds")))
    install_world_clock(read("world_clock"))
    install_event_rows((row for row in read("events") if active_event(row)), read("scenes"))
    install_scene_encounters(admit_scene_encounters(read("scene_encounters")))
    install(admit_encounter_families(read("encounter_families"), index("creatures"), index("encounter_templates")))
    creation_subset.install_creation_offer(
        creation_subset.admit_creation_offer(
            read("creation_offer"), index("racial_resonance_bonuses"), index("archetypes"), indexes["gods"]
        )
    )
    install_unbound(read("unbound"))
    install_loot_ids([row["id"] for row in read("loot_tables")])


def install_test_catalogs() -> None:
    setup_training_config_fixture()
    setup_archetypes_config_fixture()
    # Spell-backed abilities compose their cast data when parsed.
    setup_spells_config_fixture()
    setup_archetype_abilities_config_fixture()
    setup_racial_resonance_config_fixture()
    setup_ability_variants_config_fixture()
    setup_role_archetypes_config_fixture()
    setup_companion_profiles_config_fixture()
    setup_settlement_templates_config_fixture()
    setup_npcs_config_fixture()
    setup_archetype_milestones_config_fixture()


def install_session_catalogs() -> None:
    load_world_row_fixtures()
    load_runtime_catalog_fixtures()


@pytest.fixture
def fixture_pack() -> Iterator[Path]:
    try:
        with pytest.MonkeyPatch.context() as env:
            env.setenv("GAME_PACK_DIR", str(FIXTURE_PACK))
            install_session_catalogs()
            yield pack_file("")
    finally:
        install_session_catalogs()
        install_test_catalogs()


@pytest.fixture(autouse=True)
def seed_catalogs(request: pytest.FixtureRequest) -> Iterator[None]:
    if "fixture_pack" in request.fixturenames:
        request.getfixturevalue("fixture_pack")
    install_test_catalogs()
    with pytest.MonkeyPatch.context() as world:
        world.setattr(creation_subset, "_creation_offer", creation_subset.creation_offer())
        for catalog, rows in _world_rows:
            world.setattr(catalog, "rows", rows)
        yield
