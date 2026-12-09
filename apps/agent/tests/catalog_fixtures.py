"""Install authored catalogs for agent tests."""

import json
from functools import cache

import pytest
from archetype_abilities_config_fixture import setup_archetype_abilities_config_fixture
from archetype_milestones_config_fixture import setup_archetype_milestones_config_fixture
from archetypes_config_fixture import setup_archetypes_config_fixture
from companion_profiles_config_fixture import setup_companion_profiles_config_fixture
from mentor_variants_config_fixture import setup_mentor_variants_config_fixture
from npcs_config_fixture import setup_npcs_config_fixture
from pack_files import pack_file
from racial_resonance_config_fixture import setup_racial_resonance_config_fixture
from role_archetypes_config_fixture import setup_role_archetypes_config_fixture
from settlement_templates_config_fixture import setup_settlement_templates_config_fixture
from spells_config_fixture import setup_spells_config_fixture
from training_config_fixture import setup_training_config_fixture


@pytest.fixture(autouse=True)
def seed_training_config():
    """Populate training_rules._activity_types from content JSON before every test.

    Mirrors what load_training_activity_types() does at worker startup in
    production, but sync and file-based. Runs before each test so tests can
    freely call set_training_activity_types() to override without polluting
    other tests.
    """
    setup_training_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_archetypes():
    """Populate archetypes._archetypes from archetypes.json before every test.

    Mirrors load_archetypes() at worker startup, but sync and file-based, so
    chassis-fed math (calculate_max_hp, calculate_max_pools) resolves without a DB.
    """
    setup_archetypes_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_abilities(seed_spells):
    """Populate abilities._abilities from archetype_abilities.json before every test.

    Mirrors load_abilities() at worker/agent startup, but sync and file-based.
    Required so agent.py dm_session's guarded load_abilities() sees the map already
    populated (is_loaded() True) and skips the DB fetch in tests that exercise startup.

    Depends on seed_spells: spell-backed core rows compose their cast DATA from the
    catalog at parse time (Try 2), so spells must be loaded first — same ordering the
    production loader enforces (load_spells before load_abilities).
    """
    setup_archetype_abilities_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_spells():
    """Populate spells._spells from spells.json before every test.

    Mirrors load_spells() at worker/agent startup, but sync and file-based.
    Required so agent.py dm_session's guarded load_spells() sees the map already
    populated (is_loaded() True) and skips the DB fetch in tests that exercise startup.
    """
    setup_spells_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_racial_resonance():
    """Populate racial_resonance._bonuses from content before every test.

    Mirrors load_racial_resonance() at worker/agent startup, but sync and file-based.
    Required so agent.py dm_session's guarded load_racial_resonance() sees the map already
    populated (is_loaded() True) and skips the DB fetch in tests that exercise startup.
    """
    setup_racial_resonance_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_mentor_variants():
    """Populate mentor_variants._mentor_variants from content before every test.

    Mirrors load_mentor_variants() at worker/agent startup, but sync and
    file-based. Required so agent.py dm_session's guarded load_mentor_variants()
    sees the map already populated (is_loaded() True) and skips the DB fetch in
    tests that exercise startup.
    """
    setup_mentor_variants_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_role_archetypes():
    """Populate role_archetypes._role_archetypes from content before every test.

    Mirrors load_role_archetypes() at worker/agent startup, but sync and file-based.
    Required so agent.py / async_worker.py's guarded load_role_archetypes() sees the map
    already populated (is_loaded() True) and skips the DB fetch in tests that exercise startup.
    """
    setup_role_archetypes_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_companion_profiles():
    """Populate companion_profiles._companion_profiles from companions.json before every test.

    Mirrors load_companion_profiles() at agent startup, but sync and file-based. Required so
    agent.py's guarded load_companion_profiles() sees the catalog already populated
    (is_loaded() True) and skips the DB fetch in tests that exercise startup.
    """
    setup_companion_profiles_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_settlement_templates():
    """Populate settlement_templates._tiers/._personalities from content before every test.

    Mirrors load_settlement_templates() at agent startup, but sync and file-based. Required
    so agent.py's guarded load_settlement_templates() sees the catalog already populated
    (is_loaded() True) and skips the DB fetch in tests that exercise startup.
    """
    setup_settlement_templates_config_fixture()
    yield


@cache
def load_world_row_fixtures():
    from world_cultures import catalog as cultures
    from world_regions import catalog as regions

    content = pack_file("")
    fixtures = []
    for catalog in (regions, cultures):
        file = content / f"{catalog.table}.json"
        catalog.replace({row["id"]: row for row in json.loads(file.read_text())})
        fixtures.append((catalog, catalog.rows))
    return fixtures


@cache
def load_runtime_catalog_fixtures() -> None:
    from _gods_content import install_gods, parse_engine_implementations
    from action_sound_content import install_sound_catalogs, parse_sound_catalogs
    from aethos_clock import install_world_clock
    from creature_loot_catalog import install_loot_ids
    from prompt_world import install_prompt_world
    from unbound_autonomy import install_unbound
    from voices import admit_voices, install_voices

    content = pack_file("")

    def read(name: str):
        return json.loads((content / f"{name}.json").read_text())

    def index(name: str, key: str = "id") -> dict[str, dict]:
        return {row[key]: row for row in read(name)}

    install_voices(
        *admit_voices(
            index("voice_registry", "character_id"),
            index("npcs"),
            index("companions"),
            index("role_archetypes"),
            index("gods", "god_id"),
        )
    )
    install_gods(
        read("gods"),
        frozenset(row["id"] for row in read("archetypes")),
        parse_engine_implementations(read("engine_implementations")),
    )
    install_prompt_world(read("prompt_world"))
    install_sound_catalogs(*parse_sound_catalogs(read("combat_sounds"), read("action_sounds")))
    install_world_clock(read("world_clock"))
    install_unbound(read("unbound"))
    install_loot_ids([row["id"] for row in read("loot_tables")])


@pytest.fixture(autouse=True)
def seed_world_rows(monkeypatch):
    for catalog, rows in load_world_row_fixtures():
        monkeypatch.setattr(catalog, "rows", rows)


@pytest.fixture(autouse=True)
def seed_npcs():
    """Populate npcs._npcs from npcs.json before every test.

    Mirrors load_npcs() at worker/agent startup, but sync and file-based. Required so
    agent.py / async_worker.py's guarded load_npcs() sees the map already populated
    (is_loaded() True) and skips the DB fetch in tests that exercise startup, and so
    the consolidated narration shims resolve NPC personas via get_npc_sync().
    """
    setup_npcs_config_fixture()
    yield


@pytest.fixture(autouse=True)
def seed_milestones():
    """Populate milestones._milestones from archetype_milestones.json before every test.

    Mirrors load_milestones() at worker/agent startup, but sync and file-based.
    Required so agent.py dm_session's guarded load_milestones() sees the map already
    populated (is_loaded() True) and skips the DB fetch in tests that exercise startup.
    """
    setup_archetype_milestones_config_fixture()
    yield
