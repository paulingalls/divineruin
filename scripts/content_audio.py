"""Validate the mobile audio inventory and resolve authored sound references."""

from collections.abc import Callable
from pathlib import Path

SOUND_ROOT = Path("apps/mobile/assets/sounds")
AUDIO_CATALOGS = ("audio_manifest", "action_sounds", "combat_sounds")


def validate_audio(
    root: Path,
    manifest: dict | None,
    catalogs: dict,
    error: Callable[[str, str, str, str], None],
) -> None:
    if manifest is None:
        return
    for sound_id, row in manifest.items():

        def report(field: str, message: str, sound_id: str = sound_id) -> None:
            error("audio_manifest", sound_id, field, message)

        if row.get("kind") not in ("soundscape", "music", "sfx"):
            report("kind", "expected soundscape, music or sfx")
        status = row.get("status")
        asset = row.get("asset")
        if status == "owed":
            if "asset" in row:
                report("asset", "owed sound must omit its asset")
        elif status == "bundled":
            if not isinstance(asset, str) or not asset:
                report("asset", "bundled sound requires an asset path")
            else:
                path = Path(asset)
                target = (root / path).resolve()
                if (
                    path.is_absolute()
                    or not path.is_relative_to(SOUND_ROOT)
                    or not target.is_relative_to(root / SOUND_ROOT)
                ):
                    report("asset", f"expected a path under {SOUND_ROOT}: {asset!r}")
                elif not target.is_file():
                    report("asset", f"missing bundled asset {asset!r}")
        else:
            report("status", "expected bundled or owed")
    for catalog, rows in catalogs.items():
        for alias, row in rows.items():
            asset = row.get("asset")
            target = manifest.get(asset) if isinstance(asset, str) else None
            if target is None or target.get("kind") != "sfx" or target.get("status") != "bundled":
                error(
                    catalog,
                    alias,
                    "asset",
                    f"unknown bundled sfx in audio manifest {asset!r}",
                )


def check_ambience(
    manifest: dict | None,
    location: dict,
    error: Callable[[str, str], None],
    notice: Callable[[str, str], None],
) -> None:
    if manifest is None:
        return
    for field in ("ambient_sounds", "ambient_sounds_night"):
        sound = location.get(field)
        if sound is None:
            continue
        entry = manifest.get(sound) if isinstance(sound, str) else None
        if entry is None or entry.get("kind") != "soundscape":
            error(field, f"unknown soundscape in audio manifest {sound!r}")
        elif entry.get("status") == "owed":
            notice(field, f"owed ambience {sound!r}")
