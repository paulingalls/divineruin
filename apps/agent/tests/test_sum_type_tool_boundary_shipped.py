"""The LLM-facing edge of the three sum-typed verbs: raw tool-call JSON in, engine args out.

Every other test of the ADR 0008 reshape starts from a variant the test constructed. Production
never does: the model emits JSON, LiveKit validates it against the tool signature and hands the
tool typed variants (`prepare_function_arguments` — the same call the agent runtime makes before
invoking a tool). That step is where the discriminated union either resolves or does not, and it
is untested by the mapper suites.

Only `begin_activity` has live evidence for it — `tests/acceptance/features/` holds two features
and both drive DispatchAgent. Nothing drives ExplorationAgent or CombatAgent with a real LLM, and
the schema walk in test_strict_tool_budget pins the emitted SCHEMA, not the round trip. So `check`
and `declare_phase` would otherwise ship their whole LLM path unexercised: reshape the parameter —
wrap the union a level deeper, take a bare dict again, rename a field the mapper reads — and every
combat and exploration turn breaks with the mapper suites still green.

NOT the `Annotated[..., Field(discriminator="kind")]` wrapper specifically: dropping it was
measured (2026-09-05) to leave both this file and production behaviour unchanged, because every
variant tags `kind` with a `const` and pydantic's smart union resolves on it. The discriminator
buys a sharper validation error, not correctness, so nothing here reds on its removal.
"""

import pytest
from _sum_type_tool_boundary_fixtures import _bind
from livekit.agents.llm import ToolError

import check_payloads
from check_tools import check

# Certifies authored context tags through compiled tool arguments.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "raw",
    [
        {
            "kind": "skill",
            "skill": "religion",
            "difficulty": "easy",
            "context_description": "bless a meal",
            "hearing_only": False,
        },
        {"kind": "social", "skill": "persuasion", "difficulty": "easy", "npc_id": "guildmaster_torin"},
    ],
)
def test_context_enum_binds_known_tags_and_rejects_invalid_metadata(raw):
    for tag in ("shared_meal", "community_duties", "none"):
        bound = _bind(check, {"roll": {**raw, "synergy_context": tag}})
        assert check_payloads.to_impl_args(bound["roll"])[1]["synergy_context"] == tag
    for invalid in (raw, {**raw, "synergy_context": "unknown_context"}):
        with pytest.raises(ToolError):
            _bind(check, {"roll": invalid})
