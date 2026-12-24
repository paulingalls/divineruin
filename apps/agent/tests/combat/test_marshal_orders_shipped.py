from types import SimpleNamespace
from unittest.mock import patch

import pytest
from combat.test_marshal_orders import DIRECT, declare, enter, pools
from combat.test_marshal_orders import marshal as marshal
from combat.test_marshal_orders import mock_combat_agent_factory as mock_combat_agent_factory

import abilities
import db_queries

# These negative controls exclude an available Kismet rally effect.
pytestmark = pytest.mark.pack_acceptance


async def test_direct_strike_activation_outside_combat(marshal) -> None:
    from _kismet_fate_fixtures import game_tools
    from acceptance.test_architect_terrain import set_favor
    from test_encounter_facts_damage import dice

    from check_tools import check

    harness = await marshal(2)
    await set_favor(harness, "kismet", 40)
    await harness.pool.execute(
        """UPDATE players SET data=data || '{"patron_gifts":{"kismet_fates_thread":{"spent":true},
        "kismet_lucky":{"spent":true}}}'::jsonb WHERE player_id=$1""",
        harness.players[0],
    )
    actor = harness.players[0]
    before = await db_queries.get_player(actor)
    assert before is not None
    ability = abilities.get_ability(DIRECT)
    assert await harness.command("activate", {"id": DIRECT}) == dict(
        effect=ability.effect,
        narration_cue=ability.narration_cue,
        deducted={"stamina": 0, "focus": 2},
        variable_cost=None,
    )
    after = await db_queries.get_player(actor)
    assert after is not None
    assert pools(after) == {"focus": pools(before)["focus"] - 2, "stamina": pools(before)["stamina"]}
    assert after.get("conditions") == before.get("conditions")
    assert harness.sd.combat_state is None
    with dice(10):
        rolled = await game_tools(harness.sd, check)(
            "check", roll={"kind": "save", "save_type": "wisdom", "dc": 11, "effect_on_fail": "shaken"}
        )
    assert "rally_bonuses" not in rolled


async def test_direct_strike_is_wasted_if_earlier_ally_kills_foe(marshal) -> None:
    from acceptance.test_architect_terrain import set_favor

    harness = await marshal(2)
    await set_favor(harness, "kismet", 40)
    actor_id = harness.players[0]
    await harness.pool.execute(
        """UPDATE players SET data=data || '{"patron_gifts":{"kismet_fates_thread":{"spent":true},
        "kismet_lucky":{"spent":true}}}'::jsonb WHERE player_id=$1""",
        actor_id,
    )
    await enter(harness)
    actor, ally, _ = harness.players
    foe = harness.enemies[0]
    state = await harness.reload()
    state.get_participant(foe).hp_current = 1
    state.spatial["positions"][ally] = {"x": 0, "y": 0, "z": 0}
    state.spatial["positions"][foe] = {"x": 5, "y": 0, "z": 0}
    await harness.persist()
    before = await db_queries.get_player(actor)
    await declare(
        harness,
        DIRECT,
        [ally, foe],
        attack=dict(
            kind="attack",
            actor_id=ally,
            action="Longsword",
            target_id=foe,
            held_item_id="",
            rider="",
            reshape=[],
            quick_fingers_mode="",
            quick_fingers_item="",
        ),
    )
    with (
        patch("check_resolution.dice_roll", return_value=SimpleNamespace(total=16)),
        patch("check_resolution_attack.dice_roll", return_value=SimpleNamespace(total=4)),
    ):
        packets = (await harness.command("resolve_phase", {}))["packets"]
    assert packets[0]["actor_id"] == ally and packets[0]["hit"]
    assert (await harness.reload()).get_participant(foe).is_fallen
    receipt = packets[1]
    assert receipt["actor_id"] == actor and receipt["resolved"] is False and "standing foe" in receipt["reason"]
    assert await db_queries.get_player(actor) == before
    facts = (await harness.reload()).encounter_facts
    assert facts["rally_pending"] == {} and "kismet_moment_to_rally" not in facts["once_spent"]
