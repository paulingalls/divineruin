import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from itertools import chain, repeat
from unittest.mock import patch
from uuid import uuid4

from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.combat_harness_helpers import pos
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_opportunity_strike import participant
from acceptance.test_slippery_restrain import strike
from livekit.agents.llm import FunctionCallOutput, FunctionTool

import combat_spatial
import db
import db_mutations
import db_mutations_concentration
import db_queries
from combat_structures import add_wall
from combat_turn import resolve_phase

INTERCEPT = "guardian_intercept"
BANDIT = "bandit"
SWORD = "Short Sword"
SHIELD = "guardian_retaliating_shield"
SHIELD_ITEM = "thornveld_guardian_shield"
ARMOR = "chain_mail"
SPELL = "arcane_fly"


@asynccontextmanager
async def intercept_fight(
    scenario: str, *, immediate: bool = False, wall: tuple[str, str, str] | None = None
) -> AsyncIterator[MawlingHarness]:
    harness = MawlingHarness()
    try:
        await harness.prepare((3, 6, 3), companion=None)
        guardian, ally, other = harness.players
        followup = scenario in ("followup", "duplicate_followup")
        for actor, class_ in zip(
            harness.players,
            (
                "guardian",
                "guardian" if scenario in ("self", "shield") else "rogue",
                "guardian" if scenario.startswith("duplicate") else "mage",
            ),
            strict=True,
        ):
            await harness.pool.execute(
                "UPDATE players SET data = jsonb_set(data, '{class}', $2::jsonb) WHERE player_id = $1",
                actor,
                json.dumps(class_),
            )
        if scenario == "shield":
            for actor in (guardian, ally):
                for item in (SHIELD_ITEM, ARMOR):
                    await harness.pool.execute(
                        "INSERT INTO player_inventory (player_id,item_id,data) VALUES ($1,$2,$3::jsonb)",
                        actor,
                        item,
                        '{"equipped":true,"current_hits":25}',
                    )
        if scenario == "concentration":
            for actor in (guardian, ally):
                harness.sd.member_state(actor).concentration.spell_id = SPELL
                await db_mutations_concentration.update_player_concentration(actor, SPELL, conn=harness.pool)
        harness.encounter_id = f"intercept_{uuid4().hex}"
        harness.owns_template = True
        enemies = [BANDIT, "lookout"] if followup else [BANDIT]
        template = {
            "id": harness.encounter_id,
            "name": "Roadside ambush",
            "description": "A boot scrapes gravel.",
            "difficulty": "hard",
            "recommended_party_level": 3,
            "enemies": [{"id": actor, "creature_id": BANDIT, "role": "standard"} for actor in enemies],
            "scene_placement": {
                "party_start": pos(0),
                "companion_start": pos(0),
                "actors": {BANDIT: pos(-5), **({"lookout": pos(0, 5)} if followup else {})},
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
        if immediate:
            # Register the underlying verb to exercise settlement without Fate's tool wrapper.
            agent = harness.session.current_agent
            await agent.update_tools(
                [
                    resolve_phase if isinstance(tool, FunctionTool) and tool.id == "resolve_phase" else tool
                    for tool in agent.tools
                ]
            )
        state = await harness.reload()
        combat_spatial.require_spatial(state)["positions"].update(
            {guardian: pos(6 if scenario == "range" else 5), ally: pos(0), other: pos(0, -5)}
        )
        if scenario == "resistance":
            participant(state, guardian).damage_affinities = {"resistant": ["slashing"]}
        if scenario == "temp":
            participant(state, guardian).hp_current = 4
            participant(state, guardian).temp_hp = 5
            async with db.transaction() as conn:
                await db_mutations.update_player_temp_hp(guardian, 5, conn=conn)
        bandit = participant(state, BANDIT)
        sword = next(action for action in bandit.action_pool if action["name"] == SWORD)
        if scenario == "grapple":
            sword["properties"] = [*sword.get("properties", []), "grapple"]
        if scenario == "condition":
            sword.update(applies_condition="frightened", save="wisdom", dc=12)
        if scenario == "critical":
            participant(state, guardian).attributes["constitution"] = 20
            participant(state, ally).attributes["constitution"] = 10
            sword["critical_save"] = {"applies_condition": "hollowed", "save": "CON", "dc": 8, "stage": 1}
        if scenario == "prepared":
            bandit.pending_preparation = {"on_hit": {"applies_condition": "poisoned", "duration": 3}}
        if followup:
            bandit.initiative = 30
            participant(state, "lookout").initiative = 29
            state.initiative_order = [BANDIT, "lookout", *harness.players]
        target = ally
        if wall is not None:
            target, name, kind = wall
            add_wall(state, target, name, pos(0, -4), pos(0, 4), kind=kind)
        await harness.persist()
        await harness.command(
            "declare_phase",
            {
                "declarations": [
                    *(strike(actor, target, SWORD) for actor in enemies),
                    *({"reshape": [], "kind": "defend", "actor_id": p} for p in harness.players),
                ]
            },
        )
        with (
            patch(
                "check_resolution.dice_roll",
                side_effect=chain(
                    [_d20(20 if scenario == "critical" else 17)],
                    repeat(_d20(4 if scenario in ("condition", "concentration", "critical") else 17)),
                ),
            ),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(7)),
        ):
            yield harness
    finally:
        await harness.close()


async def pools(fight: MawlingHarness) -> list[tuple[int, int]]:
    state = await fight.reload()
    pools = []
    for actor in fight.players:
        player = participant(state, actor)
        row = await db_queries.get_player(actor)
        assert row is not None
        pools.append((player.hp_current, player.temp_hp))
        assert pools[-1] == (row["hp"]["current"], row.get("temp_hp", 0))
    return pools


async def opening(fight: MawlingHarness) -> dict:
    for _ in range(4):
        result = await fight.command("resolve_phase", {})
        if window := result["next"]["waiting_on"]:
            assert "on_ally_hit" in window["triggers"], window
            return window
    raise AssertionError("the held hit never opened a reaction window")


async def tool_receipt(fight: MawlingHarness, actor: str, name: str, arguments: dict) -> FunctionCallOutput:
    fight.model.commands.append((name, arguments))
    with fight.sd._bind_authenticated_actor(actor, 1, lambda *_: None):
        await fight.session.run(user_input="Execute the next command.")
    receipt = list(fight.model.receipts.values())[-1]
    assert receipt.name == name
    return receipt


async def activate(fight: MawlingHarness, actor: str) -> FunctionCallOutput:
    return await tool_receipt(fight, actor, "activate", {"id": INTERCEPT})


def blows(packets: list[dict]) -> list[dict]:
    return [p for p in packets if p["actor_id"] in (BANDIT, "lookout") and p.get("hit")]
