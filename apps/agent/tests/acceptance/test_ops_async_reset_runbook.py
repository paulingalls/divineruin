# proof-family: operations
"""Execute the exact runbook reset SQL: poisoned cached narration otherwise repeats forever.
This is documented-command behavior, not a prose-accuracy pin."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from acceptance.test_artificer_slot_e2e import CRAFT, _begin, _craft_setup

import db
from async_worker_claim import claim_resolving, revert_claim_safe
from db_activity_queries import get_activity
from db_mutations import update_activity

_RUNBOOK = Path(__file__).parents[4] / "docs" / "ops" / "async-activity-reset.md"

# Fields revert_claim/the worker cache onto a row that a reset must clear so the
# next tick re-resolves cleanly instead of replaying the poisoned cache.
_CACHE_FIELDS = (
    "outcome",
    "narration_text",
    "narration_summary",
    "narration_segments",
    "decision_options",
    "resolve_attempts",
    "resolving_at",
)


def _runbook_reset_sql() -> str:
    """Extract the single reset UPDATE from the runbook's ```sql fences."""
    text = _RUNBOOK.read_text()
    blocks = re.findall(r"```sql\n(.*?)```", text, re.DOTALL)
    resets = [b for b in blocks if "UPDATE async_activities" in b and "in_progress" in b]
    assert len(resets) == 1, f"expected exactly one reset UPDATE block in {_RUNBOOK.name}, found {len(resets)}"
    return resets[0].strip()


# The two states an operator finds a stuck activity in:
#   - "resolving" + resolving_at: a worker crashed mid-claim (recovered by the
#     stale sweep, but its cache may be poisoned).
#   - "in_progress" without resolving_at, resolve_attempts past the threshold: the
#     warned retry loop — revert_claim left it in_progress and stripped resolving_at.
# The reset must work on both; JSONB key-strip is a no-op on an already-absent key.
@pytest.mark.parametrize(
    "status,include_resolving_at",
    [("resolving", True), ("in_progress", False)],
    ids=["mid-claim-resolving", "warned-loop-in-progress"],
)
async def test_runbook_reset_clears_poisoned_cache(reset_db_pool: str, status: str, include_resolving_at: bool) -> None:
    pool = await db.get_pool()
    await _craft_setup(pool, "player_stuck", "artificer")
    activity_id = (await _begin("player_stuck", "crafting", CRAFT))["activity_id"]
    async with db.transaction() as conn:
        assert await claim_resolving(activity_id, conn)
    if status == "in_progress":
        await revert_claim_safe(activity_id)
    poisoned = {
        "resolve_attempts": 7,
        "outcome": {"tier": "failure"},
        "narration_text": "poisoned",
        "narration_summary": "poisoned",
        "narration_segments": [{"character": "X", "emotion": "flat", "text": "z"}],
        "decision_options": [],
    }
    if include_resolving_at:
        poisoned["resolving_at"] = "2026-01-01T00:00:00+00:00"
    await update_activity(activity_id, poisoned)

    # Run the documented reset verbatim ($1 = the stuck activity id).
    await pool.execute(_runbook_reset_sql(), activity_id)

    data = await get_activity(activity_id)
    assert data is not None
    assert data["status"] == "in_progress"
    for field in _CACHE_FIELDS:
        assert field not in data, f"reset did not clear cached field {field!r}"
    # The parameters needed to re-resolve must survive the reset.
    assert data["parameters"]["recipe_id"] == "wooden_club"
    await pool.execute("DELETE FROM players WHERE player_id = $1", "player_stuck")
