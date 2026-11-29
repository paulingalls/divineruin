import json
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import patch

from _patron_engine_fixtures import configure
from acceptance._capstone_helpers import _build_state, _d20, _enemy
from livekit.agents.llm import FunctionCall, FunctionTool, RawFunctionTool
from livekit.agents.llm.utils import prepare_function_arguments
from livekit.agents.voice import AgentSession, RunContext, SpeechHandle
from test_aelora_gift import _live_party
from weapon_fixtures import DAGGER

import db_mutations
from activate_tools import activate
from base_agent import BaseGameAgent
from combat_death_save import request_death_save
from combat_turn import declare_phase, resolve_phase

STEALTH = {
    "kind": "skill",
    "synergy_context": "none",
    "skill": "stealth",
    "difficulty": "moderate",
    "context_description": "Hide from the guard",
    "hearing_only": False,
}


async def seat_follower(world, *, archetype="mage", **fields):
    await configure(world, "zhael", archetype, **fields)


@asynccontextmanager
async def fate_party(world):
    lifecycle = _live_party(world.ctx.userdata, *world.ids)
    try:
        yield lifecycle
    finally:
        await lifecycle.aclose()


def fate_combat_tools(session, state):
    session.combat_state = state
    return game_tools(session, declare_phase, resolve_phase, activate)


async def open_offer(call, tool, *, kind, roller, **arguments):
    receipt = await call(tool, **arguments)
    offer = receipt["fate_offer"]
    assert (offer["roll_kind"], offer["roller_id"]) == (kind, roller)
    return receipt, offer


async def keep_original(call, offer):
    return await call("activate", id="zhael_fates_thread", offer_id=offer["offer_id"], keep="original")


def roll_faces(*faces: int, target: str = "check_resolution.dice_roll"):
    return patch(target, side_effect=[_d20(face) for face in faces])


async def stealth_uses(world, player_id):
    return await world.pool.fetchval(
        "SELECT use_counter FROM skill_advancement WHERE player_id=$1 AND skill_id='stealth'", player_id
    )


@asynccontextmanager
async def fallen_fate_roller(world, **fields):
    await seat_follower(world, hp={"current": 0, "max": 20}, **fields)
    pid = world.ids[0]
    session = world.ctx.userdata
    state = _build_state(pid, pid, [_enemy("foe", 30)])
    faller = state.get_participant(pid)
    assert faller is not None
    faller.hp_current, faller.is_fallen, faller.death_save_failures = 0, True, 2
    session.combat_state = state
    try:
        await db_mutations.save_combat_state(state.combat_id, state.to_dict())
        yield state, faller, game_tools(session, request_death_save, activate)
    finally:
        await db_mutations.delete_combat_state(state.combat_id)


def game_tools(session, *tools, agent=None):
    if agent is None:
        agent = BaseGameAgent(instructions="Resolve the roll.", tools=list(tools))
    live_session = AgentSession(userdata=session)
    live_session.update_agent(agent)
    registered = {tool.id: tool for tool in agent.tools}

    async def call(name, **arguments) -> Any:
        tool = registered[name]
        assert isinstance(tool, (FunctionTool, RawFunctionTool))
        function_call = FunctionCall(name=name, call_id=name, arguments=json.dumps(arguments))
        context = RunContext(session=live_session, speech_handle=SpeechHandle.create(), function_call=function_call)
        args, kwargs = prepare_function_arguments(fnc=tool, json_arguments=arguments, call_ctx=context)
        result = await tool(*args, **kwargs)
        if isinstance(result, tuple):
            agent, payload = result
            return agent, json.loads(payload)
        return json.loads(result)

    return call


def attack(actor_id, target_id, action=DAGGER["name"]):
    return {
        "reshape": [],
        "quick_fingers_mode": "",
        "quick_fingers_item": "",
        "kind": "attack",
        "actor_id": actor_id,
        "action": action,
        "target_id": target_id,
        "held_item_id": "",
        "rider": "",
    }


def defend(actor_id):
    return {
        "reshape": [],
        "kind": "defend",
        "actor_id": actor_id,
        "action": "defend",
        "targets": [],
        "argument_type": "",
    }
