import json
from functools import partial

import asyncpg
import pytest
from _kismet_fate_fixtures import game_tools
from _training_cycle_fixtures import reach_midpoint, start_program, training_location
from acceptance.seeds import seed_player
from livekit.agents import AgentSession
from sample_fixtures import make_context
from test_kindra_gift import _live_party

from background_process import BackgroundProcess
from crafting_tools import _query_available_workspaces_impl
from dispatch_agent import DispatchAgent
from query_tools import _query_info_impl
from training_rules import load_training_activity_types
from training_tools import _query_training_programs_impl

from . import guest_context, module, player_by_id, seam


@pytest.mark.asyncio
async def test_query_info_training_uses_guest_learning_progress():
    context, actor = guest_context()
    queries = module(get_player=None)
    queries.get_player.side_effect = player_by_id
    library = module(get_known=[], list_learning_progress=None)
    library.list_learning_progress.side_effect = lambda player_id: (
        [{"spell_id": "guest_spell", "cycles_completed": 1}] if player_id == "player_2" else []
    )
    handler = seam(
        _query_training_programs_impl=partial(
            _query_training_programs_impl,
            queries_mod=queries,
            character_spells_mod=library,
            db_content_mod=module(
                list_training_programs=[{"id": "combat_basics", "training_activity_type": "technique_base"}]
            ),
        )
    )
    with actor:
        result = json.loads(await _query_info_impl(context, "training_programs", training_mod=handler))
    assert result["spell_learning_progress"][0]["spell_id"] == "guest_spell"


async def test_guest_midpoint_reaches_dispatch_instructions(dev_db_pool: asyncpg.Pool) -> None:
    host, guest = "player_training_warm_host", "player_training_warm_guest"
    location = training_location()
    userdata = make_context(host, location_id=location, party_member_ids=[guest]).userdata
    lifecycle = None
    session = AgentSession(userdata=userdata)
    dispatch = DispatchAgent()
    session.update_agent(dispatch)
    background = BackgroundProcess(session, userdata)
    try:
        for player in (host, guest):
            await seed_player(dev_db_pool, player_id=player, location_id=location)
        lifecycle = _live_party(userdata, host, guest)
        await load_training_activity_types()
        host_start = await start_program(host)
        host_cycle = host_start["activity_id"]
        call = game_tools(userdata, agent=dispatch)
        generation = await lifecycle.authorize(guest)
        assert generation is not None
        with userdata._bind_authenticated_actor(guest, generation, lifecycle.require_authorized):
            started = await call("begin_activity", activity={"kind": "training", "program_id": "combat_basics"})
        cycle = started["activity_id"]
        waiting = await reach_midpoint(dev_db_pool, cycle)

        await background.refresh_companion_context()
        host_section = (
            f"Player {host}\nACTIVE TRAINING\n- {host_start['program_name']} (id: {host_cycle}) — running_first_half"
        )
        instructions = dispatch.instructions
        assert isinstance(instructions, str)
        assert host_section in instructions
        assert f"Player {guest}\nACTIVE TRAINING" in instructions
        lines = instructions.splitlines()
        index = lines.index(f"Player {guest}")
        assert lines[index + 1 : index + 4] == [
            "ACTIVE TRAINING",
            f"- {started['program_name']} (id: {cycle}) — awaiting_decision",
            f"  Midpoint decision needed: {waiting['data']['decision_prompt']}",
        ]
        for option in waiting["data"]["decision_options"]:
            assert f"{option['label']} ({option['id']})" in lines[index + 4]

        lifecycle.mark_departed(guest)
        await background.refresh_companion_context()
        instructions = dispatch.instructions
        assert isinstance(instructions, str)
        assert cycle not in instructions
        assert host_section in instructions
    finally:
        await session.aclose()
        if lifecycle is not None:
            await lifecycle.aclose()
        await dev_db_pool.execute("DELETE FROM players WHERE player_id = ANY($1)", [host, guest])


@pytest.mark.asyncio
async def test_query_info_workspaces_uses_guest_access_and_quote():
    context, actor = guest_context()
    queries = module(
        read_workspace_access=None,
        get_npcs_at_location=[{"id": "grimjaw"}],
        get_npc_disposition=None,
    )
    queries.read_workspace_access.side_effect = lambda player_id, *_, **__: (
        ["field", "laboratory"] if player_id == "player_2" else ["field"]
    )
    queries.get_npc_disposition.side_effect = lambda _npc, player_id, **_: (
        "trusted" if player_id == "player_2" else "neutral"
    )
    crafting = seam(
        _query_available_workspaces_impl=partial(
            _query_available_workspaces_impl,
            queries_mod=queries,
            crafting_queries_mod=queries,
            relationship_queries_mod=queries,
            content_mod=module(
                get_location={"id": "accord_guild_hall", "settlement_tier": "city", "tags": ["forge", "laboratory"]},
                get_npc=None,
            ),
            pricing_mod=module(get_economy_pricing={"disposition_multipliers": {"friendly": 0.8, "trusted": 0.6}}),
        )
    )
    with actor:
        result = json.loads(await _query_info_impl(context, "workspaces", "grimjaw", crafting_mod=crafting))
    assert result["accessible"] == ["field", "laboratory"]
    assert result["disposition"] == "trusted"
