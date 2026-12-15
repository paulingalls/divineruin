from collections.abc import Collection, Iterator

from livekit.agents import llm
from livekit.agents.voice.generation import _RUNNING_PLACEHOLDER_KEY


def completed_tool_outputs(
    context: llm.ChatContext, call_ids: Collection[str] | None = None
) -> Iterator[llm.FunctionCallOutput]:
    # LiveKit flags the paired call, leaving its placeholder output indistinguishable by type.
    running = {
        item.call_id
        for item in context.items
        if isinstance(item, llm.FunctionCall) and item.extra.get(_RUNNING_PLACEHOLDER_KEY)
    }
    for item in context.items:
        if (
            isinstance(item, llm.FunctionCallOutput)
            and item.call_id not in running
            and (call_ids is None or item.call_id in call_ids)
        ):
            yield item
