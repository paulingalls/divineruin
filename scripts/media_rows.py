"""Check and refresh facts about release media files."""

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile

from game_pack import ROOT, game_pack_dir, pack_file

MEDIA = {
    "audio_manifest": (Path("apps/mobile/assets/sounds"), ".mp3"),
    "location_art": (Path("apps/mobile/assets/images/locations"), ".png"),
}


def asset_location(root: Path, pack: Path, catalog: str, row: dict) -> tuple[Path, Path]:
    directory, extension = MEDIA[catalog]
    if row["delivery"] == "remote":
        root = pack
        directory = Path("media") / directory.relative_to("apps/mobile/assets")
        if catalog == "audio_manifest":
            directory /= {"soundscape": "soundscapes", "music": "music"}.get(row["kind"], "")
    path = Path(row["asset"])
    if ".." in path.parts or not path.is_relative_to(directory) or path.suffix != extension:
        raise ValueError(f"expected a {extension} path under {directory}: {row['asset']!r}")
    root = root.resolve()
    return root / directory, root / path


def asset_path(root: Path, pack: Path, catalog: str, row: dict) -> Path:
    directory, path = asset_location(root, pack, catalog, row)
    target = path.resolve()
    if not target.is_relative_to(directory):
        raise ValueError(f"asset escapes {directory}: {row['asset']!r}")
    return target


def object_key(catalog: str, row: dict) -> str:
    return row["sha256"] + MEDIA[catalog][1]


def byte_facts(data: bytes) -> dict[str, str | int]:
    return {"sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data)}


@dataclass
class MediaFiles:
    pack: Path
    remote: Callable[[str, dict], bytes] | None = None
    payloads: dict[str, bytes] = field(default_factory=dict)


def validate_media(
    root: Path, indexes: dict, report: Callable[[str, str, str, str], None], files: MediaFiles
) -> set[str]:
    unplayable: set[str] = set()
    for catalog in MEDIA:
        seen: dict[Path, str] = {}
        for identity, row in (indexes[catalog] or {}).items():
            asset = row["asset"]
            remote = row["delivery"] == "remote"
            try:
                if remote and files.remote is not None:
                    asset_location(root, files.pack, catalog, row)
                    data = files.remote(catalog, row)
                else:
                    target = asset_path(root, files.pack, catalog, row)
                    if target in seen:
                        report(catalog, identity, "/asset", f"{row['delivery']} asset already used by {seen[target]!r}")
                    seen[target] = identity
                    data = target.read_bytes()
            except (OSError, ValueError) as error:
                if catalog == "audio_manifest":
                    unplayable.add(identity)
                message = (
                    f"cannot read {row['delivery']} asset {asset!r}: {error}"
                    if isinstance(error, OSError)
                    else str(error)
                )
                report(catalog, identity, "/asset", message)
                continue
            facts = byte_facts(data)
            for name, actual in facts.items():
                if row[name] != actual:
                    report(catalog, identity, f"/{name}", f"expected {actual} for {asset!r}, got {row[name]}")
            if remote:
                files.payloads[object_key(catalog, row)] = data
    return unplayable


def duration_ms(path: Path) -> int:
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        raise ValueError(f"ffprobe failed for {path}: {probe.stderr.strip()}")
    milliseconds = round(float(probe.stdout) * 1000)
    if milliseconds <= 0:
        raise ValueError(f"ffprobe returned no positive duration for {path}")
    return milliseconds


def refresh() -> None:
    updates: dict[Path, list[dict]] = {}
    for catalog in MEDIA:
        path = pack_file(f"{catalog}.json")
        rows = json.loads(path.read_text())
        changed = False
        for row in rows:
            try:
                target = asset_path(ROOT, game_pack_dir(), catalog, row)
                facts = byte_facts(target.read_bytes())
                if any(row.get(field) != value for field, value in facts.items()) or (
                    catalog == "audio_manifest" and "duration_ms" not in row
                ):
                    if catalog == "audio_manifest":
                        facts["duration_ms"] = duration_ms(target)
                        if "sha256" in row and row["sha256"] != facts["sha256"]:
                            print(
                                f"{path.name}: {row['id']}: file changed; verify that generation and provenance "
                                "describe the new take.",
                                file=sys.stderr,
                            )
                    row.update(facts)
                    changed = True
            except (OSError, ValueError, OverflowError) as error:
                raise ValueError(f"{path.name}: {row['id']}: {error}") from error
        if changed:
            updates[path] = rows
    for path, rows in updates.items():
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as output:
            temporary = Path(output.name)
            try:
                output.write(json.dumps(rows, indent=2, ensure_ascii=False) + "\n")
                output.close()
                temporary.chmod(path.stat().st_mode & 0o777)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["refresh"])
    parser.parse_args()
    try:
        refresh()
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
