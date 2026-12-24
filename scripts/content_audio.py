"""Resolve authored references to bundled audio and location pictures."""

from collections.abc import Callable
from decimal import Decimal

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
    bundled = {identity: row["kind"] for identity, row in manifest.items() if row["delivery"] == "bundled"}
    textures = {identity for identity, kind in bundled.items() if kind == "texture"}
    sfx = {identity for identity, kind in bundled.items() if kind == "sfx"}
    for identity, row in manifest.items():
        if row["delivery"] == "remote" and row["kind"] in ("sfx", "texture"):
            report("audio_manifest", identity, "/delivery", f"{row['kind']} must be bundled")
        if "bed" in row and bundled.get(row["bed"]) != "soundscape":
            report("audio_manifest", identity, "/bed", f"unknown bundled soundscape {row['bed']!r}")
        mixing = row.get("mixing")
        if mixing is not None:
            dropout = mixing.get("dropout")
            if dropout is not None and dropout["length_ms"] >= dropout["interval_ms"]:
                report(
                    "audio_manifest",
                    identity,
                    "/mixing/dropout/length_ms",
                    "must be less than interval_ms",
                )
            if "duck" in mixing:
                gain = Decimal(str(mixing.get("level", 1))) * Decimal(str(mixing["duck"]))
                if gain > Decimal("0.60"):
                    report(
                        "audio_manifest",
                        identity,
                        "/mixing/duck",
                        "gain under speech must be at most 0.60",
                    )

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
    unplayable: set[str],
    error: Callable[[str, str], None],
) -> None:
    if manifest is None:
        return
    for field in ("ambient_sounds", "ambient_sounds_night"):
        if field not in location:
            error(field, "required ambience is missing")
            continue
        sound = location[field]
        entry = manifest.get(sound)
        if entry is None or entry.get("kind") != "soundscape":
            error(field, f"unknown soundscape in audio manifest {sound!r}")
        elif sound in unplayable:
            error(field, f"cannot play soundscape {sound!r}")
