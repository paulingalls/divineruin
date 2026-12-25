# proof-family: combat
"""Inapplicable contexts through the registered check."""

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from _kismet_fate_fixtures import attack, game_tools
from _unbound_path_fixtures import world as world
from acceptance._enemy_opportunity_helpers import attack as equipped_attack
from acceptance._enemy_opportunity_helpers import declare
from acceptance.combat_harness_helpers import pos
from acceptance.synergy_discovery import discover
from acceptance.test_synergy_context import payload, setup_actor
from acceptance.test_valdris_oath_breach import dev_db_pool as dev_db_pool
from acceptance.test_valdris_oath_breach import oath_book, registered, swear
from acceptance.test_valdris_party_yield import yield_action
from acceptance.test_valdris_sanctuary import TEMPLE
from acceptance.test_valdris_witness import ACCUSED, entered
from aethos_clock_fixture import schedule_instant
from livekit.agents.llm import ToolError
from test_encounter_facts_damage import GOBLIN, OTHER, dice, fight, goblin_strike
from test_encounter_facts_heal import save as death_save
from test_kismet_marshal_rally_saves import MANUAL
from voice_condition_fixtures import participant

import db_mutations
import patron_synergy
from check_tools import check
from combat_death_save import request_death_save
from combat_spatial import require_spatial
from combat_support import _resolve_attack_packet
from dice import DiceResult
from mode_tools import enter_mode

pytestmark = pytest.mark.pack_acceptance


async def test_combat_skill_has_zero_receipt(world) -> None:
    async with fight(world, "valdris", archetype="paladin") as f:
        registered(f)
        oath = await swear(f.session)
        with dice(10):
            result = await f.call("check", roll=payload("skill", "religion", "justice_at_stake"))
        assert result["context_synergy"]["oath_justice"] == {
            "oath_id": oath["oath_id"],
            "context": "skill",
            "skill": "religion",
            "tag": "justice_at_stake",
            "modifier": 0,
            "reason": "in_combat",
        }


@pytest.mark.parametrize(
    "evidence,reason,modifier",
    [
        ("retaliation", "no_wrongdoer", 0),
        ("initiator", "no_wrongdoer", 0),
        ("other_participant", "no_wrongdoer", 0),
        ("broken_promise", "grievance", 2),
        ("injustice", "grievance", 2),
        ("yielded_ally", "yielded_ally", 2),
        ("breaking_oath", "breaking_oath", 0),
    ],
)
async def test_only_exact_recorded_wrongdoing_counts(world, evidence, reason, modifier) -> None:
    async with fight(world, "valdris", archetype="paladin", ally_hp=20) as f:
        registered(f)
        oath = await swear(f.session)
        if evidence != "breaking_oath":
            await f.round(attack(f.ally, GOBLIN), faces=(1,))
        if evidence in {"retaliation", "yielded_ally", "other_participant"}:
            if evidence == "yielded_ally":
                await f.round(yield_action(f.ally), faces=())
            await f.round(goblin_strike(OTHER if evidence == "other_participant" else GOBLIN, f.ally), faces=(1,))
        if evidence in {"broken_promise", "injustice", "breaking_oath"}:
            val = "injustice" if evidence == "breaking_oath" else evidence
            await db_mutations.set_player_flag(f.ally, f"grievance:{GOBLIN}", val)
        state = f.session.combat_state
        if evidence == "initiator":
            state.initiated_by = "enemies"
        participant(state, GOBLIN).ac = 6
        packets = await f.round(attack(f.hero, GOBLIN), faces=(6,))
        packet = next(p for p in packets if p["actor_id"] == f.hero)
        assert packet["oath_justice"] == {
            "oath_id": oath["oath_id"],
            "context": "attack",
            "target_id": GOBLIN,
            "modifier": modifier,
            "reason": reason,
        }
        assert packet["attack_total"] == 7 + modifier
        assert packet["hit"] is bool(modifier)
        if evidence == "breaking_oath":
            assert packet["oath_breach"]["oath_id"] == oath["oath_id"]
            assert (await oath_book(f.hero))["records"][0]["status"] == "broken"


@pytest.mark.parametrize(
    "present,held,target,modifier",
    [(True, False, ACCUSED, 2), (True, True, ACCUSED, 2), (False, False, ACCUSED, 0), (True, False, "cultist_2", 0)],
)
async def test_justice_testimony_uses_combat_entry(
    reset_db_pool, set_aethos_clock, rolls, present, held, target, modifier
):
    set_aethos_clock(schedule_instant(19, 59) if present else schedule_instant(20))
    async with entered(archetype="paladin", ally=True) as (h, _, _):
        hero, ally = h.players
        oath = await swear(h.sd)
        positions = require_spatial(await h.reload())["positions"]
        positions.update({hero: pos(0), ally: pos(0), target: pos(5)})
        for enemy in h.enemies:
            if enemy != target:
                positions[enemy] = pos(25)
        await h.persist()
        await declare(h, equipped_attack(ally, target, "Longsword"))
        with rolls({20: [1]}):
            await h.drain()

        set_aethos_clock(schedule_instant(20) if present else schedule_instant(5))
        await h.reload()
        if held:
            await h.pool.execute(
                "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
                ally,
                '{"divine_favor":{"patron":"kismet","level":0,"max":100}}',
            )
        await declare(h, equipped_attack(hero, target, "Longsword"))
        lifecycle = SimpleNamespace(is_live=h.players.__contains__)
        with patch.object(h.sd, "multiplayer_owner", SimpleNamespace(lifecycle=lifecycle)), rolls({20: [8], 8: 4}):
            if held:
                result = await h.command("resolve_phase", {})
                offer = result["fate_offer"]
                assert (offer["roller_id"], offer["eligible_followers"], offer["total"]) == (hero, [ally], 13)
                await h.reload()
                kept = await h.command("query_info", {"kind": "patron"})
                packets = (
                    kept["settled_fate"]["packets"] if "settled_fate" in kept else kept["packets"] + await h.drain()
                )
            else:
                packets = await h.drain()
        [packet] = [packet for packet in packets if packet.get("actor_id") == hero and "attack_total" in packet]
        assert packet["oath_justice"] == {
            "oath_id": oath["oath_id"],
            "context": "attack",
            "target_id": target,
            "modifier": modifier,
            "reason": "testimony" if modifier else "no_wrongdoer",
        }
        assert packet["attack_total"] == 11 + modifier
        assert packet["hit"] is bool(modifier)


@pytest.mark.parametrize(
    "change,reason",
    [
        ("no_oath", "no_oath"),
        ("broken", "inactive_oath"),
        ("suppressed", "suppressed"),
        ("wrong_patron", "unheld"),
        ("wrong_class", "unheld"),
        ("wrong_owner", None),
        ("inactive_clause", "inactive_clause"),
    ],
)
async def test_tag_requires_current_unbroken_owned_oath(world, change, reason) -> None:
    await setup_actor(world, "valdris", "paladin")
    session = world.ctx.userdata
    tag = "justice_at_stake"
    if change != "no_oath":
        await swear(session)
        [record] = (await oath_book(world.ids[0]))["records"]
        book: dict = {"records": [record]}
        updates = {}
        match change:
            case "wrong_patron":
                updates["divine_favor"] = {"patron": "thyra", "level": 40, "max": 100}
            case "wrong_class":
                updates["class"] = "guardian"
            case "broken":
                record["status"] = "broken"
            case "wrong_owner":
                record["owner_id"] = world.ids[1]
            case "suppressed":
                updates["oath_session_id"] = session.session_id
                book["valdris_breach"] = dict(
                    session_id=session.session_id, breach_event_id="breach", combat_id="combat", round_number=1
                )
        await world.pool.execute(
            "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
            world.ids[0],
            json.dumps({**updates, "oaths": book}),
        )
    call = game_tools(session, check)
    roll = payload("skill", "athletics", tag)
    if reason is None:
        with pytest.raises(ValueError, match="Invalid oath record ownership"):
            await call("check", roll=roll)
        return
    catalog = deepcopy(patron_synergy.load_gods())
    if change == "inactive_clause":
        god = next(g for g in catalog if g["god_id"] == "valdris")
        god["layer_4_synergy_matrix"]["paladin"]["clauses"][1]["status"] = "pending"
    with patch.object(patron_synergy, "load_gods", return_value=catalog), dice(10):
        result = await call("check", roll=roll)
    assert result["total"] == result["roll"] == 10
    assert result["context_synergy"]["oath_justice"]["reason"] == reason


async def test_automatic_skill_failure_reports_zero_justice_bonus(world) -> None:
    await setup_actor(world, "valdris", "paladin")
    session = world.ctx.userdata
    oath = await swear(session)
    call = game_tools(session, check)
    roll = payload("skill", "athletics", "justice_at_stake")
    with dice():
        result = await call("check", roll={**roll, "difficulty": "extreme"})

    assert result["outcome"] == "automatic_failure"
    context = result["context_synergy"]
    assert context["bonus"] == 0
    assert context["oath_justice"] == {
        "oath_id": oath["oath_id"],
        "context": "skill",
        "skill": "athletics",
        "tag": "justice_at_stake",
        "modifier": 0,
        "reason": "automatic_failure",
    }


@pytest.mark.parametrize("kind", ["skill", "social", "discover"])
async def test_registered_tool_refuses_unknown_justice_tag(world, kind) -> None:
    roll = discover() if kind == "discover" else payload(kind, "persuasion")
    call = game_tools(world.ctx.userdata, check)
    with pytest.raises(ToolError, match="Unknown synergy_context"), dice():
        await call("check", roll={**roll, "synergy_context": "justice_at_steak"})


async def test_narrative_dice_and_manual_saves_have_no_justice_bonus(world) -> None:
    async with fight(world, "valdris", archetype="paladin") as f:
        registered(f)
        await swear(f.session)
        await f.round(goblin_strike(GOBLIN, f.hero), faces=(1,))
        with dice(10):
            combat = await f.call("check", roll=MANUAL)
        assert combat["total"] == 10
        assert combat["oath_justice"]["reason"] == "missing_source"
        f.session.combat_state = None
        with dice(10):
            outside = await f.call("check", roll=MANUAL)
        assert outside["total"] == 10
        assert outside["oath_justice"]["reason"] == "outside_combat"
        with patch("check_tools.dice.roll", return_value=DiceResult(total=10, rolls=[10], dropped=[], notation="1d20")):
            arbitrary = await f.call("check", roll={"kind": "dice", "notation": "1d20"})
        assert arbitrary["total"] == 10


async def test_oath_does_not_modify_initiative(world) -> None:
    session = world.ctx.userdata
    session.location_id = TEMPLE
    await setup_actor(world, "valdris", "paladin")
    await setup_actor(world, "thyra", "warrior", index=1)
    for player_id in world.ids:
        await world.pool.execute(
            "UPDATE players SET data=jsonb_set(data, '{speed}', '30') WHERE player_id=$1", player_id
        )
    await swear(session)
    call = game_tools(session, enter_mode)
    try:
        with (
            patch("combat_agent.create_combat_agent"),
            patch("combat_resolution.dice_roll", return_value=DiceResult("1d20", [10], [], 10)),
        ):
            _, entered = await call(
                "enter_mode", mode="combat", encounter_id="ruins_gnasher_pair", initiated_by="enemies"
            )
        actor = next(p for p in entered["initiative_order"] if p["id"] == world.ids[0])
        assert actor["total"] == actor["roll"] == 10
        assert participant(session.combat_state, world.ids[0]).initiative == 10
    finally:
        if session.combat_state is not None:
            await db_mutations.delete_combat_state(session.combat_state.combat_id, conn=world.pool)


async def test_oath_does_not_modify_death_save(world) -> None:
    async with fight(world, "valdris", archetype="paladin", ally_hp=20) as f:
        registered(f)
        await swear(f.session)
        hero = participant(f.session.combat_state, f.hero)
        hero.hp_current = 4
        await f.round(goblin_strike(GOBLIN, f.hero), faces=(19,))
        assert participant(f.session.combat_state, f.hero).is_fallen
        receipt = await death_save(game_tools(f.session, request_death_save), f.hero, 9)
        assert receipt["roll"] == 9 and receipt["success"] is False
        assert participant(await f.reload(), f.hero).death_save_failures == 1


async def test_attack_outside_combat_has_no_justice_bonus(world) -> None:
    async with fight(world, "valdris", archetype="paladin", ally_hp=20) as f:
        registered(f)
        oath = await swear(f.session)
        await f.round(goblin_strike(GOBLIN, f.hero), faces=(1,))
        state = f.session.combat_state
        attacker, target = participant(state, f.hero), participant(state, GOBLIN)
        f.session.combat_state = None
        with dice(8):
            packet = await _resolve_attack_packet(f.session, attacker, attacker.action_pool[0], target)
        assert packet["attack_total"] == 9
        assert packet["hit"] is False
        assert packet["oath_justice"] == {
            "oath_id": oath["oath_id"],
            "context": "attack",
            "target_id": target.id,
            "modifier": 0,
            "reason": "outside_combat",
        }
