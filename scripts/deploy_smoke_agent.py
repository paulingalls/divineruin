"""Image-boundary deployment checks for the Python services."""

import json
import pathlib
import re
import tarfile
import time

from game_pack import pack_file

from advisory_locks import WORLD_LOOP
from aethos_clock import parse_world_clock

WORLD_RUNNING = '"event": "loop_running"'


def world_receipt(output):
    records = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    events = [row["event"] for row in records if row.get("service") == "world" and "event" in row]
    assert events.index("lock_acquired") < events.index("loop_running"), output
    running = next(row for row in records if row.get("service") == "world" and row.get("event") == "loop_running")
    assert "gathering_respawn" in running["jobs"], running


def check_world_stop(h, container):
    def lock_count():
        return int(
            h.bun(f"""const s = new Bun.SQL(process.env.DATABASE_URL);
const [row] = await s`SELECT count(*)::int AS count FROM pg_locks
WHERE database = (SELECT oid FROM pg_database WHERE datname = current_database())
AND locktype = 'advisory' AND classid = {WORLD_LOOP} AND objid = 0 AND objsubid = 2 AND granted`;
console.log(row.count); await s.close();""")
        )

    assert lock_count() == 1
    started = time.monotonic()
    h.command([*h.compose, "stop", "world"])
    elapsed = time.monotonic() - started
    state = h.inspect(container)["State"]
    assert elapsed < 60 and state["ExitCode"] == 0 and not state["OOMKilled"], (
        elapsed,
        state,
    )
    deadline = time.monotonic() + 5
    while lock_count():
        assert time.monotonic() < deadline, "world still owns its advisory lock after stopping"
        time.sleep(0.2)
    print(f"world stopped in {elapsed:.2f}s, exit 0, advisory lock released", flush=True)


def configure(override, project):
    override["networks"]["isolated"] = {"internal": True}
    override["services"]["proxy"]["networks"].append("isolated")
    for service in ("agent", "worker", "world"):
        override["services"][service] = {
            "image": project + "-agent",
            "networks": ["isolated"],
        }


def environment():
    # Read names, never credentials, without importing the agent's dependency graph.
    result = {
        name: "smoke-" + name + "-01234567890123456789012345678901"
        for name in (
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "DEEPGRAM_API_KEY",
            "INWORLD_API_KEY",
            "LIVEKIT_API_KEY",
            "LIVEKIT_API_SECRET",
        )
    }
    result.update(AGENT_ENV="production", LIVEKIT_URL="ws://127.0.0.1:1")
    return result


def image_checks(h, image, uid):
    metadata = h.inspect(image)
    architecture = metadata["Architecture"]
    server_architecture = h.command(["docker", "version", "--format", "{{.Server.Arch}}"], capture=True)
    assert architecture == server_architecture, (
        f"image architecture {architecture}, Docker server {server_architecture}"
    )
    for args, expected in [
        (
            ["python", "--version"],
            "Python " + pathlib.Path(".python-version").read_text().strip(),
        ),
        (["ffmpeg", "-version"], "n8.1.3-27-g8dca1586f4"),
    ]:
        output = h.command(["docker", "run", "--rm", image, *args], capture=True)
        print(output.splitlines()[0], flush=True)
        assert expected in output, output
    print(f"architecture {architecture}; uid {uid}", flush=True)
    h.command(
        [
            "docker",
            "run",
            "--rm",
            image,
            "python",
            "-c",
            "from pathlib import Path\nfor d in ('/var/lib/divineruin/media', '/app/apps/agent/transcripts'):\n    p = Path(d, 'smoke'); p.touch(); p.unlink()",
        ]
    )

    assert not any(re.search(r"(API_KEY|SECRET|TOKEN|PASSWORD)=", item) for item in metadata["Config"]["Env"])
    history = h.command(["docker", "history", "--no-trunc", image], capture=True)
    assert not re.search(r"(API_KEY|SECRET|TOKEN|PASSWORD)=", history)
    container = h.command(["docker", "create", image], capture=True)
    h.exports.append(container)
    archive = h.tmp / "agent-image.tar"
    h.command(["docker", "export", "-o", str(archive), container])
    with tarfile.open(archive) as tree:
        entries = tree.getmembers()
        paths = {entry.name.removeprefix("./") for entry in entries}
        files = {entry.name.removeprefix("./") for entry in entries if entry.isfile() or entry.issym() or entry.islnk()}
    allowed = {
        "app/" + str(path)
        for pattern in (
            "apps/agent/*.py",
            "apps/agent/pyproject.toml",
            "schema/**/*",
            "apps/mobile/assets/sounds/*.mp3",
            "apps/mobile/assets/sounds/textures/*.mp3",
            "assets/audio/prologue.mp3",
        )
        for path in pathlib.Path(".").glob(pattern)
        if path.is_file()
    }
    unexpected = {
        path
        for path in files
        if path.startswith("app/") and not path.startswith("app/apps/agent/.venv/") and path not in allowed
    }
    assert not unexpected, f"unexpected application files: {sorted(unexpected)[:8]}"
    for path in (
        "app/apps/agent/agent.py",
        "app/apps/agent/async_worker.py",
        "app/apps/agent/world_loop_worker.py",
        "app/schema/location.schema.json",
        "app/schema/npc.schema.json",
        "app/assets/audio/prologue.mp3",
    ):
        assert path in paths, path
    for source in pathlib.Path("apps/agent").glob("*.py"):
        assert "app/" + str(source) in paths, source
    for path in paths:
        parts = pathlib.PurePosixPath(path).parts
        assert not any(part == ".git" or part == ".env" or part.startswith(".env.") for part in parts), path
        if path.startswith("app/") and ".venv" not in parts:
            assert not set(parts) & {
                "tests",
                "fixtures",
                "test-fixtures",
                "__tests__",
            }, path
    archive.unlink()
    h.command(["docker", "rm", container])
    h.exports.remove(container)


def content_receipts(h, corpus, *, revised=False):
    def read(name):
        return json.loads((corpus / (name + ".json")).read_text())

    def sound(catalog, export):
        return next(row["id"] for row in read(catalog) if row["export"] == export)

    gods = read("gods")
    kaelen = next(row for row in gods if row["god_id"] == "kaelen")
    expected = {
        "kaelen": kaelen["short_name"],
        "displeasure": kaelen["whisper_profile"]["displeasure_prompt"],
        "iron_resolve": kaelen["layer_1_gift"]["mechanics"]["amount"],
        "tags": sorted(
            {"none"}
            | {
                clause["synergy_context"]
                for god in gods
                for synergy in god["layer_4_synergy_matrix"].values()
                for clause in synergy["clauses"]
                if clause.get("kind") == "context_check"
            }
        ),
        "creation_offers": {
            category: list(dict.fromkeys(ids)) for category, ids in read("creation_offer")["offers"].items()
        },
        "prompt_title": read("prompt_world")["title"],
        "first_dawn": parse_world_clock(read("world_clock")).first_dawn.isoformat(),
        "action_sound": sound("action_sounds", "ACTION_TRAVEL"),
        "combat_sound": sound("combat_sounds", "SOUND_COMBAT_START"),
        "autonomy": {
            "level": 47 if revised else 42,
            "max": 100,
            "tier": read("unbound")["tiers"][1],
        },
    }
    probe = (h.root / "scripts/deploy_smoke_agent_content.py").read_text()
    for service in ("agent", "worker"):
        print(
            h.command(
                [
                    *h.compose,
                    "run",
                    "--rm",
                    "-T",
                    "--no-deps",
                    service,
                    "python",
                    "-",
                    service,
                    json.dumps(expected),
                ],
                input=probe,
                capture=True,
            ),
            flush=True,
        )


def mutate_catalog_views(h, command):
    h.bun(
        "const s = new Bun.SQL(process.env.DATABASE_URL);"
        "const [latest] = await s`SELECT public.content_release_schema(id) AS schema "
        "FROM public.content_releases ORDER BY id DESC LIMIT 1`;"
        "try {"
        f"  for (const schema of ['public', latest.schema]) await s.unsafe({json.dumps(command)}.replaceAll('@', schema));"
        "} finally {await s.close();}"
    )


def missing_catalogs(h):
    tables = (
        "creation_offer",
        "world_clock",
        "combat_sounds",
        "action_sounds",
        "unbound",
        "gods",
        "encounter_families",
        "engine_implementations",
        "loot_tables",
    )
    for table, absent in [(table, False) for table in tables] + [
        ("world_clock", True),
        ("creation_offer", True),
    ]:
        rename = f"ALTER TABLE @.{table} RENAME TO smoke_saved_catalog;"
        replacement = "" if absent else f"CREATE TABLE @.{table} (LIKE @.smoke_saved_catalog);"
        mutate_catalog_views(h, rename + replacement)
        try:
            for service in ("agent",) if absent else ("agent", "worker"):
                source = (
                    "import asyncio; from production_preflight import production_preflight; "
                    f"asyncio.run(production_preflight({service!r}))"
                )
                output = h.command(
                    [
                        *h.compose,
                        "run",
                        "--rm",
                        "-T",
                        "--no-deps",
                        service,
                        "sh",
                        "-c",
                        'python -c "$1"; status=$?; test "$status" = 1',
                        "preflight",
                        source,
                    ],
                    capture=True,
                    merged=True,
                )
                assert "Content preflight failed: " + table in output, output
                assert "preflight complete" not in output, output
                print(
                    f"{service} ({'absent' if absent else 'empty'}): Content preflight failed: {table}",
                    flush=True,
                )
        finally:
            restore = f"DROP TABLE IF EXISTS @.{table}; ALTER TABLE @.smoke_saved_catalog RENAME TO {table};"
            mutate_catalog_views(h, restore)


def run(h, proxy, image):
    # Seed content only; runtime rows must not invite paid narration in the idle pass.
    counts = h.bun("""const s = new Bun.SQL(process.env.DATABASE_URL);
await s`TRUNCATE players CASCADE`;
await s`TRUNCATE async_activities, training_activities CASCADE`;
const [r] = await s`SELECT (SELECT count(*) FROM players)::int AS players,
(SELECT count(*) FROM async_activities)::int AS activities,
(SELECT count(*) FROM training_activities)::int AS training`;
console.log(JSON.stringify(r)); await s.close();""")
    assert json.loads(counts) == {"players": 0, "activities": 0, "training": 0}

    def case(service, marker, failure=False):
        h.command([*h.compose, "up", "-d", "--force-recreate", "--no-deps", service])
        container = h.command([*h.compose, "ps", "-a", "-q", service], capture=True)
        assert h.inspect(container)["Image"] == h.inspect(image)["Id"]
        deadline = time.monotonic() + 120
        try:
            while time.monotonic() < deadline:
                output = h.command(["docker", "logs", container], capture=True, merged=True)
                if marker in output:
                    if failure:
                        state = h.inspect(container)["State"]
                        if state["Running"]:
                            time.sleep(0.2)
                            continue
                        assert state["ExitCode"] != 0
                        assert all(
                            receipt not in output
                            for receipt in (
                                "failed to connect to livekit",
                                "Polling pass complete",
                                "lock_acquired",
                                WORLD_RUNNING,
                            )
                        ), output
                    else:
                        markers = [
                            "Preflight environment validated",
                            "Preflight Postgres query succeeded",
                            "Preflight content validated",
                            "Preflight Valkey PING succeeded",
                            "Preflight resources closed; preflight complete",
                            marker,
                        ]
                        positions = [output.index(item) for item in markers]
                        assert positions == sorted(positions), output
                        assert h.inspect(container)["State"]["Running"]
                        if service == "world":
                            world_receipt(output)
                            check_world_stop(h, container)
                        if service == "worker":
                            assert "Traceback" not in output and "ERROR" not in output
                    print(service + ": " + marker, flush=True)
                    return
                assert h.inspect(container)["State"]["Running"], output
                time.sleep(0.5)
            raise RuntimeError(service + " startup deadline expired")
        finally:
            h.command([*h.compose, "logs", "--no-color", service])
            h.command([*h.compose, "rm", "-s", "-f", service])

    case("world", WORLD_RUNNING)
    content_receipts(h, pack_file(""))
    missing_catalogs(h)
    case("agent", "failed to connect to livekit")
    path = proxy + "/proxies/valkey"
    assert h.http(path, {"enabled": False})[0] == 200
    case("agent", "Valkey preflight failed", failure=True)
    assert h.http(path, {"enabled": True})[0] == 200
    case("worker", "Polling pass complete")
    path = proxy + "/proxies/postgres"
    assert h.http(path, {"enabled": False})[0] == 200
    case("worker", "Postgres preflight failed", failure=True)
    case("world", "Postgres preflight failed", failure=True)
    assert h.http(path, {"enabled": True})[0] == 200
    mutate_catalog_views(h, "DELETE FROM @.npcs")
    case("agent", "Content preflight failed: npcs", failure=True)
    case("worker", "Content preflight failed: npcs", failure=True)
    h.bun("const s = new Bun.SQL(process.env.DATABASE_URL); await s`DELETE FROM world_clock`; await s.close();")
    case("world", "Content preflight failed: world_clock", failure=True)
