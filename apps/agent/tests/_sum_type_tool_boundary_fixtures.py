import inspect
import json
from unittest.mock import MagicMock

from livekit.agents.llm import FunctionTool, RawFunctionTool
from livekit.agents.llm.utils import prepare_function_arguments
from livekit.agents.voice import RunContext

from base_agent import BaseGameAgent
from session_data import SessionData


def _call_ctx() -> RunContext:
    """A context `prepare_function_arguments` will actually inject.

    It type-checks the parameter with `isinstance(call_ctx, RunContext)` and SILENTLY drops a
    context that fails — which then surfaces as "missing a required argument: 'context'", not as
    anything about the payload. spec= is what makes the mock pass that check.
    """
    ctx = MagicMock(spec=RunContext)
    ctx.userdata = SessionData(player_id="player_1", location_id="accord_guild_hall")
    return ctx


def _bind(tool, arguments: dict) -> dict:
    """Run one raw tool call through LiveKit's validation and name what the tool would receive."""
    (wrapped,) = BaseGameAgent(instructions="Resolve the action.", tools=[tool]).tools
    assert isinstance(wrapped, (FunctionTool, RawFunctionTool))
    args, kwargs = prepare_function_arguments(fnc=wrapped, json_arguments=json.dumps(arguments), call_ctx=_call_ctx())
    return dict(inspect.signature(wrapped).bind(*args, **kwargs).arguments)
