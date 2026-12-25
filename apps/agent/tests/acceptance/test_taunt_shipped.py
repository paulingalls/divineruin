# proof-family: combat
"""Shipped content coverage for taunt."""

from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _damage_die
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS, pos
from acceptance.test_architect_fight import enter as enter_architect
from acceptance.test_self_buff_electives import declare, defend, receipt
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory

import combat_spatial
import conditions
import db_queries
from condition_catalog import TAUNTED

pytestmark = pytest.mark.pack_acceptance


async def test_taunt_keeps_queued_reshape_and_its_original_target(reset_db_pool: str) -> None:
    walk = GnasherHarness()
    try:
        await walk.prepare((20, 20), companion=None, location=WORKS)
        state = await enter_architect(walk)
        target, taunter = walk.players
        encounter = state.family_records["architect"]
        assert encounter is not None
        owner_id = encounter["owner_id"]
        wall = encounter["structure_ids"][0]
        combat_spatial.place(state, owner_id, pos(0))
        combat_spatial.place(state, target, pos(20, 11))
        combat_spatial.place(state, taunter, pos(10))
        await walk.persist()
        before = await db_queries.get_player(target)
        assert before is not None
        await declare(
            walk,
            defend(target),
            defend(taunter),
            {
                "quick_fingers_mode": "",
                "quick_fingers_item": "",
                "kind": "attack",
                "actor_id": owner_id,
                "target_id": target,
                "action": "Geometry Strike",
                "held_item_id": "",
                "rider": "",
                "reshape": [{"kind": "move_wall", "wall_id": wall, "start": pos(20, 15), "end": pos(38, 15)}],
            },
        )
        state = await walk.reload()
        owner = state.get_participant(owner_id)
        assert owner is not None
        owner.conditions = conditions.apply_condition(owner.conditions, TAUNTED, source=taunter, duration=2)
        await walk.persist()
        with patch("dice.roll", return_value=_damage_die(12)):
            result = receipt(await walk.drain(), owner_id)
        assert result.get("reshape") == [{"kind": "move_wall", "section_id": wall}], result
        after = await db_queries.get_player(target)
        assert after is not None and after["hp"]["current"] < before["hp"]["current"]
    finally:
        await walk.close()
