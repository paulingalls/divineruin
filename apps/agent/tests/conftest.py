"""Shared test fixtures — auto-mock agent factories, seed training config."""

import asyncio
import json
import os
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack
from datetime import datetime
from pathlib import Path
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
from aethos_clock_fixture import dial_instant
from catalog_fixtures import (
    fixture_pack as fixture_pack,
)
from catalog_fixtures import (
    install_session_catalogs,
)
from catalog_fixtures import (
    seed_catalogs as seed_catalogs,
)
from db_reset import reset_db_globals
from pack_files import pack_file, selection
from pytest_pack import select_pack

import aethos_clock
import db
from dice import scripted_rolls


@pytest.fixture(autouse=True)
def set_aethos_clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[int | datetime], None]:
    instant = dial_instant(10)

    def set_clock(value: int | datetime) -> None:
        nonlocal instant
        instant = dial_instant(value) if isinstance(value, int) else value

    monkeypatch.setattr(aethos_clock, "now", lambda: instant)
    return set_clock


@pytest.fixture
def rolls() -> Callable[[Mapping[int, int | Sequence[int]]], AbstractContextManager[None]]:
    return scripted_rolls


def _is_xdist_worker(config: pytest.Config) -> bool:
    """True on an xdist worker subprocess; False on the controller / serial run."""
    return hasattr(config, "workerinput")


def pytest_configure(config: pytest.Config) -> None:
    # An unawaited coroutine's warning names its creator only with origin tracking.
    sys.set_coroutine_origin_tracking_depth(16)
    pack = select_pack(config)
    provider = os.environ.get("PROOF_AGENT_PROVIDER")
    if provider == "dev" and pack == selection.FIXTURE:
        from _pack_storage import clean_fixture_cache

        cache_url = os.environ["PROOF_FIXTURE_REDIS_URL"]
        if not _is_xdist_worker(config):
            cleanup = ExitStack()
            config.add_cleanup(cleanup.close)
            cleanup.enter_context(clean_fixture_cache(cache_url))
        os.environ["DATABASE_URL"] = os.environ["PROOF_FIXTURE_DATABASE_URL"]
        os.environ["REDIS_URL"] = cache_url
    if provider == "acceptance":
        os.environ["PROOF_TEST_TEMPLATE"] = selection.acceptance_template(pack)
    install_paid_call_guard()
    snapshot_repository()
    if not _is_xdist_worker(config):
        configure_provider_redis()


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session: pytest.Session) -> None:
    """Install the selected catalogs and prepare storage once on the controller."""
    install_session_catalogs()
    if _is_xdist_worker(session.config):
        return
    if os.environ.get("PROOF_AGENT_PROVIDER"):
        if not os.environ.get("DATABASE_URL"):
            raise RuntimeError("proof provider omitted DATABASE_URL")
        if os.environ["PROOF_AGENT_PROVIDER"] == "dev" and not os.environ.get("REDIS_URL"):
            raise RuntimeError("proof dev provider omitted REDIS_URL")
        return
    from _pack_storage import (
        clean_fixture_cache,
        create_fixture_database,
        drop_fixture_database,
        fixture_cache_url,
        inherits_fixture_cache,
    )

    fixture_selected = pack_file("").parent == Path(selection.ROOT, selection.FIXTURE)
    if fixture_selected and inherits_fixture_cache(os.environ["REDIS_URL"]):
        return
    checkout_dsn = resolve_database_url()
    started = ensure_db_up(checkout_dsn)
    cleanup = ExitStack()
    session.config.add_cleanup(cleanup.close)
    cleanup.callback(stop_if_started, started, checkout_dsn)
    if fixture_selected:
        cache_url = fixture_cache_url(os.environ["REDIS_URL"])
        cleanup.enter_context(clean_fixture_cache(cache_url))
        os.environ["REDIS_URL"] = cache_url
        target = asyncio.run(create_fixture_database(checkout_dsn))
        cleanup.callback(lambda: asyncio.run(drop_fixture_database(checkout_dsn, target)))
        os.environ["DATABASE_URL"] = target
    else:
        from _seed_drift import refresh_seeded_catalog

        asyncio.run(refresh_seeded_catalog(checkout_dsn))


def pytest_sessionfinish(session: pytest.Session) -> None:
    """Turn unauthorized provider calls into a failed session."""
    attempts = finish_paid_calls()
    if attempts:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        if _is_xdist_worker(session.config):
            vars(session.config)["workeroutput"]["shouldfail"] = "\n".join(attempts)
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is not None:
            reporter.write_sep("!", "\n".join(attempts))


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
async def _fast_lane_pool_guard(request: pytest.FixtureRequest):
    """A fast-lane test that reaches db.get_pool() outside dev_db_pool leaves the pool on its own
    event loop. A later test that reaches the pool then reds by xdist ordering alone."""
    yield
    if db._pool is None or request.node.get_closest_marker("acceptance"):
        return
    await reset_db_globals()
    pytest.fail("Test reached db.get_pool() without dev_db_pool; patch the call or use the fixture", pytrace=False)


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
def stub_companion_hydrate_io():
    """Default-stub the fresh-session companion-state builder so DB-free tests stay DB-free
    (M6.4 / story-003; scope split out in story-007).

    agent.py/guided_scene_tools call companion_relationship_queries.hydrate_companion_state at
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
def stub_weapon_catalog() -> Iterator[AsyncMock]:
    from copy import deepcopy

    from item_effects import parse_item_row

    items = {row["id"]: row for row in json.loads(pack_file("items.json").read_text())}

    def get_item(item_id: str, **_kwargs: object) -> dict | None:
        row = items.get(item_id)
        return parse_item_row(item_id, deepcopy(row)) if row is not None else None

    with patch("db_content_queries.get_item", new_callable=AsyncMock, side_effect=get_item) as catalog:
        yield catalog


@pytest.fixture
def stub_crafting_worker_io() -> Iterator[None]:
    items = {row["id"]: row for row in json.loads(pack_file("items.json").read_text())}
    pricing = next(row for row in json.loads(pack_file("pricing.json").read_text()) if row["id"] == "economy")
    with (
        patch("crafting_resolution.require_crafting_npc", new_callable=AsyncMock),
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


@pytest.fixture(autouse=True)
def hp_projection_for_mock_connections(monkeypatch) -> None:
    import attribute_increase_persistence

    stamp = attribute_increase_persistence.stamp_player_projections

    async def stamp_on_database(player_id, *, conn):
        if not isinstance(conn, Mock):
            await stamp(player_id, conn=conn)

    monkeypatch.setattr(attribute_increase_persistence, "stamp_player_projections", stamp_on_database)


@pytest.fixture
def stub_guided_creation_io():
    from _prompt_render_fixtures import authored_opening
    from sample_fixtures import mock_txn

    with (
        patch("creation_tools.opening_scene", return_value=authored_opening()),
        patch("creation_tools.db.transaction", side_effect=lambda: mock_txn(object())),
        patch("creation_tools.scene_state.transition"),
    ):
        yield
