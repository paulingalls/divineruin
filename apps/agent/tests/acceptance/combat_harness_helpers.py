"""Shared commands and fixtures for combat test sessions."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from livekit.agents import Agent, AgentSession

from combat_agent import CombatAgent
from combat_state import CombatState
from db_mutations_resonance import read_player_resonance
from mode_tools import enter_mode
from query_tools import query_info
from scene_tools import enter_location
from session_data import SessionData

if TYPE_CHECKING:
    from acceptance.gnasher_harness import GnasherHarness


async def favor(fight: GnasherHarness) -> None:
    await fight.pool.execute(
        "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
        fight.players[0],
        '{"divine_favor":{"patron":"kismet","level":40,"max":100}}',
    )


@pytest.fixture(autouse=True)
def isolated_content_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"architect_{uuid4().hex}:")


def pos(x: float, y: float = 0, z: float = 0) -> dict[str, float]:
    return {"x": x, "y": y, "z": z}


async def set_favor(fight: GnasherHarness, patron: str, level: int) -> None:
    await fight.pool.execute(
        "UPDATE players SET data = jsonb_set(data, '{divine_favor}', $2::jsonb) WHERE player_id = $1",
        fight.players[0],
        json.dumps({"patron": patron, "level": level, "max": 100}),
    )


@pytest.fixture
def mock_combat_agent_factory() -> None:
    return None


async def declare(harness: GnasherHarness, *, actor_id: str | None = None, error: bool = False, **action: Any) -> Any:
    return await harness.command(
        "declare_phase", {"declarations": [{"actor_id": actor_id or harness.players[0], **action}]}, error=error
    )


def strike(target: str, *, action: str = "Longsword") -> dict[str, Any]:
    return dict(
        reshape=[],
        kind="attack",
        action=action,
        target_id=target,
        held_item_id="",
        rider="",
        quick_fingers_mode="",
        quick_fingers_item="",
    )


async def fresh_session(harness: GnasherHarness, state: CombatState | None = None) -> None:
    companion = harness.sd.companion
    await harness.session.aclose()
    if harness.sd.background is not None:
        await harness.sd.background.stop()
    harness.sd = SessionData(
        player_id=harness.players[0], location_id=harness.sd.location_id, room=harness.sd.room, combat_state=state
    )
    harness.sd.companion = companion
    resonance = await read_player_resonance(harness.players[0])
    member = harness.sd.member_state(harness.players[0])
    member.resonance.current = resonance["current"]
    member.resonance.flickering_bonus = resonance["flickering_bonus"]
    harness.session = AgentSession(llm=harness.model, max_tool_steps=5, userdata=harness.sd)
    agent = (
        CombatAgent()
        if state is not None
        else Agent(instructions="Execute the command.", tools=[enter_mode, query_info, enter_location])
    )
    await harness.session.start(agent)
