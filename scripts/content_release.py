"""Build, verify, and select immutable content release artifacts."""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import mkstemp

from content_check import Snapshot, check_tree, reject_json_constant, validate_rows
from game_pack import ROOT, game_pack_dir
from media_rows import MEDIA, MediaFiles, object_key


@dataclass(frozen=True)
class ContentRelease:
    version: str
    hash: str
    catalogs: Snapshot
    composed_against: int | None = None
    media: dict[str, bytes] = field(default_factory=dict, repr=False)


def _canonical_json(value: Snapshot) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(catalogs: Snapshot) -> str:
    return hashlib.sha256(_canonical_json(catalogs).encode("utf-8")).hexdigest()


def _admit(errors: list[str], notices: list[str]) -> None:
    for notice in notices:
        print(notice)
    if errors:
        raise ValueError("\n".join(errors))


def build(pack: Path, version: str) -> ContentRelease:
    if not version.strip():
        raise ValueError("Content release version must be nonempty")
    files = MediaFiles(pack)
    catalogs, errors, notices = check_tree(pack, media=files)
    _admit(errors, notices)
    return ContentRelease(version, digest(catalogs), catalogs, media=files.payloads)


def read(path: Path) -> ContentRelease:
    envelope = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_json_constant)
    required = {"version", "hash", "catalogs"}
    if not isinstance(envelope, dict) or envelope.keys() - {"composed_against", "media"} != required:
        raise ValueError(f"{path}: expected a content release with version, hash and catalogs")
    version, expected, catalogs = (envelope[key] for key in ("version", "hash", "catalogs"))
    base = envelope.get("composed_against")
    if "composed_against" in envelope and (type(base) is not int or base <= 0):
        raise ValueError(f"{path}: composed_against must be a positive integer release id")
    if not isinstance(expected, str):
        raise ValueError(f"{path}: expected a string hash and a catalogs object")
    payloads = envelope.get("media", {})
    if not isinstance(payloads, dict):
        raise ValueError(f"{path}: media must be an object")

    def decode(catalog: str, row: dict) -> bytes:
        key = object_key(catalog, row)
        payload = payloads.get(key)
        if not isinstance(payload, str):
            raise ValueError(f"{row['asset']!r}: missing or invalid artifact media {key}")
        try:
            return base64.b64decode(payload, validate=True)
        except ValueError as error:
            raise ValueError(f"{row['asset']!r}: invalid base64 for artifact media {key}") from error

    release = checked_release(
        version,
        catalogs,
        source=str(path),
        media=MediaFiles(game_pack_dir(), decode),
        composed_against=base,
        expected=expected,
    )
    if extras := payloads.keys() - release.media.keys():
        raise ValueError(f"{path}: unexpected artifact media: {', '.join(sorted(extras))}")
    return release


def checked_release(
    version: str,
    catalogs: Snapshot,
    *,
    source: str,
    media: MediaFiles,
    composed_against: int | None = None,
    expected: str | None = None,
) -> ContentRelease:
    actual = verify_receipt(version, catalogs, source=source, expected=expected)
    _admit(*validate_rows(catalogs, media=media))
    return ContentRelease(version, actual, catalogs, composed_against, media.payloads)


def verify_receipt(version: str, catalogs: Snapshot, *, source: str, expected: str | None) -> str:
    if not isinstance(version, str) or not version.strip():
        raise ValueError(f"{source}: content release version must be nonempty")
    if not isinstance(catalogs, dict) or (expected is not None and not isinstance(expected, str)):
        raise ValueError(f"{source}: expected a string hash and a catalogs object")
    actual = digest(catalogs)
    if expected is not None and expected != actual:
        raise ValueError(f"{source}: content release hash mismatch: expected {expected}, actual {actual}")
    return actual


def write(release: ContentRelease, path: Path) -> None:
    envelope = {"version": release.version, "hash": release.hash, "catalogs": release.catalogs}
    envelope["media"] = {key: base64.b64encode(data).decode("ascii") for key, data in release.media.items()}
    if release.composed_against is not None:
        envelope["composed_against"] = release.composed_against
    fd, name = mkstemp(dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            output.write(_canonical_json(envelope) + "\n")
        # The migrate image builds as root and seeds as an unprivileged user.
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _metadata(name: str, production: bool, default: str) -> str:
    value = os.environ.get(name, "").strip()
    if production and not value:
        raise ValueError(f"{name} must be set for a production seed")
    return value or default


def selected_release(production: bool) -> tuple[ContentRelease, str]:
    version = _metadata("RELEASE_VERSION", production, "dev")
    operator = _metadata("CONTENT_APPLIED_BY", production, "local")
    artifact = os.environ.get("CONTENT_RELEASE")
    release = read(Path(artifact)) if artifact else build(game_pack_dir(), version)
    return release, operator


PRIVATE_MEDIA_ENV = (
    "MEDIA_S3_BUCKET",
    "MEDIA_S3_ENDPOINT",
    "MEDIA_S3_REGION",
    "MEDIA_S3_ACCESS_KEY_ID",
    "MEDIA_S3_SECRET_ACCESS_KEY",
)


def publish(release: ContentRelease) -> None:
    sources = {
        object_key(catalog, row): f"{catalog}.json: {row['id']}: {row['asset']}"
        for catalog in MEDIA
        for row in release.catalogs[f"{catalog}.json"]
        if row["delivery"] == "remote"
    }
    objects = [
        {"key": key, "source": sources[key], "data": base64.b64encode(data).decode("ascii")}
        for key, data in sorted(release.media.items())
    ]
    result = subprocess.run(
        ["bun", "--no-env-file", str(ROOT / "scripts/publish-media.ts")],
        input=json.dumps(objects),
        text=True,
        check=False,
    )
    if result.returncode:
        raise ValueError("Media publication failed")


async def apply(*, migrate: bool) -> None:
    from seed_content import main as seed

    if not os.environ.get("CONTENT_RELEASE") and not os.environ.get("GAME_PACK_DIR"):
        os.environ["CONTENT_RELEASE"] = "/app/content-release.json"
    selection = selected_release(production=True)
    publish(selection[0])
    for name in PRIVATE_MEDIA_ENV:
        os.environ.pop(name, None)
    if migrate:
        result = subprocess.run(["bun", "--no-env-file", "run", "scripts/migrate.ts"], check=False)
        if result.returncode:
            raise ValueError("Database migration failed")
    await seed(selection=selection)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build")
    builder.add_argument("--out", type=Path, required=True)
    commands.add_parser("plan").add_argument("release", type=Path)
    commands.add_parser("publish").add_argument("release", type=Path)
    commands.add_parser("apply").add_argument("--migrate", action="store_true")
    rollback = commands.add_parser("rollback")
    rollback.add_argument("--to", type=int, required=True)
    rollback.add_argument("--out", type=Path, required=True)
    rollback.add_argument("--successor", action="append", default=[])
    args = parser.parse_args()
    try:
        if args.command == "publish":
            publish(read(args.release))
            return 0
        if args.command == "apply":
            asyncio.run(apply(migrate=args.migrate))
            return 0
        if args.command == "plan":
            from content_plan import plan

            release = read(args.release)
            print(asyncio.run(plan(release)))
            return 0
        pack = game_pack_dir()
        if (pack / "content").resolve() in args.out.resolve().parents:
            raise ValueError("Write the release artifact outside the pack content directory")
        if args.command == "rollback":
            from content_rollback import compose

            release, notices = asyncio.run(compose(args.to, args.out, args.successor))
            write(release, args.out)
            for notice in notices:
                print(notice)
        else:
            write(build(pack, _metadata("RELEASE_VERSION", False, "dev")), args.out)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
