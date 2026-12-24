import json
from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from acceptance.combat_harness_helpers import fresh_session, pos
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.gnasher_harness import GnasherHarness

import db_queries
from combat_spatial import require_spatial
from session_data import CombatParticipant, CombatState

STRIKE = "warrior_opportunity_strike"
MOVER = "bandit"


@pytest.fixture
async def fight(reset_db_pool: str, request: pytest.FixtureRequest) -> AsyncIterator[GnasherHarness]:
    harness = GnasherHarness()
    try:
        creature = getattr(request, "param", MOVER)
        await harness.prepare((10, 6, 6) if creature == "party" else (10, 6), companion=None)
        warrior, target, *_ = harness.players
        creature = MOVER if creature == "party" else creature
        harness.encounter_id = f"opportunity_{uuid4().hex}"
        harness.owns_template = True
        template = {
            "id": harness.encounter_id,
            "name": "Roadside ambush",
            "description": "A boot scrapes gravel.",
            "difficulty": "hard",
            "recommended_party_level": 6,
            "enemies": [
                {"id": MOVER, "creature_id": creature, "role": "standard"},
                {"id": "lookout", "creature_id": "bandit", "role": "standard"},
            ],
            "scene_placement": {
                "party_start": pos(0),
                "companion_start": pos(0),
                "actors": {MOVER: pos(3), "lookout": pos(-30)},
                "zones": {},
                "locations": {},
            },
        }
        await harness.pool.execute(
            "INSERT INTO encounter_templates (id, data) VALUES ($1,$2::jsonb)",
            harness.encounter_id,
            json.dumps(template),
        )
        harness.roster = (
            await harness.command("enter_mode", {"mode": "combat", "encounter_id": harness.encounter_id})
        )["participants"]
        state = await harness.reload()
        require_spatial(state)["positions"].update({warrior: pos(0), target: pos(25)})
        participant(state, warrior).enhancers.append("extra_attack")
        if len(harness.players) == 3:
            require_spatial(state)["positions"][harness.players[2]] = pos(6)
        await harness.persist()
        yield harness
    finally:
        await harness.close()


def participant(state: CombatState, actor: str) -> CombatParticipant:
    found = state.get_participant(actor)
    assert found is not None
    return found


async def declare_attack(fight: GnasherHarness, *, composite: bool = False) -> None:
    target = fight.players[1]
    mover = next(row for row in fight.roster if row["id"] == MOVER)
    if composite:
        action = next(row for row in mover["executable_actions"] if row["kind"] == "multiattack")
        attack = {
            "kind": "multiattack",
            "actor_id": MOVER,
            "action": action["id"],
            "strikes": [
                {"action": strike["action"], "target_id": target, "held_item_id": ""} for strike in action["strikes"]
            ],
        }
    else:
        attack = {
            "quick_fingers_mode": "",
            "quick_fingers_item": "",
            "kind": "attack",
            "actor_id": MOVER,
            "target_id": target,
            "action": mover["executable_actions"][0]["id"],
            "held_item_id": "",
            "rider": "",
            "reshape": [],
        }
    await fight.command(
        "declare_phase",
        {
            "declarations": [
                attack,
                *({"kind": "defend", "actor_id": actor, "reshape": []} for actor in (*fight.players, "lookout")),
            ]
        },
    )


async def advance_to_departure(fight: GnasherHarness, *, composite: bool = False) -> dict:
    await declare_attack(fight, composite=composite)
    await fight.command("resolve_phase", {})
    return await fight.command("resolve_phase", {})


async def reconnect(fight: GnasherHarness) -> None:
    members = fight.sd.party.members[1:]
    await fresh_session(fight, await fight.reload())
    fight.sd.party.members.extend(members)


async def activate_as(fight: GnasherHarness, actor: str, *, error: bool = False) -> str:
    fight.model.commands.append(("activate", {"id": STRIKE}))
    with fight.sd._bind_authenticated_actor(actor, 1, lambda *_: None):
        await fight.session.run(user_input="Execute the next command.")
    receipt = list(fight.model.receipts.values())[-1]
    assert receipt.name == "activate" and receipt.is_error is error, receipt.output
    return receipt.output


async def stamina(actor: str) -> int:
    row = await db_queries.get_player(actor)
    assert row is not None
    return row["stamina"]["current"]
