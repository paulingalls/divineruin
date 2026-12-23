"""Resolve authored references to bundled audio and location pictures."""

from collections.abc import Callable

from world_content_references import admit_reference


def media_references(indexes: dict, report: Callable[[str, str, str, str], None]) -> None:
    for identity in indexes["location_art"] or {}:
        admit_reference(
            indexes,
            report,
            "location_art",
            identity,
            "/id",
            identity,
            "locations",
            "location",
            allow_retired=True,
        )

    manifest = indexes["audio_manifest"]
    if manifest is None:
        return
    textures = {
        identity for identity, row in manifest.items() if row["kind"] == "texture" and row["status"] == "bundled"
    }
    sfx = {identity for identity, row in manifest.items() if row["kind"] == "sfx" and row["status"] == "bundled"}
    for identity, row in manifest.items():
        for index, texture in enumerate(row.get("textures", [])):
            target = texture["texture_id"]
            field = f"/textures/{index}"
            if target not in textures:
                report(
                    "audio_manifest",
                    identity,
                    f"{field}/texture_id",
                    f"unknown bundled texture {target!r}",
                )
            if texture["max_interval"] < texture["min_interval"]:
                report(
                    "audio_manifest",
                    identity,
                    f"{field}/max_interval",
                    "must be at least min_interval",
                )

    alias_sources = sfx | textures
    for catalog in ("combat_sounds", "action_sounds"):
        for identity, row in (indexes[catalog] or {}).items():
            target = row["asset"]
            if target not in alias_sources:
                report(
                    catalog,
                    identity,
                    "/asset",
                    f"unknown bundled sfx or texture {target!r}",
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
