"""Build, verify, and select immutable content release artifacts."""

import argparse
import asyncio
import hashlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from tempfile import mkstemp

from content_check import Snapshot, check_tree, reject_json_constant, validate_rows
from game_pack import game_pack_dir


@dataclass(frozen=True)
class ContentRelease:
    version: str
    hash: str
    catalogs: Snapshot
    composed_against: int | None = None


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
    catalogs, errors, notices = check_tree(pack)
    _admit(errors, notices)
    return ContentRelease(version, digest(catalogs), catalogs)


def read(path: Path) -> ContentRelease:
    envelope = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_json_constant)
    required = {"version", "hash", "catalogs"}
    if not isinstance(envelope, dict) or envelope.keys() - {"composed_against"} != required:
        raise ValueError(f"{path}: expected a content release with version, hash and catalogs")
    version, expected, catalogs = (envelope[key] for key in ("version", "hash", "catalogs"))
    base = envelope.get("composed_against")
    if "composed_against" in envelope and (type(base) is not int or base <= 0):
        raise ValueError(f"{path}: composed_against must be a positive integer release id")
    if not isinstance(expected, str):
        raise ValueError(f"{path}: expected a string hash and a catalogs object")
    return checked_release(version, catalogs, source=str(path), composed_against=base, expected=expected)


def checked_release(
    version: str, catalogs: Snapshot, *, source: str, composed_against: int | None = None, expected: str | None = None
) -> ContentRelease:
    actual = verify_receipt(version, catalogs, source=source, expected=expected)
    _admit(*validate_rows(catalogs))
    return ContentRelease(version, actual, catalogs, composed_against)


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build")
    builder.add_argument("--out", type=Path, required=True)
    commands.add_parser("plan").add_argument("release", type=Path)
    rollback = commands.add_parser("rollback")
    rollback.add_argument("--to", type=int, required=True)
    rollback.add_argument("--out", type=Path, required=True)
    rollback.add_argument("--successor", action="append", default=[])
    args = parser.parse_args()
    try:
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
