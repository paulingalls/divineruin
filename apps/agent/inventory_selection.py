"""Stack selectors for transact's existing item_id argument."""

from livekit.agents.llm import ToolError

from tool_support import _validate_id


def stack_selector(item_id: str, tainted: bool, stolen_from: str | None) -> str:
    if not tainted and stolen_from is None:
        return item_id
    address = f"{'tainted' if tainted else 'clean'}:{item_id}"
    return address if stolen_from is None else f"{address}:{stolen_from}"


def stolen_provenance(mark: str) -> str:
    return f"Stolen from {mark}" if mark else "Stolen, no faction"


def parse_stack_selector(address: str) -> tuple[str, bool, str | None]:
    parts = address.split(":", 2)
    if len(parts) == 1:
        _validate_id(address, "item_id")
        return address, False, None
    condition, item_id, *marks = parts
    if condition not in ("clean", "tainted"):
        raise ToolError("Use the transact_item_id returned by query_info (inventory).")
    _validate_id(item_id, "item_id")
    mark = marks[0] if marks else None
    if mark not in (None, ""):
        _validate_id(mark, "stolen_from")
    return item_id, condition == "tainted", mark
