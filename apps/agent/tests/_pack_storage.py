"""Fixture storage on the checkout-owned development services."""

import hashlib
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import asyncpg
from acceptance._postgres_fixtures import _apply_migrations_and_seed
from redis import Redis


def fixture_cache_url(base: str) -> str:
    endpoint = urlsplit(base)
    options = dict(parse_qsl(endpoint.query))
    database = int(options.pop("db", endpoint.path.strip("/") or "0"))
    if database == 15:
        raise ValueError("Valkey database 15 is reserved for the checkout's fixture tests")
    return urlunsplit(endpoint._replace(path="/15", query=urlencode(options)))


_CACHE_LEASE = "PYTEST_FIXTURE_CACHE_LEASE"


def inherits_fixture_cache(url: str) -> bool:
    return os.environ.get(_CACHE_LEASE) == url


@contextmanager
def clean_fixture_cache(url: str) -> Iterator[None]:
    import fcntl

    if inherits_fixture_cache(url):
        yield
        return
    endpoint = urlsplit(url)
    key = hashlib.sha256(f"{endpoint.hostname}:{endpoint.port}".encode()).hexdigest()
    lock = Path(tempfile.gettempdir()) / f"divineruin-fixture-cache-{key}.lock"
    with lock.open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        with Redis.from_url(url) as cache:
            cache.flushdb()
        previous = os.environ.get(_CACHE_LEASE)
        os.environ[_CACHE_LEASE] = url
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop(_CACHE_LEASE, None)
            else:
                os.environ[_CACHE_LEASE] = previous


async def create_fixture_database(admin: str) -> str:
    name = f"fixture_{uuid4().hex}"
    target = urlunsplit(urlsplit(admin)._replace(path=f"/{name}"))
    conn = await asyncpg.connect(admin)
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
        try:
            await _apply_migrations_and_seed(target)
        except BaseException:
            await conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
            raise
    finally:
        await conn.close()
    return target


async def drop_fixture_database(admin: str, target: str) -> None:
    name = urlsplit(target).path[1:]
    if not name.startswith("fixture_") or not name.removeprefix("fixture_").isalnum():
        raise ValueError("unexpected fixture database name")
    conn = await asyncpg.connect(admin)
    try:
        await conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    finally:
        await conn.close()
