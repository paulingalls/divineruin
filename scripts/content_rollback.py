"""Compose an operator rollback from checked release receipts and live holdings."""

import json
import os
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

import asyncpg
from content_check import Snapshot, validate_rows
from content_release import ContentRelease, checked_release, verify_receipt
from content_world_rows import WORLD_SCHEMAS
from game_pack import ROOT, game_pack_dir
from media_rows import MEDIA, MediaFiles, asset_path, byte_facts, object_key
from world_content_references import RETIRABLE_CATALOGS, RequiredRow

from content_retirement import is_retired
from quest_stage_reseed import describe_quest_stage_edit, live_quest_refusals, passed_stage_edits
from release_pin import latest_content_release

RowKey = tuple[str, str]
MEDIA_CATALOGS = frozenset(f"{catalog}.json" for catalog in MEDIA)


async def stored_release(conn: asyncpg.Connection, release_id: int) -> ContentRelease:
    source = f"content release {release_id}"
    row = await conn.fetchrow("SELECT version, hash, catalogs FROM public.content_releases WHERE id=$1", release_id)
    if row is None:
        raise ValueError(f"{source}: receipt does not exist")
    if row["catalogs"] is None:
        raise ValueError(f"{source}: no stored catalogs")
    catalogs = json.loads(row["catalogs"])
    verify_receipt(row["version"], catalogs, source=source, expected=row["hash"])
    return ContentRelease(row["version"], row["hash"], catalogs)


def successor_mappings(entries: list[str]) -> dict[str, str]:
    mappings = {}
    for entry in entries:
        source, separator, target = entry.partition("=")
        if not separator or not source or not target or "=" in target:
            raise ValueError(f"Invalid --successor {entry!r}. Use new_place=old_place.")
        if source in mappings:
            raise ValueError(f"Duplicate --successor for {source}")
        mappings[source] = target
    return mappings


async def protected_quests(conn: asyncpg.Connection, old: Snapshot, current: Snapshot) -> dict[str, list[str]]:
    current_quests = {row["id"]: row for row in current["quests.json"]}
    candidates = {
        row["id"]: row for row in old["quests.json"] if row["id"] in current_quests and row != current_quests[row["id"]]
    }
    reasons: dict[str, list[str]] = defaultdict(list)
    for edit in await passed_stage_edits(conn, candidates):
        if edit.refused:
            reasons[edit.quest_id].append(describe_quest_stage_edit(edit))
    for quest_id, quest in candidates.items():
        if refusals := await live_quest_refusals(conn, {quest_id: quest}):
            reasons[quest_id].extend(refusals)
    return reasons


def upgrade_receipt(old: Snapshot, current: Snapshot) -> Snapshot:
    catalogs = current | old
    for filename in MEDIA_CATALOGS:
        previous = {row["id"]: row for row in old.get(filename, []) if row.get("delivery") == "remote"}
        rows = []
        for row in current.get(filename, []):
            target = previous.pop(row["id"], row)
            rows.append(target if row.get("delivery") == "remote" else row)
        catalogs[filename] = [*rows, *previous.values()]

    by_id = {row["id"]: row for row in current["locations.json"]}
    catalogs["locations.json"] = [
        {
            **{
                field: by_id.get(row["id"], {})[field]
                for field in ("ambient_sounds", "ambient_sounds_night")
                if field not in row and field in by_id.get(row["id"], {})
            },
            **row,
        }
        for row in old["locations.json"]
    ]
    return catalogs


def retained_remote(pack: Path, catalog: str, row: dict) -> bytes:
    local = asset_path(ROOT, pack, catalog, row)
    if local.is_file():
        data = local.read_bytes()
        if byte_facts(data) == {"sha256": row["sha256"], "size_bytes": row["size_bytes"]}:
            return data
    base = os.environ.get("MEDIA_BASE_URL", "").rstrip("/")
    url = urlsplit(base)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ValueError(f"{row['asset']!r}: set MEDIA_BASE_URL to retrieve retained media")
    key = object_key(catalog, row)
    with urlopen(f"{base}/{key}", timeout=30) as reply:
        return reply.read(row["size_bytes"] + 1)


class RollbackCatalogs:
    def __init__(self, old: Snapshot, current: Snapshot, quests: dict[str, list[str]]) -> None:
        self.catalogs = upgrade_receipt(old, current)
        self.added: set[RowKey] = set()
        self.pending_retirement: set[RowKey] = set()
        self.reasons: dict[RowKey, str] = {}
        self.positions: dict[RowKey, int] = {}
        self.current: dict[RowKey, dict] = {}
        old_locations = self.catalogs["locations.json"]
        # Validation needs a well-formed mark while deciding which places can retire.
        # The real successor is admitted only after that decision.
        trial_successor = next((row["id"] for row in old_locations if not is_retired(row)), old_locations[0]["id"])
        for filename, (_, identity) in WORLD_SCHEMAS.items():
            if identity is None or filename in MEDIA_CATALOGS:
                continue
            kind = filename.removesuffix(".json")
            current_rows = {row[identity]: row for row in current.get(filename, [])}
            self.current.update({(kind, row_id): row for row_id, row in current_rows.items()})
            old_rows = {row[identity]: row for row in self.catalogs.get(filename, [])}
            rows = self.catalogs[filename] = []
            for row_id, row in old_rows.items():
                key = (kind, row_id)
                if kind == "quests" and row_id in quests:
                    row = current_rows[row_id]
                    self.reasons[key] = "; ".join(quests[row_id])
                self.positions[key] = len(rows)
                rows.append(row)
            for row_id, row in current_rows.items():
                if row_id in old_rows:
                    continue
                key = (kind, row_id)
                self.added.add(key)
                if kind in RETIRABLE_CATALOGS and not is_retired(row):
                    self.pending_retirement.add(key)
                    mark = {"successor": trial_successor} if kind == "locations" else {}
                    row = {**row, "retired": mark}
                self.positions[key] = len(rows)
                rows.append(row)

    def row(self, key: RowKey) -> dict:
        return self.catalogs[f"{key[0]}.json"][self.positions[key]]

    def replace(self, key: RowKey, row: dict) -> None:
        self.catalogs[f"{key[0]}.json"][self.positions[key]] = row

    def retain_dependencies(self) -> None:
        while True:
            requirements: list[RequiredRow] = []
            validate_rows(self.catalogs, check_assets=False, requirements=requirements)
            changed = False
            for requirement in requirements:
                target = requirement.target
                if requirement.return_exit:
                    if (
                        requirement.source not in self.added
                        or is_retired(self.row(requirement.source))
                        or target in self.added
                        or target not in self.current
                        or self.row(target) == self.current[target]
                    ):
                        continue
                    reason = "needs its return exit"
                else:
                    if target not in self.pending_retirement:
                        continue
                    self.pending_retirement.remove(target)
                    reason = "needs it live"
                self.replace(target, self.current[target])
                source_kind, source_id = requirement.source
                self.reasons[target] = f"{source_kind}/{source_id} {reason}"
                changed = True
            if not changed:
                return

    async def set_successors(self, conn: asyncpg.Connection, mappings: dict[str, str]) -> list[str]:
        added_places = {row_id for kind, row_id in self.added if kind == "locations"}
        if unknown := mappings.keys() - added_places:
            raise ValueError(f"--successor source is not an added location: {', '.join(sorted(unknown))}")

        missing = sorted(
            row_id for kind, row_id in self.pending_retirement if kind == "locations" and row_id not in mappings
        )
        if missing:
            counts = dict(
                await conn.fetch(
                    """
                SELECT data->>'location_id', count(*) FROM public.players
                WHERE data->>'location_id' = ANY($1::text[]) GROUP BY 1
                """,
                    missing,
                )
            )
            places = []
            for row_id in missing:
                count = counts.get(row_id, 0)
                players = "player" if count == 1 else "players"
                places.append(f"{row_id} ({count} {players})")
            raise ValueError(f"Missing --successor for {', '.join(places)}")

        notices = []
        for source, target in mappings.items():
            target_key = ("locations", target)
            if target_key not in self.positions or is_retired(self.row(target_key)):
                raise ValueError(f"--successor {source}={target}: target is not live in the composed release")
            key = ("locations", source)
            row = self.row(key)
            if is_retired(row):
                self.replace(key, {**row, "retired": {"successor": target}})
            else:
                notices.append(f"Successor for locations/{source} is not needed because the location stays live.")
        return notices

    def describe_retained_rows(self) -> list[str]:
        kept = []
        for key in sorted(self.added | self.reasons.keys()):
            kind, row_id = key
            if reason := self.reasons.get(key):
                kept.append(f"Kept {kind}/{row_id} at the current version because {reason}.")
            elif is_retired(self.row(key)):
                kept.append(f"Kept {kind}/{row_id} retired for existing holders.")
            else:
                kept.append(f"Kept {kind}/{row_id} because the catalog does not support retirement.")
        return kept


async def compose(target: int, output: Path, successors: list[str]) -> tuple[ContentRelease, list[str]]:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise ValueError("DATABASE_URL must be set to compose a rollback")
    mappings = successor_mappings(successors)
    conn = await asyncpg.connect(database_url)
    try:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            old = await stored_release(conn, target)
            newest = await latest_content_release(conn)
            if newest is None:
                raise ValueError("No current content release")
            current = await stored_release(conn, newest)
            quests = await protected_quests(conn, old.catalogs, current.catalogs)
            candidate = RollbackCatalogs(old.catalogs, current.catalogs, quests)
            candidate.retain_dependencies()
            notices = await candidate.set_successors(conn, mappings)
    finally:
        await conn.close()
    pack = game_pack_dir()
    release = checked_release(
        old.version + "+rollback",
        candidate.catalogs,
        source=str(output),
        composed_against=newest,
        media=MediaFiles(pack, lambda catalog, row: retained_remote(pack, catalog, row)),
    )
    return release, [*candidate.describe_retained_rows(), *notices]
