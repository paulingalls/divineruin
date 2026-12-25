"""Own one deployed migrate image and record calls to the real Docker CLI."""

import asyncio
import json
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest
from acceptance._livekit import checkout_livekit_settings
from acceptance._postgres_fixtures import migrated_database, provider_database
from acceptance._seed_snapshot import release_history
from content_release import build, write  # type: ignore[import-not-found]
from deploy_smoke_bucket import SmokeBucket, smoke_bucket  # type: ignore[import-not-found]
from pack_files import pack_file

ROOT = Path(__file__).resolve().parents[4]
VERSION = "pickup-acceptance"


def container_url(value: str) -> str:
    url = urlsplit(value)
    assert url.hostname in ("localhost", "127.0.0.1")
    return url._replace(netloc=url.netloc.replace(url.hostname, "host.docker.internal")).geturl()


class Operator:
    def __init__(self, project: str, env: dict[str, str], tmp: Path, dsn: str, media_url: str) -> None:
        self.project = project
        self.env = env
        self.tmp = tmp
        self.dsn = dsn
        self.media_url = media_url
        self.compose = ["docker", "compose", "-f", "deploy/compose.yml", "-p", project]

    async def invoke(self, artifact: Path, *, plan: bool = False) -> tuple[int, str]:
        args = ["--plan"] if plan else []
        run_log = self.tmp / "docker-argv"
        run_log.write_text("")
        child = await asyncio.create_subprocess_exec(
            "bash",
            "scripts/content-apply.sh",
            *args,
            str(artifact),
            "-p",
            self.project,
            cwd=ROOT,
            env=self.env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        started = time.monotonic()
        output: list[str] = []
        timed: list[str] = []

        async def read() -> None:
            assert child.stdout is not None
            async for line in child.stdout:
                output.append(line.decode())
                timed.append(f"+{time.monotonic() - started:.1f}s {output[-1]}")
            await child.wait()

        try:
            await asyncio.wait_for(read(), 90)
        except TimeoutError:
            pytest.fail(f"content-apply passed 90s.\n{''.join(timed)}database:\n{await self.activity()}")
        finally:
            print(f"content-apply took {time.monotonic() - started:.1f}s\n{''.join(timed)}")
            if child.returncode is None:
                child.kill()
                await child.wait()
        assert not {"build", "up", "restart"}.intersection(run_log.read_text().splitlines())
        assert child.returncode is not None
        return child.returncode, "".join(output)

    async def activity(self) -> str:
        conn = await asyncpg.connect(self.dsn)
        try:
            rows = await conn.fetch(
                """
                SELECT pid, pg_blocking_pids(pid) AS blocked_by, state, wait_event, left(query, 160) AS query
                FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()
                """
            )
            return "\n".join(str(tuple(row)) for row in rows)
        finally:
            await conn.close()

    async def apply(self, content: Path, label: str) -> int:
        artifact = self.tmp / f"{label}.json"
        write(build(content.parent, label), artifact)
        code, output = await self.invoke(artifact)
        assert code == 0, output
        receipt = (await release_history(self.dsn))[-1]
        assert receipt["version"] == label
        return receipt["id"]


async def remove_seed_players(dsn: str) -> None:
    player_ids = [row["player_id"] for row in json.loads(pack_file("players.json").read_text())]
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction():
            await conn.execute("DELETE FROM player_map_progress WHERE player_id = ANY($1::text[])", player_ids)
            await conn.execute("DELETE FROM players WHERE player_id = ANY($1::text[])", player_ids)
    finally:
        await conn.close()


@pytest.fixture(scope="module")
def pickup_database(request: pytest.FixtureRequest) -> Iterator[str]:
    if os.environ.get("PROOF_AGENT_PROVIDER") == "acceptance":
        yield from provider_database()
        return
    with migrated_database(request.getfixturevalue("postgres_container")) as dsn:
        yield dsn


@pytest.fixture(scope="module")
def operator(pickup_database: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Operator]:
    # The acceptance template carries fixture players. Production deliberately refuses them.
    asyncio.run(remove_seed_players(pickup_database))
    tmp = tmp_path_factory.mktemp("pickup-operator")
    project = f"dr-pickup-{uuid4().hex[:12]}"
    storage_env = dict(os.environ)
    if os.environ.get("PROOF_AGENT_PROVIDER") != "acceptance":
        storage_env.update(checkout_livekit_settings())
    with smoke_bucket(tmp, storage_env) as bucket:
        yield from _operator_with_bucket(pickup_database, tmp, project, bucket)


def _operator_with_bucket(dsn: str, tmp: Path, project: str, bucket: SmokeBucket) -> Iterator[Operator]:
    runtime = tmp / "runtime.env"
    settings = {
        "DATABASE_URL": container_url(dsn),
        "REDIS_URL": container_url(os.environ["REDIS_URL"]),
        "CONTENT_CACHE_PREFIX": f"{project}:",
    }
    env = {**os.environ, "DEPLOY_ENV_FILE": str(runtime), "RELEASE_VERSION": VERSION, "COMPOSE_PROJECT_NAME": project}
    bucket.install(env, settings)
    runtime.write_text("".join(f"{key}={value}\n" for key, value in settings.items()))
    runtime.chmod(0o600)
    harness = Operator(project, env, tmp, dsn, bucket.url)
    subprocess.run([*harness.compose, "build", "migrate"], cwd=ROOT, env=env, check=True, timeout=600)
    try:
        real_docker = shutil.which("docker")
        assert real_docker is not None
        wrapper = tmp / "docker"
        wrapper.write_text(
            '#!/usr/bin/env bash\nprintf "%s\\n" "$@" >> "$PICKUP_DOCKER_LOG"\nexec "$PICKUP_REAL_DOCKER" "$@"\n'
        )
        wrapper.chmod(0o755)
        env.update(
            PATH=f"{tmp}:{os.environ['PATH']}",
            PICKUP_DOCKER_LOG=str(tmp / "docker-argv"),
            PICKUP_REAL_DOCKER=real_docker,
        )
        yield harness
    finally:
        subprocess.run([*harness.compose, "down", "--rmi", "local"], cwd=ROOT, env=env, check=True, timeout=90)
        subprocess.run(
            ["docker", "image", "rm", f"{project}-migrate"], cwd=ROOT, env=env, capture_output=True, timeout=60
        )
