# proof-family: combat
from unittest.mock import MagicMock

import pytest
from acceptance import defensive_reactions_harness as defense
from acceptance._spell_shield_of_faith_fixtures import (
    SWORD_TO_HIT,
    assert_attack,
    cast,
    faith_fight,
    faith_refuses_excluded_targets,
    hit_window,
    refuse,
    resolve,
)
from acceptance.combat_harness_helpers import pos, strike
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_bark_skin import keep_original
from acceptance.test_guardian_intercept import BANDIT, SWORD
from acceptance.test_opportunity_strike import participant
from acceptance.test_self_buff_electives import declare
from acceptance.test_slippery_restrain import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_spell_bless_lifecycle import leave
from acceptance.test_spell_reaction_offers import FAITH
from test_kindra_gift import _live_party

from combat_participant import CombatParticipant
from combat_spatial import require_spatial

BARK, LOOK = "warden_bark_skin", "lookout"
pytestmark = [pytest.mark.usefixtures("reset_db_pool")]


def sources(target: CombatParticipant) -> list[str]:
    return [c["originating_participant_id"] for c in target.conditions if c["type"] == "shield_of_faith"]


async def assert_faith(
    fight: GnasherHarness, packets: list[dict], caster: str, ally: str, *, departed: bool = False
) -> CombatParticipant:
    receipts = [p for p in packets if p.get("ability_id") == FAITH and p["actor_id"] == caster]
    assert [(p.get("target_id"), p.get("ac_bonus")) for p in receipts] == [(ally, 2)], packets
    saved = participant(await fight.reload(), ally)
    assert sources(saved) == ([] if departed else [caster])
    return saved


async def depart(fight: GnasherHarness, actor: str) -> None:
    party = _live_party(fight.sd, *fight.players)
    for member in fight.players:
        await party.authorize(member)
    await leave(fight.sd, actor, room_io=MagicMock())


async def keep_fate(fight: GnasherHarness, packets: list[dict], offer: dict, roller: str, kind: str = "attack") -> None:
    assert (offer["roller_id"], offer["roll_kind"]) == (roller, kind)
    packets.extend((await keep_original(fight, offer))["packets"])


@pytest.mark.parametrize(
    "opening_total,lookout_total,bark,fate,cancelled",
    [
        pytest.param(17, 17, False, False, False, id="threshold-ward-expires"),
        pytest.param(None, 25, False, False, False, id="natural-20"),
        pytest.param(17, 17, True, False, False, id="bark-after-faith-miss"),
        pytest.param(17, 17, False, False, True, id="cancelled-caster-turn"),
    ],
)
async def test_faith_changes_the_hit_and_expires(
    opening_total: int | None, lookout_total: int, bark: bool, fate: bool, cancelled: bool, rolls
) -> None:
    await faith_changes_the_hit_and_expires(opening_total, lookout_total, bark, fate, cancelled, rolls)


async def faith_changes_the_hit_and_expires(
    opening_total: int | None, lookout_total: int, bark: bool, fate: bool, cancelled: bool, rolls
) -> None:
    async with faith_fight(fate=fate) as fight:
        ally, caster, guest = fight.players
        natural = opening_total is None
        target = participant(await fight.reload(), ally)
        target.ac, target.hp_current = (24, target.hp_current) if natural else (16, 3)
        await fight.persist()
        await defense.declare_attacks(fight, ally)
        opening_face = 20 if opening_total is None else opening_total - SWORD_TO_HIT
        lookout_face = lookout_total - SWORD_TO_HIT
        with rolls({20: [opening_face, lookout_face], 6: [5, 5] if natural else [5]}):
            packets = await cast(fight, ally, BARK) if bark else await cast(fight, caster)
            if bark:
                await cast(fight, caster, already_open=True)
            if fate:
                await resolve(fight, packets)
                await keep_fate(fight, packets, (await resolve(fight, packets))["fate_offer"], LOOK)
            if (await fight.reload()).beat != "declaration":
                packets += await fight.drain()
        ac = 26 if natural else 20 if bark else 18
        hit = assert_attack(packets, BANDIT, ac, natural, 14 if natural else 0)
        if natural:
            assert (hit["roll"], hit["critical"]) == (20, True)
        else:
            assert hit["attack_total"] == opening_total
        lookout_attack = assert_attack(packets, LOOK, ac, False)
        assert lookout_attack["attack_total"] == lookout_total
        saved = await assert_faith(fight, packets, caster, ally)
        if not natural:
            assert saved.hp_current == 3
        if bark:
            assert defense.reaction_packet(packets, BARK)["actor_id"] == ally
            assert not saved.bark_skin_active
        if cancelled:
            inspire = {"kind": "ability", "action": "diplomat_inspire", "argument_type": "", "targets": [guest]}
            await declare(fight, {"actor_id": LOOK, **strike(ally, action=SWORD)}, {"actor_id": caster, **inspire})
            await depart(fight, guest)
        else:
            await defense.declare_attacks(fight, ally, LOOK)
        with rolls({20: [lookout_face], 6: [5]}):
            packets = []
            if fate:
                await resolve(fight, packets)
                paused = await resolve(fight, packets)
                if offer := paused.get("fate_offer"):
                    await keep_fate(fight, packets, offer, LOOK)
            if (await fight.reload()).beat != "declaration":
                packets += await fight.drain()
        assert not cancelled or any(p.get("outcome") == "target_left" for p in packets)
        assert_attack(packets, LOOK, target.ac, True)
        assert not sources(participant(await fight.reload(), ally))


@pytest.mark.parametrize("excluded", ["too-far", "self"])
async def test_faith_refuses_excluded_targets(excluded: str, rolls) -> None:
    await faith_refuses_excluded_targets(excluded, rolls)


@pytest.mark.parametrize("same_window", [True, False], ids=["first-caster-wards", "warded-ally-refuses"])
async def test_casters_cannot_double_ward(same_window: bool, rolls) -> None:
    async with faith_fight() as fight:
        attacks = 1 if same_window else 2
        with rolls({20: [19 - SWORD_TO_HIT] * attacks, 6: [5] * attacks}):
            ally, caster, guest = fight.players
            first, second = (guest, caster) if same_window else (caster, guest)
            enemies = [BANDIT] if same_window else fight.enemies
            await defense.declare_attacks(fight, ally, *enemies)
            packets = []
            window = await hit_window(fight, packets, BANDIT)
            assert window is not None
            await cast(fight, first, already_open=True)
            if not same_window:
                window = await hit_window(fight, packets, LOOK)
            await refuse(fight, second, window, already_offered=same_window)
            if window:
                packets += await fight.drain()
            for enemy in (BANDIT,) if same_window else fight.enemies:
                assert_attack(packets, enemy, 18, True)
            await assert_faith(fight, packets, first, ally)


async def test_other_recipient(rolls) -> None:
    async with faith_fight() as fight:
        with rolls({20: [19 - SWORD_TO_HIT] * 2, 6: [5, 5]}):
            ally, caster, guest = fight.players
            require_spatial(await fight.reload())["positions"][LOOK] = pos(25, 5)
            await fight.persist()
            bandit = {"actor_id": BANDIT, **strike(ally, action=SWORD)}
            lookout = {"actor_id": LOOK, **strike(caster, action=SWORD)}
            await declare(fight, bandit, lookout)
            packets = await cast(fight, caster)
            window = await hit_window(fight, packets, LOOK)
            assert window and (guest, FAITH) in {(r["actor_id"], r["id"]) for r in window["reactions"]}, packets
            await cast(fight, guest, already_open=True)
            packets += await fight.drain()
            assert_attack(packets, LOOK, 18, True)
            await assert_faith(fight, packets, caster, ally)
            await assert_faith(fight, packets, guest, caster)


@pytest.mark.parametrize("fate", [False], ids=["caster-leaves-at-the-riposte-window"])
async def test_departure_preserves_the_original_attack(fate: bool, rolls) -> None:
    await departure_preserves_the_original_attack(fate, rolls)


async def departure_preserves_the_original_attack(fate: bool, rolls) -> None:
    async with faith_fight(fate=fate, skirmisher=not fate) as fight:
        followup_face = 17 - SWORD_TO_HIT
        faces = [18 - SWORD_TO_HIT, 5, followup_face] if fate else [followup_face] * 2
        with rolls({20: faces, 6: [5] if fate else [5, 5]}):
            ally, caster, _ = fight.players
            await defense.declare_attacks(fight, ally)
            packets = await cast(fight, caster)
            result = await resolve(fight, packets)
            if fate:
                await keep_fate(fight, packets, result["fate_offer"], ally, "save")
                offer = (await resolve(fight, packets))["fate_offer"]
                assert (offer["roller_id"], offer["roll_kind"]) == (LOOK, "attack")
            else:
                window = result["next"]["waiting_on"]
                assert (window["actor_id"], window["stage"]) == (BANDIT, "post_reaction_miss")
            await depart(fight, caster)
            if fate:
                await keep_fate(fight, packets, offer, LOOK)
            if (await fight.reload()).beat != "declaration":
                packets += await fight.drain()
            assert_attack(packets, BANDIT, 18, fate)
            assert_attack(packets, LOOK, 18 if fate else 16, not fate)
            await assert_faith(fight, packets, caster, ally, departed=True)
