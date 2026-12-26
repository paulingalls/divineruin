"""Transactional fight pairs and per-player facts."""

import json
from collections.abc import Iterable
from dataclasses import dataclass

import asyncpg

import play_events
from combat_down import is_truly_dead
from combat_participant import CombatParticipant

_FIGHTER_TYPES = frozenset(("player", "temporary_hollowed"))


@dataclass(frozen=True)
class FightSession:
    session_id: str
    host_id: str


@dataclass(frozen=True)
class FightMember:
    player_id: str
    level: int
    hp: int
    times_downed: int
    died: bool


async def lock_session(
    conn: asyncpg.Connection, lifetime: play_events.SessionLink | None, *, allow_closed: bool = False
) -> FightSession | None:
    if lifetime is None:
        return None
    # Close locks the session before it needs any fighter's player row.
    host = await conn.fetchval(
        "SELECT host_player_id FROM sessions WHERE session_id=$1 AND ended_at IS NULL FOR SHARE",
        lifetime.session_id,
    )
    if host is not None:
        return FightSession(lifetime.session_id, host)
    if allow_closed:
        return None
    raise RuntimeError(f"Fight requires an open session: {lifetime.session_id}")


async def start(
    conn: asyncpg.Connection, ledger: FightSession, combat_id: str, round_number: int, source: dict[str, str]
) -> None:
    await play_events.append_for_session(
        conn,
        ledger.session_id,
        ledger.host_id,
        "fight_start",
        {"combat_id": combat_id, "round": round_number, **source},
    )


def member_facts(participants: Iterable[CombatParticipant]) -> list[FightMember]:
    return [
        FightMember(p.id, p.level, p.hp_current if p.type == "player" else 0, p.times_downed, is_truly_dead(p))
        for p in participants
        if p.type in _FIGHTER_TYPES
    ]


async def _write_members(
    conn: asyncpg.Connection, start_id: int, members: Iterable[FightMember], deaths: set[str] | None = None
) -> None:
    await conn.executemany(
        """
        INSERT INTO fight_members (start_event_id, player_id, level, hp_at_exit, times_downed, died)
        VALUES ($1, $2, $3, $4, $5, $6)
        """,
        [
            (start_id, m.player_id, m.level, m.hp, m.times_downed, m.died if deaths is None else m.player_id in deaths)
            for m in sorted(members, key=lambda m: m.player_id)
        ],
    )


async def _find_start(conn: asyncpg.Connection, session_id: str, combat_id: str) -> asyncpg.Record:
    row = await conn.fetchrow(
        "SELECT id, player_id, data FROM play_events WHERE kind='fight_start' AND session_id=$1 AND data->>'combat_id'=$2",
        session_id,
        combat_id,
    )
    if row is None:
        raise RuntimeError(f"Missing fight start for {combat_id} in session {session_id}")
    return row


async def depart(conn: asyncpg.Connection, session_id: str, combat_id: str, participant: CombatParticipant) -> None:
    row = await _find_start(conn, session_id, combat_id)
    await _write_members(conn, row["id"], member_facts([participant]))


async def _finish(
    conn: asyncpg.Connection,
    session_id: str,
    row: asyncpg.Record,
    round_number: int,
    outcome: str,
    members: Iterable[FightMember],
    deaths: set[str] | None = None,
) -> None:
    data = json.loads(row["data"])
    rounds = round_number - data.pop("round") + 1
    await play_events.append_for_session(
        conn, session_id, row["player_id"], "fight_end", {**data, "outcome": outcome, "rounds": rounds}
    )
    await _write_members(conn, row["id"], members, deaths)


async def end(
    conn: asyncpg.Connection,
    session_id: str,
    combat_id: str,
    round_number: int,
    outcome: str,
    members: list[FightMember],
    deaths: set[str],
) -> None:
    row = await _find_start(conn, session_id, combat_id)
    await _finish(conn, session_id, row, round_number, outcome, members, deaths)


async def _read_image(conn: asyncpg.Connection, combat_id: str, *, lock: bool = False) -> dict:
    # The worker may have a different catalog release from the fight's job.
    query = "SELECT data FROM combat_instances WHERE combat_id=$1"
    if lock:
        query += " FOR UPDATE"
    raw = await conn.fetchval(query, combat_id)
    if raw is None:
        raise RuntimeError(f"Missing combat image for open fight {combat_id}")
    return json.loads(raw)


async def interrupt(conn: asyncpg.Connection, session_id: str) -> None:
    starts = await conn.fetch(
        """
        SELECT start.id, start.player_id, start.data, start.data->>'combat_id' AS combat_id
        FROM play_events AS start
        WHERE start.session_id=$1 AND start.kind='fight_start'
            AND NOT EXISTS (
                SELECT 1 FROM play_events AS ending
                WHERE ending.kind='fight_end' AND ending.data->>'combat_id'=start.data->>'combat_id'
            )
        ORDER BY start.id
        """,
        session_id,
    )
    for row in starts:
        combat_id = row["combat_id"]
        image = await _read_image(conn, combat_id)
        player_ids = [p["id"] for p in image["participants"] if p["type"] in _FIGHTER_TYPES]
        players = await conn.fetch(
            "SELECT player_id FROM players WHERE player_id=ANY($1::text[]) ORDER BY player_id FOR KEY SHARE",
            player_ids,
        )
        present = {player["player_id"] for player in players}
        image = await _read_image(conn, combat_id, lock=True)
        members = member_facts(CombatParticipant(**p) for p in image["participants"] if p["id"] in present)
        await _finish(conn, session_id, row, image["round_number"], "unfinished", members)
        await conn.execute("DELETE FROM combat_instances WHERE combat_id=$1", combat_id)
