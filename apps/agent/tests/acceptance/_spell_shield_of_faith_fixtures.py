from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from acceptance import defensive_reactions_harness as defense
from acceptance._guardian_intercept_fixtures import BANDIT, tool_receipt
from acceptance._opportunity_strike_fixtures import participant
from acceptance.combat_harness_helpers import pos
from acceptance.counter_reactions_harness import WEAPON
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_spell_reaction_offers import FAITH, pin_swords, resources

from combat_spatial import require_spatial
from combat_structures import add_wall

SWORD_TO_HIT = 6


@asynccontextmanager
async def faith_fight(*, fate: bool = False, skirmisher: bool = False) -> AsyncIterator[GnasherHarness]:
    archetype, gear = ("skirmisher", WEAPON) if skirmisher else ("warden", None)
    async with defense.defense_fight(
        archetype,
        fate=fate,
        gear=gear,
        ally_archetype="diplomat",
        extra_archetypes=("marshal",),
        library=((1, FAITH), (2, FAITH)),
    ) as fight:
        _, caster, guest = fight.players
        state = await fight.reload()
        participant(state, caster).ac = participant(state, guest).ac = 16
        require_spatial(state)["positions"][caster] = pos(25)
        pin_swords(state, *fight.enemies, to_hit=SWORD_TO_HIT)
        await fight.persist()
        yield fight


async def cast(fight: GnasherHarness, actor: str, ability: str = FAITH, *, already_open: bool = False) -> list[dict]:
    focus, resonance = await resources(fight, actor)
    if not already_open:
        packets = await defense.spend(fight, ability, stage="post_roll", actor=actor, cost=2)
    else:
        receipt = await tool_receipt(fight, actor, "activate", {"id": ability})
        assert not receipt.is_error, receipt.output
        packets = []
    await defense.reload_session(fight)
    assert await resources(fight, actor) == (focus - 2, resonance + (ability == FAITH))
    return packets


async def refuse(fight: GnasherHarness, actor: str, window: dict | None, *, already_offered: bool = False) -> None:
    before = await resources(fight, actor)
    receipt = await tool_receipt(fight, actor, "activate", {"id": FAITH})
    assert receipt.is_error and await resources(fight, actor) == before, receipt.output
    assert not (await fight.reload()).reactions_available.get(actor, {}).get("spent")
    offers = {(r["actor_id"], r["id"]) for r in window["reactions"]} if window else set()
    assert ((actor, FAITH) in offers) == already_offered, window
    assert not already_offered or "already warded" in receipt.output


def assert_attack(packets: list[dict], actor: str, ac: int, hit: bool, damage: int | None = None) -> dict:
    attacks = [p for p in packets if p["actor_id"] == actor and "hit" in p]
    assert len(attacks) == 1, packets
    (packet,) = attacks
    assert packet["resolved"] and (packet["target_ac"], packet["hit"]) == (ac, hit), packet
    assert packet["damage"] == (damage if damage is not None else 7 * hit), packet
    return packet


async def resolve(fight: GnasherHarness, packets: list[dict]) -> dict:
    result = await fight.command("resolve_phase", {})
    packets.extend(result["packets"])
    return result


async def hit_window(fight: GnasherHarness, packets: list[dict], striker: str) -> dict | None:
    round_number = (await fight.reload()).round_number
    for _ in range(6):
        result = await resolve(fight, packets)
        if result["round"] != round_number:
            return None
        window = result["next"]["waiting_on"]
        if window and (window["actor_id"], window["stage"]) == (striker, "post_roll"):
            return window
    raise AssertionError(f"No hit window or round completion for {striker}")


async def faith_refuses_excluded_targets(excluded: str, rolls, *, wall_kind: str | None = None) -> None:
    async with faith_fight() as fight:
        attack_total = 20 if wall_kind is not None else 17
        with rolls({20: [attack_total - SWORD_TO_HIT], 6: [5]}):
            ally, caster, _ = fight.players
            state = await fight.reload()
            if excluded == "too-far":
                require_spatial(state)["positions"][caster] = pos(35)
            if wall_kind is not None:
                add_wall(state, "wall", "Barrier", pos(0, -4), pos(0, 4), kind=wall_kind)
            await fight.persist()
            await defense.declare_attacks(fight, {"too-far": ally, "self": caster, "wall": "wall"}[excluded], BANDIT)
            packets = []
            window = await hit_window(fight, packets, BANDIT)
            await refuse(fight, caster, window)
            if window:
                packets += await fight.drain()
            assert_attack(packets, BANDIT, 19 if excluded == "wall" else 16, True)
