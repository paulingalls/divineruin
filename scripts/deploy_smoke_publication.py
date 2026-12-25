"""Assert object publication and receipt ordering at the operator commands."""

import base64
import hashlib
import json
import shutil
import subprocess
import zlib

from content_release import build, write
from deploy_smoke_bucket import CACHE_CONTROL

RELEASE_STATE = """
const sql = new Bun.SQL(process.env.DATABASE_URL);
console.log(JSON.stringify(await sql`SELECT id, version, hash FROM content_releases ORDER BY id`));
await sql.close();
"""


def assert_unmigrated(h, bucket):
    count = h.bun("""
const sql = new Bun.SQL(process.env.DATABASE_URL);
const [row] = await sql`SELECT count(*)::int AS n FROM pg_tables WHERE schemaname = 'public'`;
console.log(row.n);
await sql.close();
""")
    assert count == "0", count
    assert bucket.versions() == {}


def assert_initial_publication(h, bucket, serving, pack):
    expected = {}
    for catalog in ("audio_manifest", "location_art"):
        for row in json.loads((pack / "content" / f"{catalog}.json").read_text()):
            if row["delivery"] == "remote":
                data = (pack / row["asset"]).read_bytes()
                key = hashlib.sha256(data).hexdigest() + (".mp3" if catalog == "audio_manifest" else ".png")
                expected[key] = data
    versions = bucket.versions()
    assert versions.keys() == expected.keys()
    assert all(len(entries) == 1 and entries[0] not in ("", "null") for entries in versions.values())
    for key, data in expected.items():
        bucket.read(key, data)
    for info in serving.values():
        settings = h.inspect(info[0])["Config"]["Env"]
        assert not set(bucket.private).intersection(item.partition("=")[0] for item in settings)
        for name in ("MEDIA_S3_ACCESS_KEY_ID", "MEDIA_S3_SECRET_ACCESS_KEY"):
            assert not any(bucket.private[name] in item for item in settings)
    print(f"Fetched and checked {len(expected)} remote objects after deploy", flush=True)
    return versions


def png_variant(data, label):
    chunk = b"tEXt" + b"Comment\0" + label.encode()
    return data[:-12] + (len(chunk) - 4).to_bytes(4, "big") + chunk + zlib.crc32(chunk).to_bytes(4, "big") + data[-12:]


def exercise(h, bucket, override, configure, deploy, snapshot, serving, record_job):
    shipped = h.root / "games/divineruin"
    pack = h.tmp / "portable-game-pack"
    shutil.copytree(shipped, pack)
    content = pack / "content"
    art_path = content / "location_art.json"
    pictures = json.loads(art_path.read_text())
    version = "portable-deployment-media"
    state, containers = snapshot(), serving()
    receipts = json.loads(h.bun(RELEASE_STATE))
    old_id = receipts[-1]["id"]
    before_versions = bucket.versions()
    artifact = h.tmp / "portable-media.json"

    def candidate(label):
        keys = {}
        for row in pictures[:2]:
            path = pack / row["asset"]
            original = (shipped / row["asset"]).read_bytes()
            data = png_variant(original, label)
            path.write_bytes(data)
            row.update(sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data))
            keys[row["sha256"] + ".png"] = (row["asset"], data)
        art_path.write_text(json.dumps(pictures))
        write(build(pack, version), artifact)
        return keys

    def invoke(path, error="", *, preview=False):
        env = dict(h.env)
        if preview:
            env.pop("MEDIA_PUBLISH_ENV_FILE")
        result = subprocess.run(
            [
                "bash",
                "scripts/content-apply.sh",
                *(["--plan"] if preview else []),
                str(path),
                "-p",
                h.project,
                "-f",
                str(h.tmp / "override.json"),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        output = result.stdout + result.stderr
        h.log.write(output)
        assert (result.returncode == 0) == (not error), output
        if error:
            assert error in output, output
        record_job(not error)
        return output

    def unchanged():
        assert snapshot() == state
        assert serving() == containers
        assert json.loads(h.bun(RELEASE_STATE)) == receipts

    override["services"].pop("migrate")
    configure()
    new = candidate("portable")
    # Building over the tag drops the image the serving container still runs.
    rebuild = f"FROM {h.project}-migrate\nLABEL com.divineruin.smoke-superseded={h.run_id}\n"
    h.command(["docker", "build", "-q", "-t", h.project + "-server", "-"], input=rebuild)
    preview = invoke(artifact, preview=True)
    assert "changed [sha256, size_bytes]" in preview, preview
    unchanged()
    assert bucket.versions() == before_versions
    envelope = json.loads(artifact.read_text())
    last = max(new)
    for fault in ("missing", "altered"):
        broken = h.tmp / f"{fault}-media.json"
        payload = envelope["media"][last]
        if fault == "missing":
            del envelope["media"][last]
        else:
            data = base64.b64decode(payload)
            envelope["media"][last] = base64.b64encode(bytes([data[0] ^ 1]) + data[1:]).decode()
        broken.write_text(json.dumps(envelope))
        output = invoke(broken, "missing or invalid artifact media" if fault == "missing" else "/sha256:")
        assert new[last][0] in output
        envelope["media"][last] = payload
        unchanged()
        assert bucket.versions() == before_versions

    denied = min(new)
    bucket.policy("PutObject", denied)
    mount = "/app/denied-media.json"
    override["services"]["migrate"] = {
        "volumes": [f"{artifact}:{mount}:ro"],
        "environment": {"CONTENT_RELEASE": mount},
    }
    configure()
    deploy(False, keep_healthy=True, error=f"{new[denied][0]} ({denied}): S3 PUT returned 403")
    unchanged()
    assert bucket.versions() == before_versions

    del override["services"]["migrate"]
    configure()
    bucket.policy(readable=set(before_versions))
    invoke(artifact, f"{new[denied][0]} ({denied}): public GET returned 403")
    denied_versions = bucket.versions()
    assert set(denied_versions) == {*before_versions, denied}
    invoke(artifact, f"{new[denied][0]} ({denied}): public GET returned 403")
    assert bucket.versions() == denied_versions
    unchanged()

    bucket.policy()
    headers = ("Content-Type: image/png", f"Cache-Control: {CACHE_CONTROL}")
    for fault in ("type", "cache", "body"):
        keys = candidate(fault)
        key = min(keys)
        source, data = keys[key]
        stored_headers = {
            "type": ("Content-Type: application/octet-stream", headers[1]),
            "cache": headers[:1],
            "body": headers,
        }[fault]
        bucket.request("PUT", key, data=b"wrong bytes" if fault == "body" else data, headers=stored_headers)
        versions = bucket.versions()
        error = {
            "type": "wrong public Content-Type",
            "cache": "wrong public Cache-Control",
            "body": "public bytes do not match SHA-256",
        }[fault]
        invoke(artifact, f"{source} ({key}): {error}")
        unchanged()
        assert bucket.versions() == versions

    new = candidate("portable")
    invoke(artifact)
    for key, (_, data) in new.items():
        bucket.read(key, data)
    applied_keys = {entry["row"]["data"]["sha256"] + ".png" for entry in snapshot()["location_art"]}
    assert new.keys() <= applied_keys
    after = json.loads(h.bun(RELEASE_STATE))
    assert after[:-1] == receipts and after[-1]["hash"] == envelope["hash"]
    assert serving() == containers
    versioned = bucket.versions()

    old = h.tmp / "rollback-media.json"
    settings = dict(h.env, GAME_PACK_DIR=str(pack), DATABASE_URL=h.fixture_db, MEDIA_BASE_URL=bucket.url)
    command = [
        str(h.root / "scripts/.venv/bin/python"),
        "scripts/content_release.py",
        "rollback",
        "--to",
        str(old_id),
        "--out",
        str(old),
    ]
    withheld = pictures[0]["asset"]
    old_key = hashlib.sha256((shipped / withheld).read_bytes()).hexdigest() + ".png"
    bucket.policy(readable=set(versioned) - {old_key})
    refusal = subprocess.run(command, env=settings, capture_output=True, text=True, timeout=90)
    assert refusal.returncode == 1 and withheld in refusal.stderr and "HTTP Error 403" in refusal.stderr
    assert not old.exists()
    assert bucket.versions() == versioned
    assert json.loads(h.bun(RELEASE_STATE)) == after
    bucket.policy()
    h.command(command, settings=settings)
    invoke(old, preview=True)
    invoke(old)
    assert bucket.versions() == versioned
    for row in pictures[:2]:
        old_data = (shipped / row["asset"]).read_bytes()
        old_hash = hashlib.sha256(old_data).hexdigest()
        bucket.read(old_hash + ".png", old_data)
        assert any(entry["row"]["data"]["sha256"] == old_hash for entry in snapshot()["location_art"])
    print(
        "Portable apply, publication refusals and rollback preserved media objects and serving containers", flush=True
    )
