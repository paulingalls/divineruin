"""Settle pending Fate choices and observe registered tool calls."""

import inspect
import json
import logging
from functools import wraps
from time import monotonic

from livekit.agents import Agent
from livekit.agents.llm import FunctionTool, RawFunctionTool, ToolError
from livekit.agents.voice import RunContext

import ability_activation_registry
import patron_combat_edges
import play_events
import roll_interventions
from db_errors import DatabaseToolError
from session_data import SessionData

logger = logging.getLogger("divineruin.fate_tool_boundary")


def _returned_outcome(result: object) -> str:
    if isinstance(result, str):
        try:
            payload = json.loads(result)
        except json.JSONDecodeError:
            return "ok"
        if isinstance(payload, dict) and (payload.get("status") == "refused" or payload.get("blocked") is True):
            return "refused"
    return "ok"


def _attach(result, facts):
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], Agent):
        return result[0], _attach(result[1], facts)
    if isinstance(result, str):
        try:
            payload = json.loads(result)
        except json.JSONDecodeError:
            payload = result
        if isinstance(payload, dict):
            return json.dumps({**payload, "settled_fate": facts})
    return {"result": result, "settled_fate": facts}


def wrap_tool(tool):
    if not isinstance(tool, (FunctionTool, RawFunctionTool)):
        return tool
    if getattr(tool, "_fate_wrapped", False):
        return tool
    signature = inspect.signature(tool)

    async def dispatch(session: SessionData, bound: inspect.BoundArguments, args, kwargs):
        async with session.fate_lock:
            if session.fate_offer is None or (
                tool.id == "activate"
                and ability_activation_registry.roll_intervention_for(bound.arguments.get("id")) is not None
            ):
                return await tool(*args, **kwargs)
            ability_id = bound.arguments.get("id")
            if tool.id == "activate" and ability_id in patron_combat_edges.PARTIAL_ROUND_GIFTS:
                # Any live offer, whatever produced it (ally pass, hostile hold, wrap save, Inner Fire, death save).
                name = patron_combat_edges.PARTIAL_ROUND_GIFTS[ability_id]
                raise ToolError(f"Finish the partially resolved round before using {name}.")
            combat = session.combat_state
            legendary = combat.legendary_continuation if combat is not None else None
            if tool.id == "consume_legendary_action" or (
                legendary is not None and tool.id in ("declare_phase", "end_combat")
            ):
                raise ToolError("Finish the held Fate choice before using this combat action.")
            settled = await roll_interventions.settle(session)
            if legendary is not None and tool.id == "resolve_phase":
                return settled.tool_result()
            if settled.paused or settled.handoff is not None:
                return settled.tool_result()
            try:
                result = await tool(*args, **kwargs)
            except ToolError as error:
                error_type = DatabaseToolError if isinstance(error, DatabaseToolError) else ToolError
                raise error_type(json.dumps({"error": str(error), "settled_fate": settled.facts})) from error
            return _attach(result, settled.facts)

    @wraps(tool)
    async def invoke(*args, **kwargs):
        started = monotonic()
        bound = signature.bind(*args, **kwargs)
        context = next((value for value in bound.arguments.values() if isinstance(value, RunContext)), None)
        if context is None or not isinstance(context.userdata, SessionData):
            return await tool(*args, **kwargs)
        session = context.userdata
        lifetime = session.lifetime
        if lifetime is None:
            return await dispatch(session, bound, args, kwargs)
        actor_id = None
        try:
            actor_id = session.acting_player_id
        except Exception as error:
            logger.error("Cannot attribute tool event for session %s (%s)", lifetime.session_id, type(error).__name__)

        result = None
        outcome = "raised"
        try:
            async with play_events.bind(lifetime):
                result = await dispatch(session, bound, args, kwargs)
            outcome = "ok"
            return result
        except DatabaseToolError:
            raise
        except ToolError:
            outcome = "refused"
            raise
        finally:
            duration_ms = (monotonic() - started) * 1000
            if actor_id is not None:
                try:
                    lifetime.play_event_writer.submit(
                        actor_id,
                        "tool",
                        {
                            "name": tool.id,
                            "duration_ms": duration_ms,
                            "outcome": _returned_outcome(result) if outcome == "ok" else outcome,
                        },
                    )
                except Exception as error:
                    logger.error(
                        "Cannot submit tool event for session %s (%s)", lifetime.session_id, type(error).__name__
                    )

    invoke.__signature__ = signature  # type: ignore[attr-defined]
    invoke.__dict__["_fate_wrapped"] = True
    if isinstance(tool, RawFunctionTool):
        return RawFunctionTool(invoke, tool.info)
    return FunctionTool(invoke, tool.info)
