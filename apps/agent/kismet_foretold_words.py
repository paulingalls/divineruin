"""Foretold Words forecasts and their session-scoped spent markers."""

import json

import asyncpg
from livekit.agents.llm import ToolError
from livekit.agents.voice import RunContext

import db
import db_content_queries
import db_queries
import db_relationship_queries
from ability_activation_registry import SocialForecastEffect
from condition_consume import serialize_combat_check
from disposition import resolve_disposition
from kismet_foretold_core import Binding, ForetoldWordsRefusal, bind_forecast, binding_effect, validate_forecast
from patron_synergy import has_engine_clause, has_engine_synergy
from session_data import SessionData
from skill_fate import StaleSkillOperation
from tool_support import _validate_id

CLAUSE = "kismet_foretold_words"
CLAUSE_RECEIPT = {"clause_id": CLAUSE, "clause_name": "Foretold Words"}


async def prepare(
    player: dict, player_id: str, npc_id: str, session_id: str, skill: str, base_dc: int
) -> SocialForecastEffect | None:
    if not has_engine_synergy(player, CLAUSE):
        return None
    binding = await pending(player_id, npc_id, session_id)
    if binding is None:
        return None
    try:
        effect = binding_effect(npc_id, skill, base_dc, binding)
    except ForetoldWordsRefusal as error:
        raise ToolError(str(error)) from error

    async def clear_binding(conn: asyncpg.Connection) -> None:
        await clear(conn, player_id, npc_id, session_id, binding)

    return SocialForecastEffect(effect.roll_dc, effect.exact_dc, clear_binding, CLAUSE_RECEIPT)


async def project_patron(session: SessionData, result: dict) -> None:
    if has_engine_clause(result["synergy"], CLAUSE):
        result["foretold_words"] = await project(session.acting_player_id, session.session_id)


@serialize_combat_check
async def foretell(
    context: RunContext[SessionData],
    npc_id: str,
    skill: str,
    difficulty: str,
    *,
    queries=db_queries,
    relationship_queries=db_relationship_queries,
    content=db_content_queries,
) -> str:
    _validate_id(npc_id, "npc_id")
    try:
        base_dc = validate_forecast(skill, difficulty)
    except ValueError as error:
        raise ToolError(str(error)) from error

    session = context.userdata
    player_id = session.acting_player_id
    async with db.transaction() as conn:
        player = await queries.get_player(player_id, conn=conn, for_update=True)
        session.validate_acting_player(player_id)
        entitled = player is not None and has_engine_synergy(player, CLAUSE)
        npc = await content.get_npc(npc_id)
        disposition = await resolve_disposition(
            npc_id,
            player_id,
            conn=conn,
            for_update=True,
            relationship_queries_mod=relationship_queries,
            default_disposition=npc.get("default_disposition") if npc else None,
            content_mod=content,
        )
        try:
            binding = bind_forecast(
                npc_id, skill, base_dc, entitled=entitled, npc_exists=npc is not None, disposition=disposition
            )
        except ForetoldWordsRefusal as error:
            raise ToolError(str(error)) from error
        status = await conn.execute(
            "INSERT INTO kismet_foretold_words (player_id, npc_id, session_id, data) VALUES ($1, $2, $3, $4) "
            "ON CONFLICT DO NOTHING",
            player_id,
            npc_id,
            session.session_id,
            json.dumps({"binding": binding}),
        )
        if status == "INSERT 0 0":
            raise ToolError(f"Foretold Words already foretold a check against '{npc_id}' this session.")

    return json.dumps(
        {
            **CLAUSE_RECEIPT,
            "npc_id": npc_id,
            **binding,
            "dm_cue": f"Tell the player that Foretold Words reveals a difficulty of {binding['dc']} for this {skill} check.",
        }
    )


async def pending(player_id: str, npc_id: str, session_id: str) -> Binding | None:
    pool = await db.get_pool()
    value = await pool.fetchval(
        "SELECT data->'binding' FROM kismet_foretold_words WHERE player_id=$1 AND npc_id=$2 AND session_id=$3",
        player_id,
        npc_id,
        session_id,
    )
    return json.loads(value) if value is not None else None


async def clear(conn: asyncpg.Connection, player_id: str, npc_id: str, session_id: str, binding: Binding) -> None:
    status = await conn.execute(
        """UPDATE kismet_foretold_words SET data='{"binding":null}'::jsonb
           WHERE player_id=$1 AND npc_id=$2 AND session_id=$3 AND data->'binding'=$4::jsonb""",
        player_id,
        npc_id,
        session_id,
        json.dumps(binding),
    )
    if status != "UPDATE 1":
        raise StaleSkillOperation("Foretold Words no longer has that pending check.")


async def project(player_id: str, session_id: str) -> dict:
    pool = await db.get_pool()
    rows = await pool.fetch(
        "SELECT npc_id, data->'binding' AS binding FROM kismet_foretold_words "
        "WHERE player_id=$1 AND session_id=$2 ORDER BY npc_id",
        player_id,
        session_id,
    )
    return {
        **CLAUSE_RECEIPT,
        "invocation_hint": 'Use check(roll={kind: "foretell_social", npc_id, skill, difficulty}) before the attempt.',
        "foretold_npcs": [{"npc_id": row["npc_id"], "binding": json.loads(row["binding"])} for row in rows],
    }
