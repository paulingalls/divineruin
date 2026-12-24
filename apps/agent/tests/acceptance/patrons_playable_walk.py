"""Gift receipts on the real first-episode character and encounter."""

import math
from unittest.mock import patch

from _item_heal_fixtures import POTION, heal_roll
from _kismet_fate_fixtures import attack, defend
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.first_episode_harness import Episode, until
from acceptance.gnasher_harness import drain_round

import combat_spatial
import db_activity_queries
import db_mutations
import db_mutations_resonance
import db_queries
from check_skill_modifier import base_check_modifier
from combat_participant import CombatParticipant
from combat_state import CombatState
from patron_passives import effective_hp
from rules_engine import SKILLS, _get_skill_tier

SOUTH_ROAD = "greyvale_south_road"


async def player(run: Episode) -> dict:
    row = await db_queries.get_player(run.player_id)
    assert row is not None
    return row


async def query_patron(run: Episode) -> dict:
    return await run.command("query_info", {"kind": "patron"})


async def skill_check(run: Episode, skill: str, *faces: int) -> dict:
    with patch("check_resolution.dice_roll", side_effect=[_d20(face) for face in faces]):
        return await run.command(
            "check",
            {
                "roll": {
                    "kind": "skill",
                    "skill": skill,
                    "difficulty": "hard",
                    "context_description": "Assess the situation",
                    "synergy_context": "none",
                    "hearing_only": False,
                }
            },
        )


def base_skill_modifier(row: dict, skill: str) -> int:
    attribute = SKILLS[skill]
    assert isinstance(attribute, str)
    return base_check_modifier(row["attributes"][attribute], row["level"], _get_skill_tier(row, skill))


async def travel_south_road(run: Episode) -> None:
    assert run.session.userdata.location_id == "accord_market_square"
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        result = await run.command("travel", {"destination_id": SOUTH_ROAD, "mode": "scenic", "hours": 2})
    assert result["arrived"] and result["destination"] == SOUTH_ROAD, result
    assert (await player(run))["location_id"] == run.session.userdata.location_id == SOUTH_ROAD


async def enter_combat(run: Episode) -> CombatState:
    await run.command("enter_mode", {"mode": "combat", "encounter_id": "fragment_shadeling"})
    await until(lambda: run.session.current_agent.__class__.__name__ == "CombatAgent")
    state = run.session.userdata.combat_state
    assert state is not None
    return state


def participant(state: CombatState, pid: str) -> CombatParticipant:
    actor = state.get_participant(pid)
    assert actor is not None
    return actor


def enemy_strike(state: CombatState, target_id: str) -> tuple[CombatParticipant, dict]:
    (enemy,) = (actor for actor in state.participants if actor.type == "enemy")
    (action,) = enemy.action_pool
    return enemy, attack(enemy.id, target_id, action["name"])


async def settle_round(run: Episode, state: CombatState, declaration: dict) -> list[dict]:
    await db_mutations.save_combat_state(state.combat_id, state.to_dict())
    await run.command(
        "declare_phase",
        {
            "declarations": [
                declaration,
                *(defend(actor.id) for actor in state.participants if actor.id != declaration["actor_id"]),
            ]
        },
    )

    async def reload_checkpoint() -> CombatState:
        live = run.session.userdata.combat_state
        saved = await db_mutations.load_combat_state(state.combat_id)
        assert live is not None and saved is not None and saved.to_dict() == live.to_dict()
        return saved

    packets, _ = await drain_round(run.session.userdata, run.command, reload_checkpoint)
    return packets


async def veythar(run: Episode, gift: dict) -> None:
    initial = await skill_check(run, "arcana", 2)
    assert initial["outcome"] == "failure" and gift["id"] in initial["reroll_offer"]
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        reroll = await run.command("activate", {"id": gift["id"]})
    assert (reroll["outcome"], reroll["roll"], reroll["total"]) == (
        "success",
        20,
        20 + base_skill_modifier(await player(run), "arcana"),
    )
    assert (reroll["dc"], reroll["context"]) == (initial["dc"], initial["context"])
    assert (await player(run))["patron_gifts"][gift["id"]] == {"spent": True, "pending": None}


async def kaelen(run: Episode, gift: dict) -> None:
    state = await enter_combat(run)
    hero = participant(state, run.player_id)
    enemy, strike = enemy_strike(state, hero.id)
    threshold = hero.hp_max * 0.25
    before = math.ceil(threshold)
    hero.hp_current = before
    await db_mutations.update_player_hp(hero.id, before)
    combat_spatial.place(state, enemy.id, {"x": 5, "y": 0, "z": 0})
    with (
        patch("check_resolution.dice_roll", return_value=_d20(18)),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(2)),
    ):
        packets = await settle_round(run, state, strike)
    hit = next(packet for packet in packets if packet.get("attacker") == enemy.name and packet.get("damage"))
    saved = await db_mutations.load_combat_state(state.combat_id)
    assert saved is not None
    after = participant(saved, hero.id)
    assert before - hit["damage"] == after.hp_current
    assert before >= threshold > after.hp_current > 0
    assert hit["gift_triggered"] == gift["name"]
    assert after.iron_resolve_spent and any(condition["type"] == "iron_resolve" for condition in after.conditions)


async def kindra(run: Episode, gift: dict) -> None:
    session = run.session.userdata
    assert session.has_companion and session.ally_present_for(run.player_id)
    receipt = await skill_check(run, "athletics", 12)
    assert receipt["gift_name"] == gift["name"]
    assert receipt["total"] == 12 + base_skill_modifier(await player(run), "athletics") + 1


async def syrath(run: Episode, gift: dict) -> None:
    state = await enter_combat(run)
    receipt = await run.command("activate", {"id": gift["id"]})
    assert receipt["concealment"] == {
        "player_id": run.player_id,
        "before": False,
        "concealed": True,
        "remaining_rounds": 1,
        "clause_id": None,
    }
    saved = await player(run)
    assert saved["flags"]["concealed"] is True and saved["flags"]["shadow_veil"] is True
    assert saved["patron_gifts"][gift["id"]] == {"spent": True}

    _, strike = enemy_strike(state, run.player_id)
    refusal = await run.command("declare_phase", {"declarations": [strike]}, error=True)
    assert "is concealed and cannot be targeted" in refusal


async def mortaen(run: Episode, patron: dict) -> None:
    assert patron["deaths_awareness"]["creatures"] == []
    saved = await player(run)
    hp = effective_hp(saved)
    assert hp["current"] == hp["max"]
    await db_mutations.update_player_hp(run.player_id, hp["max"] // 4)
    sensed = (await query_patron(run))["deaths_awareness"]
    assert sensed["creatures"] == [{"id": run.player_id, "name": saved["name"]}]


async def thyra(run: Episode, gift: dict) -> None:
    await travel_south_road(run)
    patron = await query_patron(run)
    assert patron["ecosystem_health_cue"]["location_id"] == SOUTH_ROAD
    receipt = await skill_check(run, "perception", 2, 18)
    assert receipt["gift_name"] == gift["name"]
    assert receipt["roll"] == 18
    assert receipt["total"] == 18 + base_skill_modifier(await player(run), "perception")


async def valdris(run: Episode, gift: dict) -> None:
    assert not (await player(run)).get("patron_gifts", {}).get(gift["id"], {}).get("spent")
    receipt = await run.command("activate", {"id": gift["id"]})
    assert (receipt["id"], receipt["name"], receipt["effect"], receipt["recharge"]) == (
        gift["id"],
        gift["name"],
        gift["effect"],
        gift["recharge"],
    )
    assert (await player(run))["patron_gifts"][gift["id"]] == {"spent": True}


async def nythera(run: Episode, patron: dict) -> None:
    assert patron["horizon_sense"]["hours_traveled_since_long_rest"] == 0
    await travel_south_road(run)
    sensed = (await query_patron(run))["horizon_sense"]
    assert sensed["hours_traveled_since_long_rest"] == (await player(run))["travel_hours_since_rest"] == 2
    progress = await db_activity_queries.get_player_map_progress(run.player_id)
    assert {"accord_market_square", SOUTH_ROAD} <= {entry["location_id"] for entry in progress}
    assert sensed["nearest_unexplored"] == {"name": "Keldaran Southern Pass", "legs": 1}


async def orenthel(run: Episode, gift: dict) -> None:
    state = await enter_combat(run)
    healer = participant(state, run.player_id)
    (companion,) = (actor for actor in state.participants if actor.type == "companion")
    before = healer.hp_max - 2
    companion_hp = companion.hp_max - 4
    healer.hp_current, companion.hp_current = before, companion_hp
    await db_mutations.update_player_hp(healer.id, before)
    await db_mutations.add_inventory_item(healer.id, POTION, 1, tainted=False)
    with heal_roll(4):
        packets = await settle_round(
            run, state, {"kind": "consume", "actor_id": healer.id, "item_id": POTION, "target_id": companion.id}
        )
    receipt = next(packet for packet in packets if packet.get("item_id") == POTION)
    (healing,) = receipt["healing_results"]
    assert (healing["target_id"], healing["healed"]) == (companion.id, 4)
    assert receipt["gift_triggered"]["id"] == gift["id"] and receipt["gift_triggered"]["healed"] == 2
    assert (await player(run))["hp"]["current"] == before + 2
    saved = await db_mutations.load_combat_state(state.combat_id)
    assert saved is not None
    assert participant(saved, healer.id).hp_current == before + 2
    assert participant(saved, companion.id).hp_current == companion_hp + 4
    assert receipt["remaining_quantity"] == 0 and await db_queries.get_inventory_item(healer.id, POTION) is None


async def kismet(run: Episode, gift: dict) -> None:
    assert gift["available"] and not gift["spent"]
    with patch("check_resolution.dice_roll", side_effect=[_d20(2), _d20(20)]):
        initial = await run.command(
            "check", {"roll": {"kind": "save", "save_type": "wisdom", "dc": 15, "effect_on_fail": "frightened"}}
        )
        offer = initial["fate_offer"]
        assert offer["die"] == 2 and offer["eligible_followers"] == [run.player_id]
        args = {"id": gift["id"], "offer_id": offer["offer_id"]}
        shown = await run.command("activate", args)
        assert shown["reroll"]["die"] == 20
        kept = await run.command("activate", {**args, "keep": "reroll"})
    assert (kept["outcome"], kept["roll"], kept["total"], kept["effect_applied"]) == (
        "success",
        20,
        shown["reroll"]["total"],
        None,
    )
    saved = await player(run)
    assert saved["patron_gifts"][gift["id"]] == {"uses_spent": 1}
    assert all(condition["type"] != "frightened" for condition in saved.get("conditions", []))


async def unbound(run: Episode, patron: dict) -> None:
    before = (await db_mutations_resonance.read_player_resonance(run.player_id))["current"]
    assert patron["state"] == "Unbound" and patron["synergy"] is None and patron["abilities"] == []
    assert patron["resonance"]["current"] == before
    capabilities = {row["name"]: row["id"] for row in patron["capabilities"]}
    assert capabilities == {
        "Veil Clarity": "unbound_veil_clarity",
        "Raw Channeling": "unbound_raw_channeling",
        "Veil Mastery": "unbound_veil_mastery",
    }
    autonomy = patron["autonomy"]
    assert (autonomy["level"], autonomy["tier"]) == (0, "Self-Reliant")
    assert {milestone["id"] for milestone in autonomy["milestones"] if milestone["reached"]} == {
        f"unbound_self_reliant_{save}"
        for save in ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma")
    }
    receipt = await run.command("activate", {"id": capabilities["Raw Channeling"]})
    assert receipt["resonance_added"] == 3
    after = await db_mutations_resonance.read_player_resonance(run.player_id)
    assert (await query_patron(run))["resonance"]["current"] == after["current"] == before + 3
