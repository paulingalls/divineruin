# proof-family: combat
"""Refusals and atomic commit of Wild Shape."""

import json

import pytest
from acceptance._wild_shape_harness import ABILITY, SPELL, enter, prepare, updates
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_wild_shape import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_wild_shape import (
    walk as walk,
)


async def follow_thyra(walk: GnasherHarness, pid: str) -> None:
    await walk.pool.execute(
        "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
        pid,
        json.dumps({"divine_favor": {"patron": "thyra", "level": 40, "max": 100}, "temp_hp": 0}),
    )


@pytest.mark.parametrize(
    ("level", "form", "targets", "reason"),
    [
        (5, "dire_bear", [], "level 10"),
        (4, "grey_wolf", [], "level 5"),
        (5, "missing_beast", [], "missing_beast"),
        (5, "", [], "form id"),
        (5, "grey_wolf", ["bandit_1"], "only the caster"),
        (5, "grey_wolf", ["bandit_1", "bandit_2"], "only the caster"),
    ],
)
@pytest.mark.parametrize(("archetype", "action"), [("druid", ABILITY), ("warden", SPELL)])
async def test_invalid_selection(
    walk: GnasherHarness, level: int, form: str, targets: list[str], reason: str, archetype: str, action: str
) -> None:
    await prepare(walk, archetype, level)
    await enter(walk)
    before, events = await walk.snapshot(), updates(walk)
    result = await walk.command(
        "declare_phase",
        {
            "declarations": [
                {
                    "kind": "ability",
                    "actor_id": walk.players[0],
                    "action": action,
                    "targets": targets,
                    "argument_type": form,
                    "reshape": [],
                }
            ]
        },
        error=True,
    )
    assert await walk.snapshot() == before
    assert updates(walk) == events
    assert reason in result.lower()
