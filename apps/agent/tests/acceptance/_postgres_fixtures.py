"""Per-run acceptance databases with PID-owned orphan cleanup."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import asyncpg
import docker
import pytest
from acceptance._livekit import _handle_docker_unavailable, checkout_livekit_settings
from docker.errors import DockerException
from pack_files import pack_file, selection

if TYPE_CHECKING:
    from testcontainers.community.postgres import PostgresContainer

# The acceptance-pg-container decision disables Ryuk even for ad-hoc fixture users.
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

_REPO_ROOT = Path(__file__).resolve().parents[4]
_MIGRATIONS_DIR = _REPO_ROOT / "scripts" / "migrations"
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
_PG_IMAGE = "postgres:16-alpine"


async def _apply_migrations(conn: asyncpg.Connection) -> None:
    for sql_file in sorted(_MIGRATIONS_DIR.glob("*.sql")):
        await conn.execute(sql_file.read_text())


def _require_docker_or_skip() -> None:
    if os.environ.get("PROOF_AGENT_PROVIDER"):
        raise RuntimeError("proof tasks must use provider Postgres without Docker")
    try:
        docker.from_env().ping()
    except DockerException as exc:
        _handle_docker_unavailable(exc, require_docker=os.environ.get("REQUIRE_DOCKER") == "1")


async def _apply_migrations_and_seed(dsn: str) -> None:
    """Replay every scripts/migrations/*.sql in order, then seed content tables."""
    if str(_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS_DIR))
    import seed_content  # type: ignore[import-not-found]

    conn = await asyncpg.connect(dsn)
    try:
        await _apply_migrations(conn)
        await seed_content.seed(conn)
    finally:
        await conn.close()


def _owned_postgres_container() -> PostgresContainer:
    from testcontainers.community.postgres import PostgresContainer

    clone = checkout_livekit_settings()["WT_CLONE_ID"]
    if not clone:
        raise RuntimeError("checkout identity did not provide a Git clone ID")
    return PostgresContainer(
        _PG_IMAGE,
        name=f"divineruin-test-{os.getpid()}-pg-{uuid4().hex}",
        labels={"com.divineruin.clone": clone},
    )


def provider_database() -> Iterator[str]:
    admin = os.environ["PROOF_ACCEPTANCE_ADMIN"]
    pack = pack_file("").parent.relative_to(selection.ROOT).as_posix()
    template = os.environ["PROOF_TEST_TEMPLATE"]
    if template != selection.acceptance_template(pack):
        raise RuntimeError("Proof acceptance template does not match the selected pack")
    name = f"proof_task_{uuid4().hex}"
    dsn = urlunsplit(urlsplit(admin)._replace(path=f"/{name}"))

    async def execute(sql):
        conn = await asyncpg.connect(admin)
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
    try:
        yield dsn
    finally:
        asyncio.run(execute(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[str]:
    """Boot a per-run Postgres testcontainer (ryuk disabled); yield its asyncpg DSN."""
    if os.environ.get("PROOF_AGENT_PROVIDER"):
        yield from provider_database()
        return
    _require_docker_or_skip()
    with _owned_postgres_container() as pg:
        # testcontainers yields a SQLAlchemy/psycopg2 URL; asyncpg wants a bare scheme.
        dsn = pg.get_connection_url().replace("postgresql+psycopg2://", "postgresql://")
        yield dsn


@pytest.fixture(scope="session")
def migrated_db(postgres_container: str) -> str:
    """Apply migrations + content seed once per session; return the DSN."""
    if not os.environ.get("PROOF_AGENT_PROVIDER"):
        asyncio.run(_apply_migrations_and_seed(postgres_container))
    return postgres_container


@contextmanager
def migrated_database(postgres_container: str) -> Iterator[str]:
    """Create an empty migrated database and own its teardown."""
    name = f"acceptance_{uuid4().hex}"
    url = urlsplit(postgres_container)
    dsn = urlunsplit(url._replace(path=f"/{name}"))

    async def create() -> None:
        admin = await asyncpg.connect(postgres_container)
        try:
            await admin.execute(f'CREATE DATABASE "{name}"')
        finally:
            await admin.close()

    async def migrate() -> None:
        conn = await asyncpg.connect(dsn)
        try:
            await _apply_migrations(conn)
        finally:
            await conn.close()

    async def drop() -> None:
        admin = await asyncpg.connect(postgres_container)
        try:
            # A failed seed may leave a connection open; retain the case's failure.
            await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
        finally:
            await admin.close()

    asyncio.run(create())
    try:
        asyncio.run(migrate())
        yield dsn
    finally:
        asyncio.run(drop())


@pytest.fixture
def fresh_migrated_db(postgres_container: str) -> Iterator[str]:
    with migrated_database(postgres_container) as dsn:
        yield dsn
