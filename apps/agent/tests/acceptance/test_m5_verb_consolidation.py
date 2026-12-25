# proof-family: voice-tools
from __future__ import annotations

import json

import pytest
from _retired_tools import RETIRED_TOOL_REPLACEMENTS
from acceptance.seeds import seed_player
from agent_tool_profiles import AGENT_TOOL_LISTS
from livekit.agents.llm import ToolContext, is_function_tool, is_raw_function_tool
from sample_fixtures import make_context

import db
from activate_tools import activate
from activity_tools import begin_activity, resolve_activity
from check_tools import check
from choice_tools import select
from inventory_tools import _transact_impl, transact
from llm_config import MAX_STRICT_TOOLS
from merchant_tools import collect_consignment, conclude_trade, query_merchant_inventory, query_merchant_ledger
from mode_tools import enter_mode
from patron_action_tools import record_patron_action
from purchase_item import purchase_item
from query_tools import query_info
from recipe_tools import _learn_recipe_impl, learn
from reputation_tools import adjust_faction_reputation
from rest_tools import rest
from sell_item import sell_item

# verb -> the EXACT set of agents that must hold it (grep-verified against the tool
# lists). Updated for M7: the three region rows fold into "exploration". A future sprint
# that moves a verb on/off an agent must update this map in lockstep, or this capstone
# goes red on staleness.
VERB_PRESENCE = [
    (rest, "rest", {"exploration"}),
    (transact, "transact", {"exploration"}),
    (learn, "learn", {"dispatch"}),
    (check, "check", {"exploration", "combat", "guided_scene", "dispatch"}),
    (enter_mode, "enter_mode", {"exploration"}),
    (sell_item, "sell_item", {"merchant"}),
    (purchase_item, "purchase_item", {"merchant"}),
    (query_merchant_inventory, "query_merchant_inventory", {"merchant"}),
    (query_merchant_ledger, "query_merchant_ledger", {"merchant"}),
    (collect_consignment, "collect_consignment", {"merchant"}),
    (conclude_trade, "conclude_trade", {"merchant"}),
    (query_info, "query_info", {"exploration", "combat", "guided_scene", "dispatch", "blacksmith", "merchant"}),
    (select, "select", {"exploration", "dispatch", "combat"}),
    # M23 story-002: the faction reputation DM verb sits beside update_npc_disposition on the
    # single exploration agent (world-state mutation verbs live there, per M7's collapse).
    (adjust_faction_reputation, "adjust_faction_reputation", {"exploration"}),
    # M25 Phase-5 story-002/003: activate folds cast_spell/request_ability_activation/
    # activate_veil_ward/inner_fire (combat, story-002) and deploy_veil_anchor (exploration,
    # story-003) into one polymorphic verb, registered on both agents.
    (activate, "activate", {"combat", "exploration"}),
    # M26 Phase-5 story-003: begin_activity/resolve_activity fold the ten downtime
    # noun tools (training, companion errands, crafting, workspaces, experimentation)
    # into two verbs, registered only on dispatch.
    (begin_activity, "begin_activity", {"dispatch"}),
    (resolve_activity, "resolve_activity", {"dispatch"}),
    (record_patron_action, "record_patron_action", {"exploration"}),
]


def test_patron_action_is_in_verb_presence_registry() -> None:
    assert [name for _, name, _ in VERB_PRESENCE].count("record_patron_action") == 1


# --- registry: no removed noun tool survives ---------------------------------


@pytest.mark.parametrize("name,tools", AGENT_TOOL_LISTS)
def test_no_removed_noun_tool_survives(name: str, tools: list) -> None:
    leaked = RETIRED_TOOL_REPLACEMENTS.keys() & {t.__name__ for t in tools}
    assert not leaked, f"{name} still registers removed tool(s): {sorted(leaked)}"


# --- registry: consolidated verbs present exactly where expected -------------


@pytest.mark.parametrize("verb,verb_name,expected_agents", VERB_PRESENCE)
def test_consolidated_verb_present_where_expected(verb, verb_name: str, expected_agents: set) -> None:
    holders = {name for name, tools in AGENT_TOOL_LISTS if verb in tools}
    assert holders == expected_agents, (
        f"{verb_name} registered on {sorted(holders)}, expected {sorted(expected_agents)}"
    )


# --- ceiling + strict schema -------------------------------------------------


@pytest.mark.parametrize("name,tools", AGENT_TOOL_LISTS)
def test_within_strict_ceiling_and_strict_schema(name: str, tools: list) -> None:
    """Construct strict vendor tools; RawFunctionTool would opt out of schema while still occupying a tool slot."""
    assert len(tools) <= MAX_STRICT_TOOLS, f"{name} has {len(tools)} tools (ceiling {MAX_STRICT_TOOLS})"
    schemas = ToolContext(tools).parse_function_tools("openai", strict=True)
    assert {s["function"]["name"] for s in schemas} == {t.__name__ for t in tools}
    assert all(s["function"]["strict"] for s in schemas)
    for t in tools:
        assert is_function_tool(t) and not is_raw_function_tool(t), (
            f"{name}'s {getattr(t, '__name__', t)!r} is not a strict function tool"
        )


# --- message_event surface: verbs live over the seeded testcontainer DB ------


async def _seed_clean_player(player_id: str) -> None:
    """Seed a fresh player and clear the rows the verbs below write, so each run starts
    from a known-empty slate."""
    pool = await db.get_pool()
    await seed_player(pool, player_id=player_id)
    await pool.execute("DELETE FROM player_known_recipes WHERE player_id = $1", player_id)
    await pool.execute("DELETE FROM player_inventory WHERE player_id = $1", player_id)


async def test_message_event_learn_verb_over_db(reset_db_pool: str) -> None:
    await _seed_clean_player("player_m5_learn")
    ctx = make_context(player_id="player_m5_learn")

    learned = json.loads(await _learn_recipe_impl(ctx, "wooden_club", "npc_teaching"))
    assert learned["learned"] == "wooden_club"
    assert learned["known_count"] == 1

    pool = await db.get_pool()
    rows = await pool.fetchval(
        "SELECT COUNT(*) FROM player_known_recipes WHERE player_id = $1 AND recipe_id = $2",
        "player_m5_learn",
        "wooden_club",
    )
    assert rows == 1


async def test_message_event_transact_verb_over_db(reset_db_pool: str) -> None:
    """Read the item id from seeded content rather than pinning a particular fixture id."""
    pool = await db.get_pool()
    item_row = await pool.fetchrow("SELECT id FROM items LIMIT 1")
    assert item_row is not None, "no items seeded in the testcontainer"
    item_id = item_row["id"]

    await _seed_clean_player("player_m5_transact")
    ctx = make_context(player_id="player_m5_transact")

    gained = json.loads(await _transact_impl(ctx, item_id, 3, "capstone"))
    assert gained["action"] == "added"
    assert gained["quantity"] == 3
    after_gain = await pool.fetchval(
        "SELECT (data->>'quantity')::int FROM player_inventory WHERE player_id = $1 AND item_id = $2",
        "player_m5_transact",
        item_id,
    )
    assert after_gain == 3

    # Negative delta decrements by magnitude (quantity-aware), not a full-stack delete.
    await _transact_impl(ctx, item_id, -1, "")
    after_loss = await pool.fetchval(
        "SELECT (data->>'quantity')::int FROM player_inventory WHERE player_id = $1 AND item_id = $2",
        "player_m5_transact",
        item_id,
    )
    assert after_loss == 2
