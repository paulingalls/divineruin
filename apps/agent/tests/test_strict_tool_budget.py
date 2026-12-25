"""Construct installed vendor schemas because a local model of their limits can pass while requests fail."""

import ast
import inspect
from pathlib import Path

import pytest
from _repo_inventory import repository_files
from agent_tool_profiles import AGENT_PROFILE_NAMES, AGENT_TOOL_LISTS
from livekit.agents.llm import FunctionTool, ToolContext
from tool_schema_walk import SchemaFacts, walk_tool_schema

from _gods_content import load_gods
from base_agent import BaseGameAgent
from check_tools import check
from combat_agent import COMBAT_AGENT_TOOLS
from dispatch_agent import DISPATCH_TOOLS
from exploration_agent import EXPLORATION_TOOLS
from guided_scene_agent import GUIDED_SCENE_TOOLS
from llm_config import MAX_NULLABLE_PER_OBJECT, MAX_STRICT_TOOLS, MAX_UNION_PARAMS


def test_every_agent_module_registers_its_tool_list():
    """Agent registration controls the scope of every discovered tool walk."""
    assert {
        "exploration",
        "combat",
        "dispatch",
        "creation",
        "guided_scene",
        "blacksmith",
        "merchant",
    } == AGENT_PROFILE_NAMES
    for name, tools in AGENT_TOOL_LISTS:
        assert tools, f"{name} registers an empty tool list"


@pytest.mark.parametrize("name,tools", AGENT_TOOL_LISTS)
def test_agent_within_strict_tool_limit(name, tools):
    assert len(tools) <= MAX_STRICT_TOOLS, f"{name} has {len(tools)} strict tools (ceiling {MAX_STRICT_TOOLS})"


def test_exploration_strict_tool_count():
    assert len(EXPLORATION_TOOLS) == 16
    assert len(EXPLORATION_TOOLS) == MAX_STRICT_TOOLS - 4


def test_combat_strict_tool_count():
    # Exact registration count makes a tool addition deliberate even below the vendor ceiling.
    assert len(COMBAT_AGENT_TOOLS) == 10


def test_dispatch_strict_tool_count():
    assert len(DISPATCH_TOOLS) == 9


def _agent_schema_facts(tools) -> dict[str, SchemaFacts]:
    """Walk the schemas the Anthropic plugin actually emits for one agent's tool list."""
    parsed = ToolContext(BaseGameAgent(instructions="Test strict tools.", tools=tools).tools).parse_function_tools(
        "anthropic", strict=True
    )
    return {tool["name"]: walk_tool_schema(tool["input_schema"]) for tool in parsed}


@pytest.mark.parametrize("name,tools", AGENT_TOOL_LISTS)
def test_agent_within_strict_schema_budget(name, tools):
    """ADR 0008 requires measured strict-schema limits rather than stale hand counts."""
    facts = _agent_schema_facts(tools)
    unions = [path for tool, f in facts.items() for path in f.unions]
    assert len(unions) <= MAX_UNION_PARAMS, f"{name} sends {len(unions)} union-typed params: {unions}"

    for tool, f in facts.items():
        assert not f.additional_properties, f"{name}.{tool}: additionalProperties at {f.additional_properties}"
        assert not f.enum_with_null, f"{name}.{tool}: enum containing null at {f.enum_with_null}"
        assert not f.one_of, f"{name}.{tool}: oneOf at {f.one_of} (the plugin emits anyOf; oneOf is a 400)"
        for path, count in f.nullable_by_object.items():
            assert count <= MAX_NULLABLE_PER_OBJECT, f"{name}.{tool}: {count} nullables in one object at {path}"


# Every agent's exact union spend after the ADR 0008 sum-type reshape (story-019):
# check 9 -> 1, begin_activity 11 -> 1, declare_phase 0 (a hard reject) -> 1.
# Exact, not <=, so a NEW defaulted @function_tool parameter — each one emits
# `type: [x, "null"]`, i.e. exactly one union — reds here as a deliberate edit.
EXPECTED_UNION_SPEND = {
    "exploration": 16,  # check 1, travel 2, activate 6, enter_mode 4, query_info 1, transact 1, update_quest 1
    "combat": 14,  # declare_phase 4, check 1, activate 6, request_death_save 1, query_info 1, legendary 1
    "dispatch": 6,  # begin_activity 2 (spell_id adds 1), check 1, resolve_activity 1, learn 1, query_info 1
    "creation": 0,
    "guided_scene": 3,  # check 1, query_info 1, advance_guided_beat 1
    "blacksmith": 1,  # query_info 1
    "merchant": 4,  # query_info, sell_item, purchase_item, query_merchant_inventory
}


@pytest.mark.parametrize("name,tools", AGENT_TOOL_LISTS)
def test_agent_union_counts_are_pinned(name, tools):
    assert name in EXPECTED_UNION_SPEND, f"{name} has no pinned union spend"
    facts = _agent_schema_facts(tools)
    spend = {tool: len(f.unions) for tool, f in facts.items() if f.unions}
    assert sum(spend.values()) == EXPECTED_UNION_SPEND[name], f"{name} union spend changed: {spend}"


@pytest.mark.parametrize("vendor", ["openai", "anthropic"])
def test_compiled_check_context_enum_matches_authored_tags(vendor):
    tags = {"none"} | {
        clause["synergy_context"]
        for god in load_gods()
        for row in god["layer_4_synergy_matrix"].values()
        for clause in row["clauses"]
        if clause.get("kind") == "context_check"
    }
    [schema] = ToolContext([check]).parse_function_tools(vendor, strict=True)
    params = schema["function"]["parameters"] if vendor == "openai" else schema["input_schema"]
    variants = [params["$defs"][branch["$ref"].split("/")[-1]] for branch in params["properties"]["roll"]["anyOf"]]
    assert {
        variant["properties"]["kind"]["const"] for variant in variants if "synergy_context" in variant["properties"]
    } == {"skill", "social", "discover"}
    for variant in variants:
        if "synergy_context" in variant["properties"]:
            assert "synergy_context" in variant["required"]
            field = variant["properties"]["synergy_context"]
            assert field["type"] == "string"
            assert set(field["enum"]) == tags


@pytest.mark.parametrize("vendor", ["openai", "anthropic"])
def test_compiled_combat_entry_initiator_is_closed(vendor):
    tool = next(tool for tool in EXPLORATION_TOOLS if tool.info.name == "enter_mode")
    [schema] = ToolContext([tool]).parse_function_tools(vendor, strict=True)
    params = schema["function"]["parameters"] if vendor == "openai" else schema["input_schema"]
    assert {"initiated_by", "encounter_id"} <= set(params["required"])
    fields = params["properties"]
    branches = fields["initiated_by"]["anyOf"]
    assert {branch["const"] for branch in branches if branch["type"] == "string"} == {"enemies", "party"}
    assert sorted(branch["type"] for branch in branches) == ["null", "string", "string"]
    assert fields["encounter_id"]["type"] == "string"


@pytest.mark.parametrize("vendor", ["openai", "anthropic"])
def test_compiled_onboarding_choice_is_closed(vendor):
    tool = next(tool for tool in GUIDED_SCENE_TOOLS if tool.info.name == "advance_guided_beat")
    [schema] = ToolContext([tool]).parse_function_tools(vendor, strict=True)
    params = schema["function"]["parameters"] if vendor == "openai" else schema["input_schema"]
    assert params["required"] == ["companion_choice"]
    assert params["properties"]["companion_choice"]["anyOf"] == [
        {"const": "accept", "type": "string"},
        {"enum": ["soft", "hard"], "type": "string"},
        {"type": "null"},
    ]


def _tracked_python_paths(root: Path) -> list[Path]:
    return [root / name for name in repository_files(root, "*.py")]


def _is_agent_session_call(node: ast.Call) -> bool:
    target = node.func
    return (isinstance(target, ast.Name) and target.id == "AgentSession") or (
        isinstance(target, ast.Attribute) and target.attr == "AgentSession"
    )


def _agent_session_sites() -> list[tuple[str, ast.Call]]:
    """Every `AgentSession(...)` construction under apps/agent, as AST."""
    root = Path(__file__).resolve().parents[1]
    sites: list[tuple[str, ast.Call]] = []
    for path in _tracked_python_paths(root):
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if isinstance(node, ast.Call) and _is_agent_session_call(node):
                sites.append((str(path.relative_to(root)), node))
    return sites


def test_every_agent_session_chooses_its_max_tool_steps():
    """LiveKit permits max_tool_steps + 1 calls, then silently narrates with tool_choice="none".
    Reaction pauses end turns; the longest uninterrupted turn uses four calls.
    Keep every production session on the deliberate ceiling."""
    sites = [(where, call) for where, call in _agent_session_sites() if not where.startswith("tests/")]
    assert sites, "no production AgentSession construction found — the walk is broken, not the code"
    for where, call in sites:
        steps = next((kw for kw in call.keywords if kw.arg == "max_tool_steps"), None)
        assert steps is not None, f"{where}: AgentSession inherits the plugin's max_tool_steps default"
        assert isinstance(steps.value, ast.Constant), f"{where}: max_tool_steps must be a literal"
        value = steps.value.value
        assert isinstance(value, int) and value >= 5, (
            f"{where}: max_tool_steps must be a literal >= 5 to fit the M29 Beat-3 chain"
        )


def test_production_agent_session_routes_through_gameplay_factory():
    production = next(call for filename, call in _agent_session_sites() if filename == "session_startup.py")
    llm_kw = next(kw.value for kw in production.keywords if kw.arg == "llm")
    assert isinstance(llm_kw, ast.Call)
    assert isinstance(llm_kw.func, ast.Name)
    assert llm_kw.func.id == "create_gameplay_llm"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "selection,expected",
    [("anthropic", False), ("openai-luna", True)],
)
async def test_gameplay_factory_strict_direction(monkeypatch, selection, expected):
    from livekit.plugins import anthropic as anthropic_plugin
    from livekit.plugins import openai as openai_plugin

    from gameplay_llm import create_gameplay_llm

    monkeypatch.setenv("GAMEPLAY_LLM", selection)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    selected = create_gameplay_llm("claude-haiku-4-5-20251001")
    try:
        if isinstance(selected, anthropic_plugin.LLM):
            actual = selected._opts.strict_tool_schema
        else:
            assert isinstance(selected, openai_plugin.LLM)
            actual = selected._strict_tool_schema
        assert actual is expected
    finally:
        await selected.aclose()


def test_plugin_still_accepts_the_interim_strict_kwarg_and_defaults_on():
    """The interim strict switch is a private vendor kwarg whose signature can change on upgrade."""
    from livekit.plugins import anthropic

    param = inspect.signature(anthropic.LLM.__init__).parameters["_strict_tool_schema"]
    assert param.default is True

    from livekit.plugins import openai

    openai_param = inspect.signature(openai.LLM.__init__).parameters["_strict_tool_schema"]
    assert openai_param.default is True


@pytest.mark.parametrize("vendor", ["openai", "anthropic"])
def test_compiled_select_timed_fields_are_closed_and_required(vendor):
    for tools in (EXPLORATION_TOOLS, COMBAT_AGENT_TOOLS, DISPATCH_TOOLS):
        (tool,) = [
            tool
            for tool in BaseGameAgent(instructions="Select an option.", tools=tools).tools
            if isinstance(tool, FunctionTool) and tool.info.name == "select"
        ]
        [schema] = ToolContext([tool]).parse_function_tools(vendor, strict=True)
        definition = schema["function"] if vendor == "openai" else schema
        assert definition["strict"] is True
        params = definition["parameters"] if vendor == "openai" else definition["input_schema"]
        assert set(params["required"]) == {"choice_id", "option", "objective_kind", "target_id", "last_round"}
        fields = params["properties"]
        assert fields["objective_kind"]["type"] == fields["target_id"]["type"] == "string"
        assert set(fields["objective_kind"]["enum"]) == {"none", "defeat_target", "keep_ally_standing"}
        assert fields["last_round"]["type"] == "integer"
