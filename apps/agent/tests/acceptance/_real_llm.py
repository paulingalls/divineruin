"""Opt-in hard gate for the real-LLM acceptance tier (sprint-47 story-019 AC1).

Paid tiers run only in a human-approved invocation (ALLOW_PAID_TESTS=1, human
2026-09-22 — tests/_paid_tests.py); no hook or package script approves them. Inside an
approved run, REQUIRE_REAL_LLM=1 makes a missing or placeholder key fail the lane loud
instead of skipping, so the run the human paid for cannot certify nothing.
"""

from __future__ import annotations

from collections.abc import Mapping

from acceptance._provider_keys import OPT_IN_VAR, PLACEHOLDER_PREFIX

KEY_VAR = "ANTHROPIC_API_KEY"


def require_real_llm_key(env: Mapping[str, str]) -> None:
    """Raise if the real-LLM tier is required but unusable. Silent when not opted in."""
    if not env.get(OPT_IN_VAR):
        return
    key = env.get(KEY_VAR, "")
    if not key:
        raise RuntimeError(
            f"{OPT_IN_VAR} is set but {KEY_VAR} is empty or absent: the real-LLM acceptance "
            f"scenarios would skip silently. Put a real key in .env, or unset {OPT_IN_VAR}."
        )
    if key.startswith(PLACEHOLDER_PREFIX):
        raise RuntimeError(
            f"{KEY_VAR} is the .env.example placeholder {key!r}, not a real key — the real-LLM "
            f"scenarios would 401. Copy a real key into this checkout's .env, or unset {OPT_IN_VAR}."
        )
