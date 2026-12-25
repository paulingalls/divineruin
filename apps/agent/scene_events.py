"""Apply scene-state events after the evaluator has locked the party."""

from collections.abc import Sequence

from asyncpg import Connection
from livekit.agents.llm import ToolError

import scene_play
import scene_state
from session_data import SessionData


async def cue_recipients(
    scene_id: str, roster: Sequence[str], *, begin: bool, conn: Connection
) -> dict[str, scene_state.SceneState]:
    states = {pid: await scene_state.read(pid, scene_id, conn=conn) for pid in roster}
    return {pid: state for pid, state in states.items() if state.admits(untouched=begin)}


async def transition(
    row: dict,
    scene: dict,
    moment: str,
    session: SessionData,
    roster: Sequence[str],
    *,
    conn: Connection,
    combat_outcome: str | None,
    combat_cleared: bool,
) -> None:
    change = row["transition"]
    close = change.get("close", False)
    if moment == "fight_ended":
        if close:
            if combat_outcome != "victory" or not combat_cleared:
                return
        elif combat_outcome != "fled":
            return
    primary = roster[0]
    state = await scene_state.read(primary, scene["id"], conn=conn)
    if moment == "fight_started":
        if state.closed:
            raise ToolError(f"{scene['name']} has already been defeated.")
        session.validate_acting_player(session.acting_player_id)
    untouched = moment == "place_left"
    if not state.admits(untouched=untouched):
        return
    if untouched and not await scene_play.eligible(session, scene, conn=conn):
        return
    for pid in roster:
        member_state = state if pid == primary else await scene_state.read(pid, scene["id"], conn=conn)
        if member_state.admits(untouched=untouched):
            await scene_state.transition(
                pid, scene["id"], member_state, outcome=change.get("outcome"), close=close, conn=conn
            )
