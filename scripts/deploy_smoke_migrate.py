"""Exercise the operator deployment boundary against an isolated database."""

import json
import shutil
import socket
import subprocess
import time

from content_names import tokens
from content_release import build, write
from deploy_smoke_agent import WORLD_RUNNING, content_receipts, image_checks, world_receipt
from deploy_smoke_images import image_sources
from deploy_smoke_publication import assert_initial_publication, assert_unmigrated, exercise
from deploy_smoke_server import fixture
from game_pack import pack_file
from seed_policy import TABLE_MAP

PACK_MOUNT = "/review/game-pack"
REVIEW_LOCATION = "Deployment smoke pack location"

SERVICES = ("server", "agent", "worker", "world")


def revise_unbound(row):
    next(action for action in row["autonomy_actions"] if action["action"] == "won_alone")["amount"] = 9
    row["tiers"][1] = "Deployment smoke authored tier"


def revise_sound(rows, export):
    next(row for row in rows if row["export"] == export)["id"] += "_smoke"


def run(h, override, bucket):
    scratch_pack = h.tmp / "review-pack"
    corpus = scratch_pack / "content"
    shutil.copytree(pack_file(""), corpus)
    shutil.copytree(pack_file("").parent / "media", scratch_pack / "media")
    for name, edit in (
        ("locations", lambda rows: rows[0].update(name=REVIEW_LOCATION)),
        (
            "world_clock",
            lambda row: row.update(epoch="2026-01-03T00:00:00-05:00", day_start_hour=5),
        ),
        ("unbound", revise_unbound),
        (
            "prompt_world",
            lambda row: row.update(
                title="Deployment smoke authored title",
                plain_words=list(dict.fromkeys([*row["plain_words"], *tokens(REVIEW_LOCATION)])),
            ),
        ),
        ("action_sounds", lambda rows: revise_sound(rows, "ACTION_TRAVEL")),
        ("combat_sounds", lambda rows: revise_sound(rows, "SOUND_COMBAT_START")),
    ):
        path = corpus / f"{name}.json"
        rows = json.loads(path.read_text())
        edit(rows)
        path.write_text(json.dumps(rows))
    nodes_path = corpus / "gathering_nodes.json"
    valid_nodes = nodes_path.read_text()
    override["services"]["migrate"] = {
        "volumes": [f"{scratch_pack}:{PACK_MOUNT}:ro"],
        "environment": {"GAME_PACK_DIR": PACK_MOUNT},
    }
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        h.env["DEPLOY_HTTP_PORT"] = str(sock.getsockname()[1])
    url = "http://127.0.0.1:" + h.env["DEPLOY_HTTP_PORT"]
    event_file = h.tmp / "events.jsonl"
    stream = event_file.open("w")
    events = subprocess.Popen(
        [
            "docker",
            "events",
            "--format",
            "{{json .}}",
            "--filter",
            "label=com.docker.compose.project=" + h.project,
        ],
        stdout=stream,
        stderr=h.log,
        start_new_session=True,
    )
    h.children.append(events)
    h.built_images.extend(h.project + "-" + service for service in ("server", "agent", "migrate"))
    seen_jobs = set()

    def configure(changed=False):
        if changed:
            for service in SERVICES:
                override["services"].setdefault(service, {})["build"] = {
                    "labels": {"com.divineruin.smoke-revision": h.run_id}
                }
        (h.tmp / "override.json").write_text(json.dumps(override))

    def invalid():
        nodes = json.loads(valid_nodes)
        nodes[0]["location_id"] = "missing_smoke_location"
        nodes_path.write_text(json.dumps(nodes))

    def all_events():
        return [json.loads(line) for line in event_file.read_text().splitlines() if line.strip()]

    def serving():
        result = {}
        for service in SERVICES:
            ids = h.command([*h.compose, "ps", "-a", "-q", service], capture=True).splitlines()
            if ids:
                assert len(ids) == 1
                info = h.inspect(ids[0])
                result[service] = (
                    info["Id"],
                    info["Image"],
                    info["State"]["StartedAt"],
                )
        return result

    def runtime_image(image):
        # BuildKit can refresh attestations on an otherwise identical rebuild.
        info = h.inspect(image)
        return info["RootFS"], info["Config"]

    def snapshot():
        state = json.loads(
            h.bun("""
const s = new Bun.SQL(process.env.DATABASE_URL);
const tables = await s`SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename`;
const result = {};
for (const {tablename: t} of tables) {
  result[t] = await s.unsafe('SELECT row_to_json(t) AS row FROM "' + t + '" t ORDER BY row_to_json(t)::text');
}
console.log(JSON.stringify(result)); await s.close();
""")
        )
        return {t: state[t] for t in set(TABLE_MAP.values()) | {"player_map_progress", "_migrations"}}

    def receipt():
        (record,) = json.loads(
            h.bun("""
const s = new Bun.SQL(process.env.DATABASE_URL);
console.log(JSON.stringify(await s`SELECT version, hash, applied_by FROM content_releases`));
await s.close();
""")
        )
        return record

    def no_listener():
        try:
            h.http(url + "/api/health")
        except OSError:
            return
        raise AssertionError("health route reachable before successful deployment")

    def record_migrate_job(success):
        deadline = time.monotonic() + 5
        while True:
            recorded = all_events()
            jobs = [
                e
                for e in recorded
                if e.get("Action") == "die"
                and e["Actor"]["Attributes"].get("com.docker.compose.service") == "migrate"
                and e["Actor"]["Attributes"].get("com.docker.compose.oneoff") == "True"
                and e["Actor"]["ID"] not in seen_jobs
            ]
            if jobs or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        assert len(jobs) == 1, jobs
        job = jobs[0]
        seen_jobs.add(job["Actor"]["ID"])
        assert job["Actor"]["Attributes"]["exitCode"] == ("0" if success else "1")
        print(
            "migrate execution " + job["Actor"]["ID"][:12] + (" succeeded" if success else " refused"),
            flush=True,
        )
        return job

    def deploy(
        success,
        keep_healthy=False,
        error="unknown location_id 'missing_smoke_location'",
    ):
        output_path = h.tmp / ("attempt-" + str(len(seen_jobs)) + ".log")
        with output_path.open("w") as output:
            child = subprocess.Popen(
                [
                    "bash",
                    "scripts/deploy-up.sh",
                    "-p",
                    h.project,
                    "-f",
                    str(h.tmp / "override.json"),
                ],
                env=dict(h.env, RELEASE_VERSION="inherited-version", CONTENT_APPLIED_BY="inherited-operator"),
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            h.children.append(child)
            deadline = time.monotonic() + 900
            next_probe = 0
            while child.poll() is None:
                assert time.monotonic() < deadline, "deploy deadline expired"
                if keep_healthy and time.monotonic() >= next_probe:
                    h.health(url)
                    next_probe = time.monotonic() + 5
                time.sleep(0.2)
        output = output_path.read_text()
        h.log.write(output)
        h.log.flush()
        assert (child.returncode == 0) == success, output
        if success:
            assert "Seed mode: production" in output and "all validations passed" in output
        else:
            assert error in output, output
        return record_migrate_job(success), output

    def assert_content():
        expected_migrations = sorted(p.name for p in (h.root / "scripts/migrations").glob("*.sql"))
        migrations = json.loads(
            h.bun("""
const s = new Bun.SQL(process.env.DATABASE_URL);
console.log(JSON.stringify((await s`SELECT name FROM _migrations ORDER BY name`).map(r => r.name)));
await s.close();
""")
        )
        assert migrations == expected_migrations and migrations
        state = snapshot()
        assert state["players"] == state["player_map_progress"] == []
        for filename, table in TABLE_MAP.items():
            if table == "players":
                continue
            authored = json.loads((corpus / filename).read_text())
            actual = [r["row"]["data"] for r in state[table]]
            if isinstance(authored, dict):
                assert state[table] == [{"row": {"id": filename.removesuffix(".json"), "data": authored}}], table
                continue
            assert authored and len(authored) == len(actual) and all(row in actual for row in authored), table
        return state

    try:
        configure()
        resolved = json.loads(h.command([*h.compose, "config", "--format", "json"], capture=True))
        assert all(
            resolved["services"][s]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
            for s in SERVICES
        )
        no_listener()
        locations_path = corpus / "locations.json"
        valid_locations = locations_path.read_text()
        malformed_locations = json.loads(valid_locations)
        first_location = malformed_locations[0]
        del first_location["name"]
        locations_path.write_text(json.dumps(malformed_locations))
        _, output = deploy(
            False,
            error=f"locations.json: {first_location['id']}: /name: required property is missing",
        )
        print(
            next(line for line in output.splitlines() if f"{first_location['id']}: /name" in line),
            flush=True,
        )
        uid = h.command(
            [
                "docker",
                "run",
                "--rm",
                "--entrypoint",
                "id",
                h.project + "-migrate",
                "-u",
            ],
            capture=True,
        )
        assert uid.isdigit() and int(uid) > 0
        assert serving() == {}
        no_listener()
        assert_unmigrated(h, bucket)

        locations_path.write_text(valid_locations)
        job, _ = deploy(True)
        state = serving()
        assert set(state) == set(SERVICES), (set(state), set(SERVICES))
        recorded = all_events()
        starts = [
            e
            for e in recorded
            if e.get("Action") == "start" and e["Actor"]["Attributes"].get("com.docker.compose.service") in SERVICES
        ]
        assert {e["Actor"]["Attributes"]["com.docker.compose.service"] for e in starts} == set(SERVICES)
        assert all(e["timeNano"] > job["timeNano"] for e in starts), "serving started before migration completed"
        print("successful migrate die precedes all serving starts", flush=True)
        h.ready(url)
        h.health(url)
        image_sources(h, state["server"][1])
        print("server image contains schemas and no content rows", flush=True)
        for service, marker in (
            ("agent", "failed to connect to livekit"),
            ("worker", "Polling pass complete"),
            ("world", WORLD_RUNNING),
        ):
            for _ in range(240):
                output = h.command(["docker", "logs", state[service][0]], capture=True, merged=True)
                if marker in output:
                    assert "Preflight resources closed; preflight complete" in output
                    if service == "world":
                        world_receipt(output)
                    break
                time.sleep(0.5)
            else:
                raise AssertionError(service + " startup marker missing")
        initial_versions = assert_initial_publication(h, bucket, state, scratch_pack)
        baseline = assert_content()
        assert any(entry["row"]["data"]["name"] == REVIEW_LOCATION for entry in baseline["locations"])
        print(f"alternate pack persisted location: {REVIEW_LOCATION}", flush=True)
        agent_image = state["agent"][1]
        assert state["world"][1] == agent_image
        agent_uid = h.command(
            ["docker", "run", "--rm", "--entrypoint", "id", agent_image, "-u"],
            capture=True,
        )
        assert agent_uid.isdigit() and int(agent_uid) > 0
        image_checks(h, agent_image, agent_uid)
        print(f"runtime images {state['server'][1]} and {agent_image}", flush=True)
        content_receipts(h, corpus, revised=True)
        migrate_image = h.inspect(h.project + "-migrate")["Id"]
        migrate_runtime = runtime_image(migrate_image)
        serving_images = {service: runtime_image(info[1]) for service, info in state.items()}
        version = h.command(["git", "-C", str(h.root), "describe", "--tags", "--always", "--dirty"], capture=True)
        for image in (migrate_image, state["server"][1], agent_image):
            versions = [value for value in h.inspect(image)["Config"]["Env"] if value.startswith("RELEASE_VERSION=")]
            assert versions == [f"RELEASE_VERSION={version}"], versions
        user = h.command(["id", "-un"], capture=True)
        host = h.command(["hostname", "-s"], capture=True)
        operator = f"{user}@{host}"
        alternate = receipt()
        assert alternate == {"version": version, "hash": build(scratch_pack, version).hash, "applied_by": operator}
        print(f"alternate pack release recorded with image version {version} and hash {alternate['hash']}", flush=True)

        _, output = deploy(True)
        assert "No new migrations to apply." in output
        assert bucket.versions() == initial_versions
        assert runtime_image(h.project + "-migrate") == migrate_runtime
        refreshed_rows = snapshot()
        assert refreshed_rows == baseline, {
            table: (baseline[table][:1], rows[:1]) for table, rows in refreshed_rows.items() if rows != baseline[table]
        }
        refreshed = serving()
        assert all(refreshed[service][0] != state[service][0] for service in SERVICES)
        assert all(runtime_image(refreshed[service][1]) == serving_images[service] for service in SERVICES)
        state = refreshed
        h.ready(url)
        print(
            "unchanged image: fresh job and readers; complete row snapshots unchanged",
            flush=True,
        )

        configure(changed=True)
        invalid()
        _, output = deploy(False, keep_healthy=True)
        print(
            next(line for line in output.splitlines() if "missing_smoke_location" in line),
            flush=True,
        )
        assert runtime_image(h.project + "-migrate") == migrate_runtime
        changed = {
            service: runtime_image(h.project + "-" + ("agent" if service in ("worker", "world") else service))
            for service in SERVICES
        }
        assert all(changed[service] != serving_images[service] for service in SERVICES)
        assert serving() == state
        h.health(url)
        assert snapshot() == baseline
        print(
            "changed images: failed job preserved all serving ids, images, start times and health",
            flush=True,
        )

        nodes_path.write_text(valid_nodes)
        roles_path = corpus / "role_archetypes.json"
        valid_roles = roles_path.read_text()
        roles = json.loads(valid_roles)
        roles[0]["default_disposition"] = "invalid-smoke-disposition"
        roles_path.write_text(json.dumps(roles))
        deploy(False, keep_healthy=True, error="default_disposition")
        assert serving() == state
        assert snapshot() == baseline
        h.health(url)
        roles_path.write_text(valid_roles)
        deploy(True)
        h.ready(url)
        h.health(url)
        current = serving()
        assert all(runtime_image(current[service][1]) == changed[service] for service in SERVICES)
        assert assert_content() == baseline
        account = fixture(h)
        status, auth, _ = h.http(url + "/api/auth/verify-code", {"email": account["email"], "code": "123456"})
        assert status == 200 and auth["account_id"] == account["id"], auth
        recipes_path = corpus / "recipes.json"
        recipes = json.loads(recipes_path.read_text())
        recipe = recipes[0]

        def recipe_name():
            status, body, _ = h.http(url + "/api/activity-templates", token=auth["token"])
            assert status == 200, body
            return next(
                item["name"] for group in body["groups"] for item in group["items"] if item["id"] == recipe["id"]
            )

        assert recipe_name() == recipe["name"]
        recipe["name"] = "Deployment smoke revised recipe"
        recipes_path.write_text(json.dumps(recipes))
        unchanged_image = runtime_image(h.project + "-server")
        deploy(True)
        h.ready(url)
        h.health(url)
        assert runtime_image(h.project + "-server") == unchanged_image
        assert recipe_name() == recipe["name"], "HTTP catalog retained pre-deployment recipe"
        print("content-only deployment refreshes the HTTP catalog", flush=True)
        before_apply = serving()
        recipe["name"] = "Deployment smoke live recipe"
        recipes_path.write_text(json.dumps(recipes))
        artifact_path = h.tmp / "live-release.json"
        write(build(scratch_pack, version), artifact_path)
        h.command(
            [
                "bash",
                "scripts/content-apply.sh",
                str(artifact_path),
                "-p",
                h.project,
                "-f",
                str(h.tmp / "override.json"),
            ]
        )
        record_migrate_job(True)
        assert serving() == before_apply
        assert recipe_name() == recipe["name"]
        print(
            "operator apply refreshes the HTTP catalog in the serving containers",
            flush=True,
        )
        accepted = serving()
        accepted_rows = snapshot()
        override["services"]["migrate"]["environment"]["REDIS_URL"] = "redis://127.0.0.1:1"
        configure()
        deploy(False, keep_healthy=True, error="Valkey content-cache invalidation failed")
        assert serving() == accepted
        assert snapshot() == accepted_rows
        h.health(url)
        print("cache invalidation failure preserves serving containers", flush=True)

        del override["services"]["migrate"]
        configure()
        h.command([*h.compose, "stop", *SERVICES])
        h.bun("""
const s = new Bun.SQL(process.env.DATABASE_URL);
await s.begin(async (tx) => {
  const schemas = await tx`SELECT public.content_release_schema(id) AS name FROM public.content_releases`;
  for (const { name } of schemas) {
    await tx`DROP SCHEMA IF EXISTS ${tx(name)} CASCADE`;
  }
  await tx.unsafe("DROP SCHEMA public CASCADE; CREATE SCHEMA public");
});
await s.close();
""")
        deploy(True)
        h.ready(url)
        artifact = json.loads(
            h.command(
                ["docker", "run", "--rm", "--entrypoint", "cat", h.project + "-migrate", "/app/content-release.json"],
                capture=True,
            )
        )
        shipped = receipt()
        assert shipped == {"version": artifact["version"], "hash": artifact["hash"], "applied_by": operator}
        assert shipped["version"] == version
        assert shipped["hash"] != alternate["hash"]
        print(f"shipped artifact release recorded with image version {version} and hash {shipped['hash']}", flush=True)

        missing_release = "/app/missing-smoke-release.json"
        override["services"]["migrate"] = {"environment": {"CONTENT_RELEASE": missing_release}}
        configure()
        deploy(False, keep_healthy=True, error=f"No such file or directory: '{missing_release}'")
        assert receipt() == shipped
        exercise(h, bucket, override, configure, deploy, snapshot, serving, record_migrate_job)
    finally:
        h.stop(events)
        stream.close()
