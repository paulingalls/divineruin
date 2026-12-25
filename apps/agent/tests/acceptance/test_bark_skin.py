# proof-family: combat
import json
from collections.abc import AsyncIterator
from unittest.mock import patch
from uuid import uuid4

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.combat_harness_helpers import pos
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_guardian_intercept import BANDIT, INTERCEPT, SWORD, pools, tool_receipt
from acceptance.test_opportunity_strike import participant
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_slippery_restrain import strike

import character_spells
import combat_spatial
import db_mutations_concentration
import db_queries
from declarations import DEFEND_AC_BONUS

BARKWALKER = "barkwalker"
SLAM = "Slam"
SPELL = "arcane_fly"
LIBRARY_BARK_SKIN = "primal_bark_skin"


@pytest.fixture
async def fight(reset_db_pool: str, scenario: str) -> AsyncIterator[GnasherHarness]:
    harness = GnasherHarness()
    try:
        await harness.prepare((6, 6), companion=None)
        target, ally = harness.players
        archetypes = {"druid": "druid", "library_reload": "beastmaster"}
        classes = (archetypes.get(scenario, "warden"), "guardian" if scenario == "intercept" else "mage")
        for actor, archetype in zip(harness.players, classes, strict=True):
            await harness.pool.execute(
                "UPDATE players SET data = jsonb_set(data, '{class}', $2::jsonb) WHERE player_id = $1",
                actor,
                json.dumps(archetype),
            )
        if scenario == "library_reload":
            await character_spells.record_learned(target, LIBRARY_BARK_SKIN, "discovery", conn=harness.pool)
        if scenario in ("reload", "library_reload"):
            await harness.pool.execute(
                "UPDATE players SET data=jsonb_set(data,'{divine_favor}',$2::jsonb) WHERE player_id=$1",
                target,
                '{"patron":"kismet","level":0,"max":100,"last_whisper_level":0}',
            )
            harness.sd.concentration.spell_id = SPELL
            await db_mutations_concentration.update_player_concentration(target, SPELL, conn=harness.pool)

        harness.encounter_id = f"bark_{uuid4().hex}"
        harness.owns_template = True
        template = {
            "id": harness.encounter_id,
            "name": "Forest edge",
            "description": "A branch snaps.",
            "difficulty": "hard",
            "recommended_party_level": 6,
            "enemies": [
                {"id": BANDIT, "creature_id": BANDIT, "role": "standard"},
                {"id": BARKWALKER, "creature_id": "corrupted_barkwalker", "role": "standard"},
            ],
            "scene_placement": {
                "party_start": pos(0),
                "companion_start": pos(0),
                "actors": {BANDIT: pos(-5), BARKWALKER: pos(0, 5)},
                "zones": {},
                "locations": {},
            },
        }
        await harness.pool.execute(
            "INSERT INTO encounter_templates (id, data) VALUES ($1,$2::jsonb)",
            harness.encounter_id,
            json.dumps(template),
        )
        await harness.command("enter_mode", {"mode": "combat", "encounter_id": harness.encounter_id})
        state = await harness.reload()
        if scenario == "library_reload":
            state.terrain = "forest"
        combat_spatial.require_spatial(state)["positions"].update({target: pos(0), ally: pos(5)})
        defender = participant(state, target)
        defender.ac = (24 if scenario == "natural" else 20) - DEFEND_AC_BONUS
        if scenario == "lethal":
            defender.hp_current = 3
            sword = next(action for action in participant(state, BANDIT).action_pool if action["name"] == SWORD)
            sword["bonus_damage"] = {"dice": "1d6", "damage_type": "necrotic"}
        for actor, initiative in ((BANDIT, 30), (BARKWALKER, 29)):
            participant(state, actor).initiative = initiative
        state.initiative_order = [BANDIT, BARKWALKER, target, ally]
        await harness.persist()
        yield harness
    finally:
        await harness.close()


async def declare(fight: GnasherHarness, *attackers: str) -> None:
    target = fight.players[0]
    actions = {BANDIT: SWORD, BARKWALKER: SLAM}
    await fight.command(
        "declare_phase",
        {
            "declarations": [
                strike(actor, target, actions[actor])
                if actor in attackers
                else {"reshape": [], "kind": "defend", "actor_id": actor}
                for actor in [BANDIT, BARKWALKER, *fight.players]
            ]
        },
    )


def attack_face(fight: GnasherHarness, actor: str, margin: int) -> tuple[int, int, int]:
    state = fight.sd.combat_state
    assert state is not None
    ac = participant(state, fight.players[0]).ac + DEFEND_AC_BONUS
    action_name = SWORD if actor == BANDIT else SLAM
    action = next(action for action in participant(state, actor).action_pool if action["name"] == action_name)
    return ac + margin - action["to_hit"], ac + margin, ac


async def keep_original(fight: GnasherHarness, offer: dict) -> dict:
    return await fight.command(
        "activate", {"id": "kismet_fates_thread", "offer_id": offer["offer_id"], "keep": "original"}
    )


async def opening(fight: GnasherHarness, expected_roll: tuple[int, int, int]) -> tuple[dict, dict]:
    for _ in range(4):
        result = await fight.command("resolve_phase", {})
        if "fate_offer" in result:
            assert result["fate_offer"]["roller_id"] == BANDIT
            result = await keep_original(fight, result["fate_offer"])
        if window := result["next"]["waiting_on"]:
            assert window["stage"] == "post_roll" and "on_hit" in window["triggers"], window
            head = (await fight.reload()).held_actions[0]
            original = head["roll"]["attack_result"]
            assert original["hit"]
            face, total, ac = expected_roll
            assert (original["roll"], original["attack_total"], head["roll"]["effective_ac"]) == (face, total, ac)
            assert original["attack_modifier"] == total - face
            return window, original
    raise AssertionError("no post-roll hit window")


async def focus(fight: GnasherHarness) -> int:
    row = await db_queries.get_player(fight.players[0])
    assert row is not None
    return row["focus"]["current"]


async def spend(fight: GnasherHarness, window: dict, archetype: str = "warden") -> str:
    (ability_id,) = [r["id"] for r in window["reactions"] if r["id"] == f"{archetype}_bark_skin"]
    before = await focus(fight)
    await fight.command("activate", {"id": ability_id})
    assert await focus(fight) == before - 2
    state = await fight.reload()
    assert state.reactions_available[fight.players[0]]["window_id"] == window["window_id"]
    return ability_id


def blow(packets: list[dict], actor: str = BANDIT) -> dict:
    (packet,) = [p for p in packets if p["actor_id"] == actor and "hit" in p]
    return packet


def effect(packets: list[dict], ability_id: str) -> str | None:
    (packet,) = [p for p in packets if p.get("ability_id") == ability_id]
    return packet["mechanical_effect"]


@pytest.mark.parametrize(("scenario", "margin"), [("lethal", 0), ("plain", 1), ("druid", 1), ("intercept", 1)])
async def test_turn_hit(fight: GnasherHarness, scenario: str, margin: int) -> None:
    before = await pools(fight)
    expected = attack_face(fight, BANDIT, margin)
    face, total, ac = expected
    await declare(fight, BANDIT)
    with (
        patch("check_resolution.dice_roll", return_value=_d20(face)) as dice,
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(7)),
    ):
        window, original = await opening(fight, expected)
        if scenario == "lethal":
            assert original["target_killed"] and original["context"] == "killing_blow"
            assert original["bonus_damage"] == 7
        ability_id = await spend(fight, window, "druid" if scenario == "druid" else "warden")
        if scenario == "intercept":
            assert any(r["id"] == INTERCEPT for r in window["reactions"])
            receipt = await tool_receipt(fight, fight.players[1], "activate", {"id": INTERCEPT})
            assert not receipt.is_error, receipt.output
        packets = await fight.drain()
        assert dice.call_count == 1

    attack = blow(packets)
    assert (attack["roll"], attack["attack_total"], attack["target_ac"], attack["hit"]) == (face, total, ac + 2, False)
    assert attack["damage"] == attack["bonus_damage"] == attack["rider_damage"] == 0
    assert not attack["target_fallen"] and attack["context"] != "killing_blow"
    assert await pools(fight) == before
    assert not participant(await fight.reload(), fight.players[0]).is_dead
    assert effect(packets, ability_id) == "round_ac_bonus"
    if scenario == "intercept":
        assert effect(packets, INTERCEPT) is None
