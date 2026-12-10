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

import inspect
import json
from unittest.mock import MagicMock

import pytest
from livekit.agents.llm import FunctionTool, RawFunctionTool, ToolError
from livekit.agents.llm.utils import prepare_function_arguments
from livekit.agents.voice import RunContext

import activity_payloads
import check_payloads
import declaration_payloads
from activity_tools import begin_activity
from base_agent import BaseGameAgent
from check_tools import check
from choice_tools import select
from combat_turn import declare_phase
from mode_tools import enter_mode
from session_data import SessionData

pytestmark = pytest.mark.shipped_pack_pending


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


@pytest.mark.parametrize("initiator", ["enemies", "party", None])
def test_combat_entry_binds_approved_initiators(initiator):
    bound = _bind(enter_mode, {"mode": "combat", "encounter_id": "ruins_mawling_pair", "initiated_by": initiator})
    assert bound["initiated_by"] == initiator


@pytest.mark.parametrize("initiator", ["unknown", "", 1, True])
def test_combat_entry_rejects_invalid_initiators(initiator):
    with pytest.raises(ToolError):
        _bind(enter_mode, {"mode": "combat", "encounter_id": "ruins_mawling_pair", "initiated_by": initiator})


@pytest.mark.parametrize("mode", ["combat", "dispatch", "blacksmith"])
def test_mode_entry_binds_empty_template_without_initiator(mode):
    bound = _bind(enter_mode, {"mode": mode, "encounter_id": ""})
    assert bound["encounter_id"] == ""
    assert bound.get("initiated_by") is None


def test_declare_phase_binds_raw_json_declarations_to_the_engine_dict():
    bound = _bind(
        declare_phase,
        {
            "declarations": [
                {
                    "reshape": [],
                    "quick_fingers_mode": "",
                    "quick_fingers_item": "",
                    "kind": "attack",
                    "actor_id": "player_1",
                    "action": "Longsword",
                    "target_id": "goblin_1",
                    "held_item_id": "",
                    "rider": "",
                },
                {"reshape": [], "kind": "defend", "actor_id": "goblin_1"},
            ]
        },
    )
    engine = declaration_payloads.to_engine_declarations(bound["declarations"])
    assert engine == {
        "player_1": {"type": "attack", "action": "Longsword", "target_id": "goblin_1"},
        "goblin_1": {"type": "defend"},
    }


def test_check_binds_a_raw_json_roll_to_the_impl_args():
    bound = _bind(check, {"roll": {"kind": "gather", "category": "any"}})
    assert check_payloads.to_impl_args(bound["roll"]) == ("gather", {"target": ""})


def test_begin_activity_binds_a_raw_json_activity_to_the_impl_kwargs():
    bound = _bind(
        begin_activity,
        {
            "activity": {
                "kind": "experiment",
                "materials": [{"material_id": "iron_ore", "quantity": 2}],
                "intended_output": "iron_ingot",
            }
        },
    )
    assert activity_payloads.to_impl_kwargs(bound["activity"]) == (
        "experiment",
        {"material_ids": ["iron_ore"], "quantities": [2], "intended_output": "iron_ingot"},
    )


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


@pytest.mark.parametrize(
    "tool,arguments",
    [
        (declare_phase, {"declarations": [{"kind": "sing", "actor_id": "player_1"}]}),
        (
            check,
            {
                "roll": {
                    "kind": "skill",
                    "skill": "athletics",
                    "hearing_only": False,
                    "synergy_context": "none",
                    "context_description": "climb a wall",
                }
            },
        ),
        (begin_activity, {"activity": {"kind": "training"}}),
    ],
)
def test_an_unknown_kind_or_a_missing_required_field_is_a_self_correctable_tool_error(tool, arguments):
    """Vendor-required fields must produce a retryable ToolError when omitted."""
    with pytest.raises(ToolError):
        _bind(tool, arguments)


@pytest.mark.parametrize("kind", ["skill", "discover"])
@pytest.mark.parametrize("hearing", [True, False])
def test_vendor_boundary_preserves_required_hearing_boolean(kind, hearing):
    raw = {"kind": kind, "skill": "perception", "hearing_only": hearing}
    raw.update(
        {"difficulty": "easy", "context_description": "inspect", "synergy_context": "none"}
        if kind == "skill"
        else {"target": "wall", "synergy_context": "none"}
    )
    bound = _bind(check, {"roll": raw})
    mode, arguments = check_payloads.to_impl_args(bound["roll"])
    assert mode == kind
    assert arguments["hearing_only"] is hearing


@pytest.mark.parametrize("kind", ["skill", "discover"])
@pytest.mark.parametrize("defect", ["missing", None, 1, "false", "wrong_skill"])
def test_vendor_boundary_refuses_malformed_hearing_metadata(kind, defect):
    raw = {"kind": kind, "skill": "perception", "hearing_only": defect}
    raw.update(
        {"difficulty": "easy", "context_description": "inspect", "synergy_context": "none"}
        if kind == "skill"
        else {"target": "wall", "synergy_context": "none"}
    )
    if defect == "missing":
        raw.pop("hearing_only")
    if defect == "wrong_skill":
        raw.update(skill="athletics", hearing_only=True)
    with pytest.raises(ToolError):
        _bind(check, {"roll": raw})


_TIMED_OATH = {
    "choice_id": "oath_player_1_timed_combat_1_0",
    "option": "timed",
    "objective_kind": "defeat_target",
    "target_id": "raider",
    "last_round": 3,
}


def test_select_binds_timed_and_legacy_payloads():
    assert {k: v for k, v in _bind(select, _TIMED_OATH).items() if k != "context"} == _TIMED_OATH
    legacy = {"choice_id": "elective_level_4", "option": "technique"}
    assert {k: v for k, v in _bind(select, legacy).items() if k != "context"} == {
        **legacy,
        "objective_kind": "none",
        "target_id": "",
        "last_round": 0,
    }


@pytest.mark.parametrize(
    "override",
    [{"objective_kind": "survive"}, *({"last_round": value} for value in (True, 1.5, "3", None))],
)
def test_select_rejects_values_outside_wire_schema(override):
    with pytest.raises(ToolError):
        _bind(select, {**_TIMED_OATH, **override})


@pytest.mark.parametrize(
    "override, omitted, reason",
    [
        ({}, "objective_kind", "objective"),
        ({}, "target_id", "target_id"),
        ({}, "last_round", "last_round"),
        ({"target_id": " "}, "", "target_id"),
        ({"option": "justice", "target_id": "", "last_round": 0}, "", "non-timed"),
        ({"option": "justice", "objective_kind": "none", "last_round": 0}, "", "non-timed"),
        ({"option": "justice", "objective_kind": "none", "target_id": ""}, "", "non-timed"),
    ],
)
async def test_prepared_select_refuses_incomplete_or_inapplicable_timed_fields(override, omitted, reason):
    raw = {k: v for k, v in {**_TIMED_OATH, **override}.items() if k != omitted}
    with pytest.raises(ToolError, match=reason):
        await select(**_bind(select, raw))
