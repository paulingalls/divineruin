# proof-family: combat
"""Shipped content coverage for turn undead hollow guards."""

from copy import deepcopy
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.combat_harness_helpers import declare
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_turn_undead_hollow import frightened
from acceptance.test_turn_undead_hollow_guards import scripted_saves, turn_condition
from acceptance.turn_undead_harness import TURN, TurnFight
from acceptance.turn_undead_harness import fight as fight

from combat_spatial import require_spatial
from conditions import apply_condition

pytestmark = pytest.mark.pack_acceptance


async def test_absolute_authority_does_not_raise_sacred_flame_dc(fight: TurnFight) -> None:
    flame = "divine_sacred_flame"
    await fight.enter({"skeleton": ("undead", 4)}, patron="valdris", known_spells=(flame,))
    await fight.declare_turn(
        {"kind": "ability", "actor_id": fight.caster, "action": flame, "targets": ["skeleton"], "argument_type": ""}
    )
    with patch("check_resolution.dice_roll", return_value=_d20(13)), patch("dice.roll", return_value=_damage_die(5)):
        result = await fight.command("resolve_phase", {})
    cast = next(p["cast"] for p in result["packets"] if p.get("action") == flame)
    damage = cast["damage_result"]
    save = damage["save"]
    assert (save["total"], save["dc"], save["success"], damage["damage"], cast.get("turn_undead_dc_bonus")) == (
        13,
        13,
        True,
        0,
        None,
    )


@pytest.mark.parametrize(
    ("creature", "defense"),
    [
        ("hollow_choir", "Harmonic Shield"),
        ("hollow_riftbreaker", "Absorb Magic"),
        ("hollow_architect", "Reactive Architecture"),
        ("hollow_architect", "Legendary Resistance"),
    ],
)
async def test_creature_spell_defenses(fight: TurnFight, creature: str, defense: str) -> None:
    await fight.enter({"boss": (creature, 20)}, level=5)
    boss = fight.actor("boss")
    boss.hp_current -= 10
    state = fight.sd.combat_state
    assert state is not None
    if defense == "Legendary Resistance":
        assert state.family_records.get("architect") is not None
        state.family_records["architect"]["reaction_round"] = state.round_number
    if creature == "hollow_choir":
        assert state.family_records.get("choir") is not None
        state.family_records["choir"]["phase"] = "exposed"
    await fight.persist()
    old_hp = boss.hp_current
    with patch("check_resolution.dice_roll", return_value=_d20(2)):
        packets = await fight.phase(cast=True)
    outcome = next(row for row in fight.cast(packets)["turn_undead"] if row["target_id"] == "boss")
    assert outcome["outcome"] == "unaffected" and frightened(fight, "boss") is None
    if defense == "Legendary Resistance":
        assert outcome["save"]["success"] and outcome["save"]["success_override"] == defense
        assert fight.actor("boss").action_ledger["legendary resistance"]["remaining"] == 2
    else:
        assert defense in outcome["reason"] and "save" not in outcome
    if defense == "Absorb Magic":
        receipt = fight.cast(packets)["absorbed"][0]
        assert receipt["healed"] == 9 and receipt["hp_current"] == old_hp + 9


async def test_hidden_choir_core(fight: TurnFight) -> None:
    await fight.enter({"choir": ("hollow_choir", 20)}, level=5)
    choir = fight.actor("choir")
    choir.hp_current = 24
    state = await fight.persist()
    assert state.family_records.get("choir") is not None and state.family_records["choir"]["phase"] == "search"
    before = (choir.hp_current, deepcopy(choir.conditions))
    # The caster beats Harmonic Shield, so only the hidden-core refusal keeps the Choir out.
    with scripted_saves({fight.caster: 18}, 2):
        packets = await fight.phase(cast=True)
    (hidden,) = fight.cast(packets)["turn_undead"]
    assert hidden["outcome"] == "unaffected" and "hidden" in hidden["reason"] and "save" not in hidden
    state = await fight.reload()
    assert (fight.actor("choir").hp_current, fight.actor("choir").conditions) == before
    assert state.family_records.get("choir") is not None and state.family_records["choir"]["phase"] == "search"


async def test_turn_undead_protects_still_and_hidden_anchors(fight: TurnFight, rolls) -> None:
    await fight.enter({"still": ("hollow_still", 20)}, level=5)
    await declare(fight, kind="interact", action="still_search_perception")
    with rolls({20: [20]}):
        await fight.drain()
    state = await fight.reload()
    record = state.family_records["still"]
    assert record is not None
    (revealed,) = record["revealed_ids"]
    protected = [record["owner_id"], *(actor_id for actor_id in record["anchor_ids"] if actor_id != revealed)]
    before = {actor_id: fight.actor(actor_id).hp_current for actor_id in [*protected, revealed]}

    await declare(fight, kind="ability", action=TURN, targets=[], argument_type="")
    with rolls({20: 2}):
        packets = await fight.drain()
    outcomes = {row["target_id"]: row for row in fight.cast(packets)["turn_undead"]}
    for actor_id in protected:
        row = outcomes[actor_id]
        assert (row["outcome"], row["reason"]) == ("unaffected", "The Still protects this target.")
        assert "save" not in row
    assert outcomes[revealed]["reason"] == "Target category is neither undead nor Hollow."
    assert "save" not in outcomes[revealed]
    await fight.reload()
    assert {actor_id: fight.actor(actor_id).hp_current for actor_id in before} == before


async def test_melody_thrall_flees_without_approaching(fight: TurnFight) -> None:
    await fight.enter({"thrall": ("undead", 4), "voice": ("bandit", -20)})
    thrall = fight.actor("thrall")
    thrall.conditions = apply_condition([], "charmed", source="voice", duration=10)
    thrall.conditions[0]["choir_melody"] = True
    start = dict(require_spatial(await fight.persist())["positions"])
    with patch("check_resolution.dice_roll", return_value=_d20(2)):
        packets = await fight.phase(cast=True)
    (fled,) = [p for p in packets if p["actor_id"] == "thrall" and p.get("fled")]
    end = require_spatial(await fight.reload())["positions"]["thrall"]
    assert fled["origin"] == start["thrall"] and fled["destination"] == end
    assert end["x"] > start["thrall"]["x"]


async def test_turned_architect_keeps_legendary_strike(fight: TurnFight) -> None:
    await fight.enter({"boss": ("hollow_architect", 20)}, level=5)
    turn_condition(fight, "boss")
    await fight.persist()
    before = (await fight.player())["hp"]["current"]
    await fight.declare_turn()
    await fight.command("resolve_phase", {})
    with (
        patch("check_resolution.dice_roll", return_value=_d20(18)),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        await fight.command(
            "consume_legendary_action",
            {"boss_id": "boss", "action_id": "Geometry Strike", "target_id": fight.caster, "reshape": []},
        )
        packets = await fight.drain()
    receipts = [p for p in packets if p["actor_id"] == "boss"]
    (strike,) = [p for p in receipts if p.get("action") == "Geometry Strike"]
    assert strike.get("hit") and strike["damage"] > 0 and not strike.get("fled")
    assert (await fight.player())["hp"]["current"] == before - strike["damage"]
    assert [p["resolved"] for p in receipts if p.get("fled")] == [True]
