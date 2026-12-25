"""Checkout-side proof providers; tasks receive endpoints without Git or Docker calls."""

import asyncio
import fnmatch
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import asyncpg
import docker
import redis
from docker.errors import NotFound
from pack_selection import FIXTURE, SHIPPED, acceptance_template

CACHE_DATABASES = 512
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "apps/agent"), str(ROOT / "apps/agent/tests")]


def state_path(kind):
    from acceptance._livekit import checkout_livekit_settings

    settings = checkout_livekit_settings()
    return (
        Path(tempfile.gettempdir())
        / f"proof-stack-{kind}-{settings['WT_CHECKOUT_ID']}-{os.environ['PROOF_RUN_PID']}.json"
    )


def save_state(path, value):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream)


def exports(values):
    Path(os.environ["PROOF_PROVIDER_ENV"]).write_text("".join(f"{k}={v}\n" for k, v in values.items()))


def load_env():
    from _db_lifecycle import _read_env_file

    values = _read_env_file(ROOT / ".env")
    for key in ("DATABASE_URL", "REDIS_URL"):
        if key not in os.environ:
            os.environ[key] = values[key]


def require_declared_seed_inputs(modules):
    """Require seed-shaping modules in seeded-data for tasks retaining full seed keys."""
    declared = json.loads((ROOT / "proof.yaml").read_text())["inputs"]["seeded-data"]
    files = {getattr(sys.modules[m], "__file__", None) for m in modules}
    environment = Path(sys.prefix).resolve()
    paths = {
        path.relative_to(ROOT).as_posix()
        for path in (Path(file).resolve() for file in files if file)
        if path.is_relative_to(ROOT) and not path.is_relative_to(environment)
    }
    missing = sorted(p for p in paths if not any(fnmatch.fnmatch(p, d) for d in declared))
    if missing:
        raise RuntimeError(f"seed imports undeclared in proof.yaml inputs.seeded-data: {missing}")


async def apply_template_release(dsn: str) -> None:
    from acceptance._postgres_fixtures import _apply_migrations

    sys.path.insert(0, str(ROOT / "scripts"))
    import seed_content

    connection = await asyncpg.connect(dsn)
    try:
        await _apply_migrations(connection)
    finally:
        await connection.close()
    with patch.dict(os.environ, {"DATABASE_URL": dsn, "SEED_PRODUCTION": "0", "CONTENT_RELEASE": ""}):
        await seed_content.main()


def main(action):
    from _db_lifecycle import ensure_db_up, resolve_database_url, stop_if_started
    from _pack_storage import (
        create_fixture_database,
        drop_fixture_database,
        fixture_cache_url,
    )
    from acceptance._livekit import checkout_livekit_settings, ensure_livekit_server
    from acceptance._postgres_fixtures import _apply_migrations_and_seed

    state = state_path(action.split("-")[0] if "-" in action else "acceptance")
    if action == "dev-start":
        load_env()
        dsn = resolve_database_url()
        started = ensure_db_up(dsn)
        save_state(state, {"started": started, "dsn": dsn})
        # The persistent dev DB needs this tree's migrations and content; seed upserts
        # reset fixture player rows from the tracked players.json on every lane run.
        seed_environment = {
            **os.environ,
            "DATABASE_URL": dsn,
            "GAME_PACK_DIR": str(ROOT / SHIPPED),
        }
        seed_environment.pop("VIRTUAL_ENV", None)
        subprocess.run(
            ["bun", "run", "scripts/migrate.ts"],
            cwd=ROOT,
            env=seed_environment,
            check=True,
        )
        subprocess.run(
            [
                "uv",
                "run",
                "--project",
                "scripts",
                "--frozen",
                "python",
                "scripts/seed_content.py",
            ],
            cwd=ROOT,
            env=seed_environment,
            check=True,
        )
        fixture_redis = fixture_cache_url(os.environ["REDIS_URL"])
        with patch.dict(os.environ, {"GAME_PACK_DIR": str(ROOT / FIXTURE)}):
            fixture_dsn = asyncio.run(create_fixture_database(dsn))
        state.write_text(json.dumps({"started": started, "dsn": dsn, "fixture_dsn": fixture_dsn}))
        exports(
            {
                "PROOF_FIXTURE_DATABASE_URL": fixture_dsn,
                "PROOF_FIXTURE_REDIS_URL": fixture_redis,
                "PROOF_AGENT_PROVIDER": "dev",
                "DATABASE_URL": dsn,
                "REDIS_URL": os.environ["REDIS_URL"],
            }
        )
    elif action == "dev-stop":
        if state.exists():
            saved = json.loads(state.read_text())
            try:
                if target := saved.get("fixture_dsn"):
                    asyncio.run(drop_fixture_database(saved["dsn"], target))
            finally:
                stop_if_started(saved["started"], saved["dsn"])
                state.unlink()
    elif action in ("start", "bun-start", "e2e-start", "native-start"):
        settings = checkout_livekit_settings()
        kind = action.split("-")[0] if "-" in action else "acceptance"
        name = f"dr-proof-{kind}-{settings['WT_CHECKOUT_ID']}-{os.environ['PROOF_RUN_PID']}"
        labels = {
            "com.divineruin.clone": settings["WT_CLONE_ID"],
            "com.divineruin.checkout": settings["WT_CHECKOUT_ID"],
            "com.docker.compose.project": name,
            "divineruin.proof.run": os.environ["PROOF_RUN_PID"],
        }
        save_state(state, {"name": name, "labels": labels})
        client = docker.from_env()
        container = client.containers.run(
            "postgres:16-alpine",
            name=name,
            detach=True,
            environment={"POSTGRES_PASSWORD": "proof"},
            # Every proof job opens an agent pool plus Bun pools; 100 is too few at jobs = cores.
            command=["postgres", "-c", "max_connections=1000"],
            # A wildcard bind can share its port with another process listening on loopback.
            ports={"5432/tcp": ("127.0.0.1", None)},
            labels=labels,
        )
        print(f"proof Postgres start {container.id}", flush=True)
        container.reload()
        port = container.attrs["NetworkSettings"]["Ports"]["5432/tcp"][0]["HostPort"]
        admin = f"postgresql://postgres:proof@127.0.0.1:{port}/postgres"

        async def prepare():
            deadline = time.monotonic() + 60
            while True:
                try:
                    conn = await asyncpg.connect(admin)
                    break
                except (OSError, asyncpg.PostgresError):
                    if time.monotonic() >= deadline:
                        raise
                    await asyncio.sleep(0.2)
            try:
                packs = (SHIPPED, FIXTURE) if action in ("start", "bun-start") else (SHIPPED,)
                for pack in packs:
                    template = acceptance_template(pack)
                    await conn.execute(f'CREATE DATABASE "{template}"')
                    dsn = admin.rsplit("/", 1)[0] + f"/{template}"
                    with patch.dict(os.environ, {"GAME_PACK_DIR": str(ROOT / pack)}):
                        if action in ("e2e-start", "native-start"):
                            await apply_template_release(dsn)
                        else:
                            await _apply_migrations_and_seed(dsn)
            finally:
                await conn.close()
            if action == "native-start":
                conn = await asyncpg.connect(admin)
                try:
                    await conn.execute("CREATE DATABASE proof_native TEMPLATE proof_template")
                finally:
                    await conn.close()

        loaded = set(sys.modules)
        asyncio.run(prepare())
        require_declared_seed_inputs(set(sys.modules) - loaded)
        cache = client.containers.run(
            "valkey/valkey:8-alpine",
            name=f"{name}-redis",
            detach=True,
            command=[
                "valkey-server",
                "--databases",
                str(CACHE_DATABASES),
                "--save",
                "",
                "--appendonly",
                "no",
            ],
            ports={"6379/tcp": ("127.0.0.1", None)},
            labels=labels,
        )
        print(f"proof Valkey start {cache.id}", flush=True)
        cache.reload()
        cache_port = cache.attrs["NetworkSettings"]["Ports"]["6379/tcp"][0]["HostPort"]
        redis_url = f"redis://127.0.0.1:{cache_port}/0"
        deadline = time.monotonic() + 60
        with redis.Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1) as connection:
            while True:
                try:
                    connection.ping()
                    break
                except redis.RedisError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.2)
        if action in ("start", "native-start"):
            before = {c.id for c in client.containers.list(sparse=True)}
            server = ensure_livekit_server()
            print(
                f"proof LiveKit {'reuse' if server.container.id in before else 'start'} {server.container.id}",
                flush=True,
            )
        e2e = {}
        if action == "e2e-start":
            expected = subprocess.check_output(
                ["bash", "scripts/worktree-common.sh", "expected-env"],
                cwd=ROOT,
                text=True,
            )
            ports = {
                "E2E_API_PORT",
                "E2E_APP_PORT",
                "E2E_WEB_PORT",
                "E2E_LH_DEBUG_PORT",
            }
            e2e = {k: v for line in expected.splitlines() for k, v in [line.split("=", 1)] if k in ports}
            if set(e2e) != ports:
                raise RuntimeError("checkout authority did not supply all E2E ports")
            e2e["PROOF_E2E_ARTIFACTS"] = str(ROOT / "flake-artifacts")
        native = {}
        if action == "native-start":
            native = {
                "PROOF_NATIVE_CLONE": settings["WT_CLONE_ID"],
                "PROOF_NATIVE_ROOT": str(ROOT.resolve()),
                "PROOF_NATIVE_ARTIFACTS": str(
                    ROOT / "flake-artifacts" / f"native-maestro-{os.environ['PROOF_RUN_PID']}"
                ),
                "DATABASE_URL": admin.rsplit("/", 1)[0] + "/proof_native",
                "REDIS_URL": redis_url,
            }
        exports(
            {
                **e2e,
                "WT_CLONE_ID": settings["WT_CLONE_ID"],
                "WT_CHECKOUT_ID": settings["WT_CHECKOUT_ID"],
                "PROOF_AGENT_PROVIDER": "acceptance",
                "PROOF_ACCEPTANCE_ADMIN": admin,
                "PROOF_ACCEPTANCE_TEMPLATE": acceptance_template(SHIPPED),
                **(
                    {"PROOF_ACCEPTANCE_FIXTURE_TEMPLATE": acceptance_template(FIXTURE)} if action == "bun-start" else {}
                ),
                "PROOF_ACCEPTANCE_REDIS": redis_url,
                "PROOF_ACCEPTANCE_REDIS_DATABASES": str(CACHE_DATABASES),
                "DATABASE_URL": admin,
                **(
                    {
                        "PROOF_LIVEKIT_WS": server.ws_url,
                        "PROOF_LIVEKIT_HTTP": server.http_url,
                        "PROOF_LIVEKIT_KEY": server.api_key,
                        "PROOF_LIVEKIT_SECRET": server.api_secret,
                    }
                    if action in ("start", "native-start")
                    else {"REDIS_URL": redis_url}
                ),
                **native,
            }
        )
    elif action in ("stop", "bun-stop", "e2e-stop", "native-stop"):
        if state.exists():
            saved = json.loads(state.read_text())
            owned = []
            for name in (saved["name"], saved["name"] + "-redis"):
                try:
                    container = docker.from_env().containers.get(name)
                except NotFound:
                    continue
                if any(container.labels.get(k) != v for k, v in saved["labels"].items()):
                    raise RuntimeError("proof stack ownership changed; refusing removal")
                owned.append(container)
            failures: list[Exception] = []
            for container in owned:
                try:
                    container.remove(force=True, v=True)
                except Exception as error:
                    # Finish the other removals and surface every failure together.
                    failures.append(error)
            if len(failures) == 1:
                raise failures[0]
            if failures:
                raise ExceptionGroup("proof stack container removals failed", failures)
            state.unlink()
    else:
        raise ValueError(action)


if __name__ == "__main__":
    action = sys.argv[1]
    try:
        main(action)
    except BaseException as error:
        if action == "native-start":
            try:
                main("native-stop")
            except (OSError, docker.errors.DockerException, RuntimeError) as cleanup:
                raise BaseExceptionGroup("native provider startup and cleanup failed", [error, cleanup]) from None
        raise
