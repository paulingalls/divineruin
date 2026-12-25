# proof-family: combat
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.combat_harness_helpers import favor
from acceptance.combat_harness_helpers import isolated_content_cache as isolated_content_cache
from acceptance.encounter_owner_fixtures import alternate_owner_pack as alternate_owner_pack
from acceptance.encounter_owner_fixtures import alternate_owner_seed as alternate_owner_seed
from acceptance.test_still_anchors import declare, destroy, enter, fresh_session, search_round, spell, strike
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_still_anchors import still as still

import combat_spatial
import still_encounter
from check_resolution import D20Roll
from combat_participant import CombatParticipant

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize("held", [False, True], ids=["immediate", "fate-held"])
@pytest.mark.usefixtures("alternate_owner_pack")
async def test_anchor_miss_wakes_still_only_when_resolved(still, held, rolls):
    response, state = await enter(still)
    owner = state.family_records["still"]["owner_id"]
    anchor = state.family_records["still"]["anchor_ids"][0]
    memory = strike(still.players[0], action="Perfect Memory")
    assert next(row for row in response["participants"] if row["id"] == owner)["actions"] == []
    assert "take no actions" in await declare(still, actor_id=owner, error=True, **memory)
    await search_round(still, response["still"]["search_actions"][0], rolls=rolls)
    if held:
        await favor(still)
    await declare(still, **strike(anchor))
    assert (await still.reload()).family_records["still"].get("pending_rejection") is None
    with rolls({20: [1], 6: 5}):
        if held:
            offered = await still.command("resolve_phase", {})
            offer = offered["fate_offer"]
            assert offer["roller_id"] == still.players[0] and offer["roll_kind"] == "attack"
            pending = await still.reload()
            assert pending.get_participant(owner).family_marks == {"still": {"dormant": True}}
            assert pending.family_records["still"].get("pending_rejection") is None
            await fresh_session(still, pending)
            resumed = await still.command("resolve_phase", {})
            assert "fate_offer" not in resumed
            packets = resumed["packets"]
            if still.sd.combat_state.round_number == pending.round_number:
                packets += await still.drain()
        else:
            packets = await still.drain()
    assert any(packet.get("hit") is False for packet in packets)
    state = await still.reload()
    assert state.get_participant(anchor).hp_current == 40
    assert state.family_records["still"]["pending_rejection"]["anchor_id"] == anchor
    roster = await declare(still, actor_id=owner, **memory)
    actions = next(row for row in roster["participants"] if row["id"] == owner)["actions"]
    assert {"Serenity's Touch", "Perfect Memory"} <= set(actions)


async def test_rejection_only_recharges_with_a_pending_anchor_attack(still):
    response, state = await enter(still)
    owner_id = state.family_records["still"]["owner_id"]
    first, anchor = state.family_records["still"]["anchor_ids"][:2]
    search = response["still"]["search_actions"][0]
    owner = state.get_participant(owner_id)
    assert owner is not None
    before = owner.action_ledger["rejection"].copy()
    with patch("combat_recharge.roll", return_value=SimpleNamespace(total=4)) as dice:
        await search_round(still, search)
        await search_round(still, search)
    owner = (await still.reload()).get_participant(owner_id)
    assert owner is not None and owner.action_ledger["rejection"] == before
    dice.assert_not_called()
    with patch("combat_recharge.roll", return_value=SimpleNamespace(total=4)):
        await destroy(still, first)
    await declare(still, **strike(anchor))
    with (
        patch("check_resolution.dice_roll", return_value=_d20(1)),
        patch("combat_recharge.roll", return_value=SimpleNamespace(total=4)) as dice,
    ):
        await still.drain()
    dice.assert_called_once_with("1d6")
    rejection = spell("Rejection")
    await declare(still, actor_id=owner_id, error=True, **rejection)
    with patch("combat_recharge.roll", return_value=SimpleNamespace(total=5)):
        await declare(still, kind="defend", reshape=[])
        await still.drain()
    state = await still.reload()
    owner = state.get_participant(owner_id)
    player = state.get_participant(still.players[0])
    origin = state.spatial["positions"][anchor]
    state.spatial["positions"][player.id] = {**origin, "y": origin["y"] - 30}
    for name, offset in (("inside", 25), ("outside", 31)):
        participant = CombatParticipant(
            id=name, name=name, type="companion", initiative=30, hp_current=100, hp_max=100, ac=12, tier=1
        )
        state.participants.append(participant)
        state.initiative_order.insert(0, participant.id)
        state.spatial["positions"][participant.id] = {**origin, "x": origin["x"] + offset}
        state.spatial["speeds"][participant.id] = 30
    before_position = state.spatial["positions"][player.id]
    owner_center = state.spatial["positions"][owner.id]
    assert not combat_spatial.inside(before_position, owner_center, 30)
    await still.persist()
    for targets in ((player.id,), (player.id, "inside")):
        refusal = await declare(still, actor_id=owner_id, error=True, **spell("Rejection", *targets))
        assert "The Still's zone action takes no declared targets." in refusal
    await declare(still, actor_id=owner_id, **rejection)
    await still.command("resolve_phase", {})
    state = await still.reload()
    assert state.held_actions[0]["declaration"]["action"] == "Rejection"
    anchors_before = [state.get_participant(a).hp_current for a in state.family_records["still"]["anchor_ids"]]
    revealed = state.family_records["still"]["revealed_ids"]
    trigger = state.family_records["still"]["pending_rejection"]
    await fresh_session(still, state)
    assert (await still.reload()).family_records["still"]["pending_rejection"] == trigger
    await still.pool.execute(
        """UPDATE players SET data=data || $2::jsonb WHERE player_id=$1""",
        player.id,
        '{"divine_favor":{"patron":"kismet","level":0,"max":100,"last_whisper_level":0},'
        '"patron_gifts":{"kismet_fates_thread":{"spent":true}}}',
    )
    rolled = []

    def save_face(roll, _rng=None):
        rolled.append(roll.dc)
        return roll.evaluate(20 if len(rolled) == 1 else 1)

    with (
        patch("combat_recharge.roll", return_value=SimpleNamespace(total=4)) as dice,
        patch.object(D20Roll, "roll", save_face),
    ):
        offered = await still.command("resolve_phase", {})
        assert offered["fate_offer"]["roller_id"] == player.id
        state = await still.reload()
        assert state.held_actions[0]["still_zone"]["results"][0]["stunned_rounds"] == 1
        assert state.held_actions[0]["still_zone"]["trigger"] == trigger
        still_encounter.record_attack(state, player, state.get_participant(anchor), strike(anchor))
        newer = state.family_records["still"]["pending_rejection"]
        assert newer["execution_id"] != trigger["execution_id"]
        await still.persist()
        await fresh_session(still, state)
        packets = await still.drain()
    assert rolled == [20, 20]
    dice.assert_called_once_with("1d6")
    result = next(packet for packet in packets if packet.get("action") == "Rejection")
    assert result["origin_anchor_id"] == anchor
    success, target = result["targets"]
    assert (success["target_id"], success["save_success"], success["stunned_rounds"]) == ("inside", True, 1)
    assert (target["target_id"], target["save_type"], target["save_dc"], target["save_success"]) == (
        player.id,
        "wisdom",
        20,
        False,
    )
    state = await still.reload()
    edge = state.spatial["positions"][player.id]
    assert edge == target["destination"]
    assert combat_spatial.distance(edge, owner_center) == owner.hollow["corruption_aura"]
    assert state.family_records["still"]["pending_rejection"] == newer
    assert state.family_records["still"]["revealed_ids"] == revealed
    assert [state.get_participant(a).hp_current for a in state.family_records["still"]["anchor_ids"]] == anchors_before
    assert state.get_participant(first).is_fallen and anchors_before[0] == 0
    assert not state.get_participant("outside").conditions
    assert state.spatial["positions"]["inside"] == {**origin, "x": origin["x"] + 25}
    assert not state.held_actions
    assert state.get_participant(player.id).hp_current == player.hp_current
    refusal = await declare(
        still,
        kind="move",
        nythera_step=False,
        movement_mode="ground",
        reshape=[],
        destination=before_position,
        error=True,
    )
    assert "exceeds speed" in refusal
    refusal = await declare(still, actor_id=owner_id, error=True, **strike(player.id, action="Perfect Memory"))
    assert "outside the Still's attack range" in refusal
    await declare(
        still,
        kind="move",
        nythera_step=False,
        movement_mode="ground",
        reshape=[],
        destination={**edge, "y": edge["y"] + 1},
    )


async def test_two_party_attacks_replace_the_pending_origin_and_thunder_doubles(reset_db_pool):
    from acceptance.gnasher_harness import GnasherHarness

    party = GnasherHarness()
    try:
        await party.prepare((18, 18), companion=None, location="ashmark_still")
        response, state = await enter(party)
        first, second = state.family_records["still"]["anchor_ids"][:2]
        for _ in range(2):
            await search_round(party, response["still"]["search_actions"][0])
        state = await party.reload()
        player_a, player_b = [state.get_participant(pid) for pid in party.players]
        assert player_a is not None and player_b is not None
        assert state.family_records.get("still") is not None
        state.initiative_order = [
            player_a.id,
            player_b.id,
            *[pid for pid in state.initiative_order if pid not in party.players],
        ]
        player_a.initiative = 30
        player_b.initiative = 29
        next(action for action in player_b.action_pool if action["name"] == "Longsword")["damage_type"] = "thunder"
        await party.persist()
        await party.command(
            "declare_phase",
            {
                "declarations": [
                    {"actor_id": player_a.id, **strike(first)},
                    {"actor_id": player_b.id, **strike(second)},
                ]
            },
        )
        with (
            patch("check_resolution.dice_roll", return_value=_d20(20)),
            patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
            patch("combat_recharge.roll", return_value=SimpleNamespace(total=6)),
        ):
            packets = await party.drain()
        normal, thunder = [packet for packet in packets if "hit" in packet]
        assert thunder["damage"] == 2 * normal["damage"] > 0
        persisted = (await party.reload()).family_records["still"]
        assert persisted is not None and persisted["pending_rejection"]["anchor_id"] == second
        owner_id = state.family_records["still"]["owner_id"]
        await declare(party, actor_id=owner_id, **spell("Rejection"))
        with (
            patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(1)),
            patch("combat_recharge.roll", return_value=SimpleNamespace(total=6)) as dice,
        ):
            packets = await party.drain()
            persisted = (await party.reload()).family_records["still"]
            assert persisted is not None and persisted["pending_rejection"] is None
            await declare(party, kind="defend", reshape=[])
            await party.drain()
        dice.assert_not_called()
        assert next(packet for packet in packets if packet.get("action") == "Rejection")["origin_anchor_id"] == second
        await declare(party, actor_id=owner_id, error=True, **spell("Rejection"))
    finally:
        await party.close()


async def test_illusion_is_target_only_and_clears_on_reentry_without_guest(reset_db_pool):
    from acceptance.gnasher_harness import GnasherHarness

    party = GnasherHarness()
    try:
        await party.prepare((18, 18), companion=None, location="ashmark_still")
        response, state = await enter(party)
        await search_round(party, response["still"]["search_actions"][0])
        await declare(party, **strike(state.family_records["still"]["anchor_ids"][0]))
        with patch("check_resolution.dice_roll", return_value=_d20(1)):
            await party.drain()
        state = await party.reload()
        primary, guest = party.players
        assert state.family_records.get("still") is not None
        owner = state.get_participant(state.family_records["still"]["owner_id"])
        assert owner is not None and owner.hollow is not None
        positions = combat_spatial.require_spatial(state)["positions"]
        center = positions[owner.id]
        positions[primary] = {**center, "x": center["x"] + owner.hollow["corruption_aura"] + 1}
        positions[guest] = center.copy()
        await party.persist()
        await declare(party, kind="defend", reshape=[])
        await party.drain()
        illusion = party.last_result["still"]["illusion"]
        assert illusion["target_id"] == guest
        party.model.commands.append(("check", {"roll": illusion["check"]}))
        with (
            party.sd._bind_authenticated_actor(primary, 1, lambda *_: None),
            patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(20)),
        ):
            await party.session.run(user_input="Execute the next command.")
        receipt = list(party.model.receipts.values())[-1]
        assert receipt.name == "check" and receipt.is_error, receipt.output
        assert "Only the creature experiencing the Still illusion" in receipt.output
        record = (await party.reload()).family_records["still"]
        assert record is not None and record["illusion"]["seen_through"] is False

        await party.command("end_combat", {"outcome": "fled"})
        await fresh_session(party)
        _response, reentered = await enter(party)
        assert reentered.get_participant(guest) is None
        assert reentered.family_records["still"] == {**record, "illusion": None}
    finally:
        await party.close()
