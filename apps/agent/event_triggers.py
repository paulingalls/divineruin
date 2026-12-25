"""Settle one authored moment on the caller's transaction."""

from dataclasses import dataclass, field

import asyncpg

import db_content_queries
import db_queries
import event_rows
import scene_events
import scene_state
from db_exit_queries import load_exit_facts
from exit_policy import exit_allowed
from session_data import SessionData
from world_effects import PendingOpenings, apply_world_effects


@dataclass
class PendingEvents:
    residue: dict[str, str] = field(default_factory=dict)
    cues: list[dict] = field(default_factory=list)
    events: list[tuple[str, dict]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    started_quests: set[str] = field(default_factory=set)

    def response(self) -> dict:
        if not self.cues:
            return {}
        return {"authored_events": {"instruction": "Speak these cues once to the party.", "cues": self.cues}}

    def speech(self) -> str:
        return " ".join(
            line
            for cue in self.cues
            for line in (
                cue["description"],
                *cue.get("key_beats", []),
                *cue.get("openings", []),
                *(f"{quest['quest_name']}. {quest['objective']}" for quest in cue["quests_started"]),
            )
        )

    def record_progress(self, session: SessionData) -> None:
        for note in self.notes:
            session.record_event(note)
        record_started_quests(session, self.response())


def record_started_quests(session: SessionData, response: dict) -> None:
    """Credit each member whose quest an authored event started, for their session recap."""
    for cue in response.get("authored_events", {}).get("cues", ()):
        for quest in cue["quests_started"]:
            quest_id, members = quest["quest_id"], quest["members"]
            if session.primary_player_id in members and quest_id not in session.session_quests_progressed:
                session.session_quests_progressed.append(quest_id)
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
    content=db_content_queries,
    queries=db_queries,
) -> None:
    rows = event_rows.candidates(moment, location_id, encounter_id)
    if not rows:
        return
    primary = session.primary_player_id
    guests = tuple(sorted(set(session.present_member_ids) - {primary}))
    roster = (primary, *guests)
    facts = await load_exit_facts(
        roster, [condition for row in rows if (condition := row["trigger"].get("condition")) is not None], conn=conn
    )
    matching = [row for row in rows if exit_allowed(row["trigger"].get("condition"), facts, primary_id=primary)]
    if not matching:
        return
    await scene_state.lock(roster, queries=queries, conn=conn)
    for row in matching:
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
        shared = row["scope"] == "per_world"
        if not await _claim(conn, row["id"], None if shared else primary):
            continue
        recipients = list(roster if shared else (primary,))
        if not shared:
            for pid in guests:
                if await _claim(conn, row["id"], pid):
                    recipients.append(pid)
        if scene is not None:
            pending.residue[event_rows.scene_key(scene["id"])] = scene["residue"]
            continue
        await _apply(row, session, pending, tuple(recipients), primary, conn=conn, content=content, queries=queries)


async def _apply(row, session, pending, recipients, primary, *, conn, content, queries) -> None:
    from quest_stage_updates import start_event_quest

    openings = PendingOpenings()
    started = []

    async def start(quest_id: str) -> None:
        summary = await start_event_quest(
            session, quest_id, recipients, pending.events, conn=conn, content=content, queries=queries
        )
        if summary is not None:
            started.append(summary)
            pending.started_quests.add(quest_id)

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
    )
    pending.cues.append(
        {
            "description": row["description"],
            **{
                key: row["dm_instructions"][key]
                for key in ("mood", "pacing", "key_beats", "sound_effects")
                if key in row["dm_instructions"]
            },
            "openings": list(openings.lines.values()),
            "quests_started": started,
            **({} if row["scope"] == "per_world" else {"recipients": list(recipients)}),
        }
    )
