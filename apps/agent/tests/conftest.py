"""Shared test fixtures — auto-mock agent factories, seed training config."""

import asyncio
import json
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from functools import cache
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from _db_lifecycle import configure_provider_redis, ensure_db_up, resolve_database_url, stop_if_started
from _paid_tests import (
    authorize_paid_calls,
    finish_paid_calls,
    install_paid_call_guard,
    paid_skip_reason,
)
from _repo_inventory import snapshot_repository
from archetype_abilities_config_fixture import setup_archetype_abilities_config_fixture
from archetype_milestones_config_fixture import setup_archetype_milestones_config_fixture
from archetypes_config_fixture import setup_archetypes_config_fixture
from companion_profiles_config_fixture import setup_companion_profiles_config_fixture
from db_reset import reset_db_globals
from mentor_variants_config_fixture import setup_mentor_variants_config_fixture
from npcs_config_fixture import setup_npcs_config_fixture
from pack_files import pack_file
from racial_resonance_config_fixture import setup_racial_resonance_config_fixture
from role_archetypes_config_fixture import setup_role_archetypes_config_fixture
from settlement_templates_config_fixture import setup_settlement_templates_config_fixture
from spells_config_fixture import setup_spells_config_fixture
from training_config_fixture import setup_training_config_fixture

import db
from dice import scripted_rolls


@pytest.fixture
def rolls() -> Callable[[Mapping[int, int | Sequence[int]]], AbstractContextManager[None]]:
    return scripted_rolls


# Tracks whether THIS process started docker compose, so sessionfinish only
# stops what sessionstart started, plus the DSN sessionstart resolved — the
# acceptance bdd fixture overwrites os.environ["DATABASE_URL"] and never
# restores it, so sessionfinish must not re-resolve.
_started_db = False
_db_url: str | None = None


def _is_xdist_worker(config: pytest.Config) -> bool:
    """True on an xdist worker subprocess; False on the controller / serial run."""
    return hasattr(config, "workerinput")


def pytest_configure(config: pytest.Config) -> None:
    install_paid_call_guard()
    snapshot_repository()
    if not _is_xdist_worker(config):
        configure_provider_redis()


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session: pytest.Session) -> None:
    """Ensure the dev DB and its seeded catalog are ready before tests start.

    Many non-acceptance tests connect to this checkout's dev Postgres, so a bare
    `pytest` would fail when docker isn't running. ensure_db_up() is a fast
    no-op when the DB is already reachable (the common dev case) and only starts
    docker compose when it's down. See _db_lifecycle.py.

    The DSN is resolved ONCE here and handed to both ends of the pair, because
    fixtures reassign os.environ["DATABASE_URL"] mid-session.

    Under pytest-xdist (-n N) every worker runs its own session; gating on the
    controller (no `workerinput`) ensures docker is started/stopped exactly once
    so a worker that finishes early can't stop the DB while others still query.
    """
    global _started_db, _db_url
    load_world_row_fixtures()
    load_runtime_catalog_fixtures()
    if _is_xdist_worker(session.config):
        return
    if os.environ.get("PROOF_AGENT_PROVIDER"):
        if not os.environ.get("DATABASE_URL"):
            raise RuntimeError("proof provider omitted DATABASE_URL")
        if os.environ["PROOF_AGENT_PROVIDER"] == "dev" and not os.environ.get("REDIS_URL"):
            raise RuntimeError("proof dev provider omitted REDIS_URL")
        return
    _db_url = resolve_database_url()
    _started_db = ensure_db_up(_db_url)
    try:
        from _seed_drift import refresh_seeded_catalog

        asyncio.run(refresh_seeded_catalog(_db_url))
    except BaseException:
        stop_if_started(_started_db, _db_url)
        raise


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Stop docker compose iff this run started it (never `down -v`).

    Runs only on the controller / serial run, mirroring pytest_sessionstart, so
    the dev DB is preserved and workers never tear it down mid-run.
    """
    attempts = finish_paid_calls()
    if attempts:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        if _is_xdist_worker(session.config):
            vars(session.config)["workeroutput"]["shouldfail"] = "\n".join(attempts)
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_sep("!", "\n".join(attempts))
    if _is_xdist_worker(session.config):
        return
    if not os.environ.get("PROOF_AGENT_PROVIDER"):
        stop_if_started(_started_db, _db_url)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip every paid provider test unless a human approved this run (see _paid_tests.py)."""
    for item in items:
        reason = paid_skip_reason((mark.name for mark in item.iter_markers()), os.environ)
        if reason is not None:
            item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture(autouse=True)
def _paid_call_guard(request: pytest.FixtureRequest):
    authorize_paid_calls((mark.name for mark in request.node.iter_markers()), os.environ)
    yield
    attempts = finish_paid_calls()
    if attempts:
        pytest.fail("\n".join(attempts), pytrace=False)


@pytest.fixture(autouse=True)
def mock_connection_deeds():
    import patron_deeds

    record_deed = patron_deeds.record_deed

    async def record(player_id, kind, *, conn):
        if not isinstance(conn, Mock):
            await record_deed(player_id, kind, conn=conn)

    with patch.object(patron_deeds, "record_deed", record):
        yield


@pytest.fixture(autouse=True)
def mock_combat_agent_factory():
    """Prevent real CombatAgent construction via start_combat in tests.

    CombatAgent inherits LiveKit Agent lifecycle methods that create
    unawaited coroutines during GC in test contexts. Mocking the factory
    avoids this while still testing the tool logic.
    """
    with patch("combat_agent.create_combat_agent", return_value=MagicMock()) as mock:
        yield mock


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
def stub_companion_hydrate_io():
    """Default-stub the fresh-session companion-state builder so DB-free tests stay DB-free
    (M6.4 / story-003; scope split out in story-007).

    agent.py/onboarding_tools call companion_relationship_queries.hydrate_companion_state at
    session start — it hits the DB. This stub stays global autouse: its reach is wide (~15
    startup/handoff/session-lifecycle tests across 4 dirs) and it carries NO tier semantics, so
    stubbing it everywhere masks nothing. The errand rank/affinity queries are stubbed separately
    and NARROWLY via stub_companion_errand_affinity_io (opt-in) so tier>1 errand/worker paths are
    not silently masked (concern 11908b7f8b29). Tests that need real hydrate (real-DB) override
    this fixture by name (e.g. tests/companion/test_relationship_persistence.py).
    """
    from session_data import CompanionState

    # player_level is required here exactly as it is on the real hydrate_companion_state: a
    # default on the stub alone would let production drop the argument and still go green.
    async def _fake_hydrate(player_id, companion_id, name, *, player_level, conn=None):
        return CompanionState(id=companion_id, name=name, player_level=player_level, session_count=1)

    with patch(
        "companion_relationship_queries.hydrate_companion_state",
        side_effect=_fake_hydrate,
    ):
        yield


@pytest.fixture(autouse=True)
def stub_creation_companion_grant():
    """Default-stub finalize_character's creation-time companion grant (story-003).

    finalize_character writes a companion_relationships row inside a broad `except Exception`,
    so an UNMOCKED test does not fail — it quietly performs real I/O. With DATABASE_URL set (the
    dev shell, and the `uv run pytest tests/<path>` inner loop this dir's CLAUDE.md endorses)
    that leaves uncleaned `test_player` / `player_1` rows in the shared dev DB, against the
    unique-keys-plus-cleanup rule for real-PG writes.

    Global autouse for the same reason as stub_companion_hydrate_io above: the grant carries NO
    semantics beyond "a row was inserted", so stubbing it everywhere masks nothing. A per-module
    opt-in cannot hold — the hazard is silent, so a new module that forgets to opt in writes to
    the dev DB with every test still green. Tests that ASSERT on the grant patch the same
    attribute and nest over this one; tests that exercise the writer itself bind it by direct
    import (tests/test_creation_companion_assignment.py) and are untouched.
    """
    with patch("db_mutations_companion.insert_companion_relationship_if_absent", new_callable=AsyncMock):
        yield


@pytest.fixture(autouse=True)
def stub_creation_portrait_generation():
    """Default-stub finalize_character's fire-and-forget portrait request.

    Unstubbed, every finalize test POSTs to the REST server's /api/images/generate: paid image
    generation whenever a dev server is up, and otherwise a connect the test loop cancels, whose
    orphaned coroutine fails an unrelated later test as "never awaited". Global autouse for the
    same reason as stub_creation_companion_grant: the hazard is silent, so an opt-in is forgotten.
    """
    with patch("creation_tools.generate_player_portrait", new_callable=AsyncMock):
        yield


@pytest.fixture
def stub_crafting_worker_io() -> Iterator[None]:
    items = {row["id"]: row for row in json.loads(pack_file("items.json").read_text())}
    pricing = next(row for row in json.loads(pack_file("pricing.json").read_text()) if row["id"] == "economy")
    with (
        patch("crafting_resolution.get_item", new_callable=AsyncMock, side_effect=items.get),
        patch("crafting_resolution.get_economy_pricing", new_callable=AsyncMock, return_value=pricing),
        patch("async_worker.db_mutations.increment_crafting_skill_counter", new_callable=AsyncMock),
    ):
        yield


@pytest.fixture
def stub_companion_errand_affinity_io():
    """Narrow, opt-in stub for the errand/worker companion-relationship DB calls (story-007).

    errand_tools and async_worker call companion_relationship_queries.cached_effective_rank (the
    bonus rank) and .apply_errand_affinity (the persisted nudge) — both hit the DB. Errand and
    worker unit tests opt in to stay DB-free. Decision rule for which opt-in mechanism: a single
    test module opts in with module-level `pytestmark = pytest.mark.usefixtures("...")`; an entire
    suite directory opts in once via an autouse wrapper in that dir's conftest.py (see
    worker_suite/conftest.py::_errand_affinity_for_worker), which re-requests this fixture so the
    patch block is never duplicated. Deliberately NOT autouse: forcing
    cached_effective_rank -> 1 globally masked tier>1 behavior in any integration test exercising
    a bonded companion (concern 11908b7f8b29 / decision 5a29b2786537).
    """
    with (
        patch(
            "companion_relationship_queries.cached_effective_rank",
            new_callable=AsyncMock,
            return_value=1,
        ),
        patch(
            "companion_relationship_queries.apply_errand_affinity",
            new_callable=AsyncMock,
            return_value=0,
        ),
    ):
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
    from unbound_autonomy import install_unbound

    content = pack_file("")

    def read(name: str):
        return json.loads((content / f"{name}.json").read_text())

    install_gods(
        read("gods"),
        frozenset(row["id"] for row in read("archetypes")),
        parse_engine_implementations(read("engine_implementations")),
    )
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


@pytest.fixture
async def dev_db_pool():
    """Point db.get_pool() at the docker-compose dev DB (started by pytest_sessionstart), then
    restore. Mirrors acceptance's reset_db_pool but for the dev DB the non-acceptance lane already
    relies on, resolving the DSN through _db_lifecycle.resolve_database_url — THIS checkout's stack
    (repo-root .env), not a hardcoded :55432, so a worktree run never writes the primary's database.
    Shared across all fast-lane real-PG tests (combat persistence/tx-integrity, death round-trip)."""
    prior = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = resolve_database_url()
    await reset_db_globals()
    try:
        yield await db.get_pool()
    finally:
        await reset_db_globals()
        if prior is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prior


# M24 story-006: stub the DB read leaf (db_mutations_veil_ward.read_active_ward), NOT the resolver,
# so ward gates run for real against a MagicMock conn. A mock-conn test defaults to "unwarded"; one
# that sets combat_state.veil_ward is genuinely warded. Real-PG tests are exempt. Suites that test
# the leaf itself shadow this with a no-op. Mirrors _combat_end_fixtures.default_condition_persistence.
from _combat_checkpoint_fixtures import checkpoint_fake_connections  # noqa: E402,F401  (autouse fixture)
from _ward_resolution_fixtures import default_unwarded_scope  # noqa: E402,F401  (autouse fixture)
