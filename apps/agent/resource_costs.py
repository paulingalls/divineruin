"""Translate pool refusals at the tool boundary."""

from livekit.agents.llm import ToolError

from resource_cost_core import pool_refusal


def gate_pool(player: dict, pool_name: str, cost: int, *, label: str) -> int | None:
    """Return the balance after an affordable cost, or None when nothing is due."""
    reason = pool_refusal(player, pool_name, cost, label=label)
    if reason is not None:
        raise ToolError(reason)
    return player[pool_name]["current"] - cost if cost > 0 else None
