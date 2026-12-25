"""Durable scene outcomes and the last report on a player's own record."""

from collections.abc import Sequence
from dataclasses import dataclass
from types import ModuleType

from asyncpg import Connection, Pool

import db
from player_rows import lock_players


@dataclass(frozen=True)
class SceneState:
    outcome: str | None = None
    reported: str | None = None
    closed: bool = False

    def admits(self, *, untouched: bool) -> bool:
        return not self.closed and (not untouched or self.outcome is None)


async def read(player_id: str, scene_id: str, *, conn: Connection) -> SceneState:
    row = await conn.fetchrow(
        "SELECT outcome, reported, closed FROM public.scene_state WHERE player_id=$1 AND scene_id=$2",
        player_id,
        scene_id,
    )
    return SceneState(**dict(row)) if row else SceneState()


async def lock(player_ids: Sequence[str], *, queries: ModuleType, conn: Connection) -> None:
    # Player rows serialize transitions even before a scene record exists.
    await lock_players(sorted(player_ids), queries=queries, conn=conn)


async def transition(
    player_id: str, scene_id: str, state: SceneState, *, outcome: str | None, close: bool, conn: Connection
) -> None:
    await conn.execute(
        "INSERT INTO public.scene_state (player_id,scene_id,outcome,closed) VALUES ($1,$2,$3,$4) "
        "ON CONFLICT (player_id,scene_id) DO UPDATE SET outcome=excluded.outcome, closed=excluded.closed",
        player_id,
        scene_id,
        outcome if outcome is not None else state.outcome,
        close,
    )


async def report(player_id: str, scene_id: str, outcome: str, *, conn: Connection) -> None:
    await conn.execute(
        "UPDATE public.scene_state SET reported=$3 WHERE player_id=$1 AND scene_id=$2",
        player_id,
        scene_id,
        outcome,
    )


async def guided_progress(player_id: str, *, closed: bool, conn: Connection) -> list[tuple[str, str]]:
    rows = await conn.fetch(
        "SELECT state.scene_id, state.outcome FROM public.scene_state AS state "
        "JOIN scenes ON scenes.id=state.scene_id AND scenes.data ? 'guided' "
        "WHERE state.player_id=$1 AND state.closed=$2 ORDER BY state.scene_id",
        player_id,
        closed,
    )
    return [(row["scene_id"], row["outcome"]) for row in rows]


def gate_projection(keys: str) -> str:
    return f"""(SELECT jsonb_object_agg(scene_id, CASE WHEN closed THEN 'closed' ELSE 'open' END)
        FROM public.scene_state WHERE player_id=p.player_id AND scene_id=ANY({keys}::text[])) AS scenes"""


async def open_scene_ids(player_id: str) -> tuple[str, ...]:
    pool = await db.get_pool()
    rows = await pool.fetch(
        "SELECT scene_id FROM public.scene_state WHERE player_id=$1 AND NOT closed ORDER BY scene_id", player_id
    )
    return tuple(row["scene_id"] for row in rows)


async def whisper_candidates(pool: Pool) -> set[str]:
    rows = await pool.fetch(
        """SELECT DISTINCT state.player_id
           FROM public.scene_state state
           JOIN scenes ON scenes.id=state.scene_id AND scenes.data->>'catch_up_whisper'='true'
           JOIN players p ON p.player_id=state.player_id
           WHERE state.closed AND NOT (scenes.data ? 'retired')
             AND COALESCE((p.data->'divine_favor'->>'last_whisper_level')::int, 0)=0
             AND NOT EXISTS (SELECT 1 FROM god_whispers w WHERE w.player_id=state.player_id)"""
    )
    return {row["player_id"] for row in rows}
