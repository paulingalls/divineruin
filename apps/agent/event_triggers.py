"""Settle one authored moment on the caller's transaction."""

from dataclasses import dataclass, field

import asyncpg

import db_activity_queries
import db_content_queries
import db_queries
import event_rows
import event_types as E
import scene_events
import scene_state
from asset_utils import compute_item_image_url
from authored_item_grant import grant_authored_item
from db_exit_queries import load_exit_facts
from event_bus import SpeechPayload
from exit_policy import exit_allowed
from inventory_refresh import inventory_payload
from quest_stage_updates import record_primary_stage, start_event_quest
from session_data import SessionData
from tool_support import build_item_acquired_payload
from world_effects import PendingOpenings, apply_world_effects


@dataclass
class PendingEvents:
    residue: dict[str, str] = field(default_factory=dict)
    cues: list[dict] = field(default_factory=list)
    events: list[tuple[str, dict]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    item_recipients: list[tuple[str, str]] = field(default_factory=list)
    started_quests: set[str] = field(default_factory=set)

    def response(self) -> dict:
        if not self.cues:
            return {}
        return {"authored_events": {"instruction": "Speak these cues once to the party.", "cues": self.cues}}

    def speech(self) -> str:
        text = " ".join(
            line
            for cue in self.cues
            for line in (
                cue["description"],
                *cue.get("key_beats", []),
                *cue.get("openings", []),
                *(f"{quest['quest_name']}. {quest['objective']}" for quest in cue["quests_started"]),
            )
        )

        return f"Speak this cue once. {text}" if text else ""

    def record_progress(self, session: SessionData) -> None:
        for note in self.notes:
            session.record_event(note)
        record_started_quests(session, self.response())
        for pid, name in self.item_recipients:
            session.record_item_found(pid, name)


def record_started_quests(session: SessionData, response: dict) -> None:
    """Credit each member whose quest an authored event started, for their session recap."""
    for cue in response.get("authored_events", {}).get("cues", ()):
        for quest in cue["quests_started"]:
            quest_id, members = quest["quest_id"], quest["members"]
            if session.primary_player_id in members:
                record_primary_stage(session, quest_id, quest["quest_name"], 0, quest["objective"])
            for pid in members:
                session.record_player_metric(pid, "quest_progress", quest_id)


async def _claim(conn: asyncpg.Connection, event_id: str, player_id: str | None) -> bool:
    return bool(
        await conn.fetchval(
            "INSERT INTO public.event_occurrences (event_id, player_id) VALUES ($1, $2) "
            "ON CONFLICT DO NOTHING RETURNING event_id",
            event_id,
            player_id,
        )
    )


async def _claim_party(
    conn: asyncpg.Connection, event_id: str, primary: str, guests: tuple[str, ...]
) -> tuple[str, ...]:
    if not await _claim(conn, event_id, primary):
        return ()
    recipients = [primary]
    for pid in guests:
        if await _claim(conn, event_id, pid):
            recipients.append(pid)
    return tuple(recipients)


async def settle(
    session: SessionData,
    moment: str,
    location_id: str,
    pending: PendingEvents,
    *,
    conn: asyncpg.Connection,
    encounter_id: str | None = None,
    combat_outcome: str | None = None,
    combat_cleared: bool = False,
    quest_events: list[tuple[str, dict]] | None = None,
    content=db_content_queries,
    queries=db_queries,
) -> None:
    rows = event_rows.candidates(moment, location_id, encounter_id)
    if not rows:
        return
    primary = session.primary_player_id
    present = set(session.present_member_ids)
    if primary not in present and moment in {"place_entered", "quest_stage_changed"}:
        rows = [row for row in rows if not row["once"] or row["scope"] != "per_player"]
        if not rows:
            return
    guests = tuple(sorted(present - {primary}))
    roster = (primary, *guests)
    facts = await load_exit_facts(
        roster, [condition for row in rows if (condition := row["trigger"].get("condition")) is not None], conn=conn
    )
    matching = [row for row in rows if exit_allowed(row["trigger"].get("condition"), facts, primary_id=primary)]
    if not matching:
        return
    await scene_state.lock(roster, queries=queries, conn=conn)
    for row in matching:
        if row["type"] == "god_whisper":
            if quest_events is not None:
                await _settle_whisper(row, primary, quest_events, pending, conn=conn)
            continue
        scene = row.get("scene")
        if not row["once"]:
            await scene_events.transition(
                row,
                row["scene"],
                moment,
                session,
                roster,
                conn=conn,
                combat_outcome=combat_outcome,
                combat_cleared=combat_cleared,
            )
            continue
        if scene is not None and row.get("scene_action"):
            await _settle_scene_cue(row, scene, session, pending, roster, conn=conn, content=content, queries=queries)
            continue
        if row["scope"] == "per_world":
            recipients = roster if await _claim(conn, row["id"], None) else ()
        else:
            recipients = await _claim_party(conn, row["id"], primary, guests)
        if not recipients:
            continue
        if scene is not None:
            pending.residue[event_rows.scene_key(scene["id"])] = scene["residue"]
            continue
        await _apply(row, session, pending, recipients, primary, conn=conn, content=content, queries=queries)


async def _settle_scene_cue(
    row: dict,
    scene: dict,
    session: SessionData,
    pending: PendingEvents,
    roster: tuple[str, ...],
    *,
    conn: asyncpg.Connection,
    content,
    queries,
) -> None:
    primary, *guests = roster
    begin = row["scene_action"] == "begin"
    states = await scene_events.cue_recipients(scene["id"], roster, begin=begin, conn=conn)
    if primary not in states:
        return
    recipients = await _claim_party(conn, row["id"], primary, tuple(pid for pid in guests if pid in states))
    if not recipients:
        return
    for pid in recipients:
        await scene_state.transition(
            pid, scene["id"], states[pid], outcome="begun" if begin else "finished", close=not begin, conn=conn
        )
    line = scene["instructions"] if begin else scene["aftermath"]
    await _apply(
        {**row, "description": line}, session, pending, recipients, primary, conn=conn, content=content, queries=queries
    )


async def _settle_whisper(
    row: dict,
    primary: str,
    quest_events: list[tuple[str, dict]],
    pending: PendingEvents,
    *,
    conn: asyncpg.Connection,
) -> None:
    quest_id = row["trigger"]["condition"]["quest_completed"]
    if not any(
        kind == E.QUEST_UPDATED
        and payload["quest_id"] == quest_id
        and payload["members"].get(primary, {}).get("completed")
        for kind, payload in quest_events
    ):
        return
    favor = await db_activity_queries.get_divine_favor(primary, conn=conn)
    if not favor or favor["patron"] == "none" or not await _claim(conn, row["id"], primary):
        return
    pending.events.append(
        (
            E.WORLD_EVENT,
            SpeechPayload(
                {"event_id": "god_whisper:player_patron"},
                whisper=(favor["patron"], row["dm_instructions"]["mood"], row["description"]),
            ),
        )
    )
    for index, (kind, payload) in enumerate(quest_events):
        if kind == E.DIVINE_FAVOR_CHANGED and payload["player_id"] == primary:
            quest_events[index] = (kind, SpeechPayload(payload, replaces_default=True))


async def _apply(row, session, pending, recipients, primary, *, conn, content, queries) -> None:
    openings = PendingOpenings()
    started = []
    grants = []

    async def start(quest_id: str) -> None:
        summary = await start_event_quest(
            session, quest_id, recipients, pending.events, conn=conn, content=content, queries=queries
        )
        if summary is not None:
            started.append(summary)
            pending.started_quests.add(quest_id)

    async def grant(item_id: str) -> None:
        grants.extend(await _grant_item(row["id"], item_id, recipients, pending, conn=conn, content=content))

    await apply_world_effects(
        row["world_effects"],
        session,
        pending.events,
        conn,
        content=content,
        party_ids=recipients,
        actor_id=primary,
        pending_notes=pending.notes,
        pending_openings=openings,
        start_quest=start,
        grant_item=grant,
    )
    pending.cues.append(
        {
            "description": row["description"],
            **{
                key: row.get("dm_instructions", {})[key]
                for key in ("mood", "pacing", "key_beats", "sound_effects")
                if key in row.get("dm_instructions", {})
            },
            "openings": list(openings.lines.values()),
            "quests_started": started,
            **({"items_granted": grants} if grants else {}),
            **({} if row["scope"] == "per_world" else {"recipients": list(recipients)}),
        }
    )


async def _grant_item(event_id, item_id, recipients, pending, *, conn, content) -> list[dict]:
    item, name = await grant_authored_item(item_id, 1, recipients, conn=conn, content=content, require_item=True)
    assert item is not None
    for pid in recipients:
        pending.events.append(
            (
                E.ITEM_ACQUIRED,
                build_item_acquired_payload(
                    item,
                    item_id=item_id,
                    image_url=compute_item_image_url(item),
                    quantity=1,
                    source=event_id,
                    player_id=pid,
                ),
            )
        )
        pending.events.append((E.INVENTORY_UPDATED, await inventory_payload(pid, conn=conn)))
        pending.item_recipients.append((pid, name))
    return [{"item_id": item_id, "item_name": name, "recipients": list(recipients)}]
