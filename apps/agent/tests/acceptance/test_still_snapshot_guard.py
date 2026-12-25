# proof-family: combat
import json
from copy import deepcopy
from unittest.mock import patch

import pytest
from acceptance._capstone_helpers import _d20, _damage_die
from acceptance.seeds import seed_player
from acceptance.test_still_actions import reveal_and_wake
from acceptance.test_still_anchors import declare, destroy, enter, fresh_session, hit, search_round, strike, touch
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_still_anchors import still as still
from livekit.agents.llm import ToolError
from sample_fixtures import published_payloads

import db_mutations
import db_queries
import encounter_facts
import still_scene
from caster_state import ConcentrationState, ResonanceTrack
from party_state import PartyMember

pytestmark = pytest.mark.pack_acceptance


async def test_load_rejects_corrupt_still_snapshots(still):
    _, state = await enter(still)
    original = state.to_dict()
    record = state.family_records["still"]
    anchor, hidden = record["anchor_ids"][:2]

    def participant_with_id(data, target):
        return next(row for row in data["participants"] if row["id"] == target)

    def remove_participant(data, target):
        data["participants"].remove(participant_with_id(data, target))
        data["initiative_order"].remove(target)
        data["spatial"]["positions"].pop(target)
        data["spatial"]["speeds"].pop(target)
        zones = data["spatial"]["zones"]
        data["spatial"]["zones"] = {key: zone for key, zone in zones.items() if zone["center_id"] != target}

    def set_pending(data, target, execution_id, *, dormant=False):
        participant_with_id(data, record["owner_id"])["family_marks"].setdefault("still", {})["dormant"] = dormant
        data["family_records"]["still"].update(
            revealed_ids=[anchor], pending_rejection={"anchor_id": target, "execution_id": execution_id}
        )

    mutations = [
        lambda data: data["family_records"]["still"]["anchor_ids"].__setitem__(1, anchor),
        lambda data: remove_participant(data, anchor),
        lambda data: remove_participant(data, record["owner_id"]),
        lambda data: participant_with_id(data, anchor).update(hp_current=41),
        lambda data: data["family_records"]["still"]["revealed_ids"].append("unknown"),
        lambda data: data["family_records"]["still"].update(phase="destroyed"),
        lambda data: set_pending(data, hidden, "attack"),
        lambda data: set_pending(data, anchor, "attack", dormant=True),
        lambda data: set_pending(data, anchor, ""),
        lambda data: participant_with_id(data, record["owner_id"])["action_ledger"].pop("final stillness"),
        lambda data: participant_with_id(data, record["owner_id"])["action_ledger"]["final stillness"].update(
            remaining=1
        ),
    ]
    try:
        for corrupt in mutations:
            data = deepcopy(original)
            corrupt(data)
            await db_mutations.save_combat_state(state.combat_id, data)
            with pytest.raises(ValueError, match="Still"):
                await db_mutations.load_combat_state(state.combat_id)
    finally:
        await db_mutations.save_combat_state(state.combat_id, original)
    assert (await still.reload()).to_dict() == original


@pytest.mark.parametrize("history", ["prior", "absent"])
async def test_dormant_ledger_distinguishes_legacy_and_corrupt_shapes(still, history):
    state = await reveal_and_wake(still)
    pid = still.players[0]
    location = state.location_id
    owner = state.family_records["still"]["owner_id"]
    await still.command("end_combat", {"outcome": "fled"})
    dormant = still_scene.read(await db_queries.get_player(pid), location)
    assert dormant is not None
    await fresh_session(still)

    prior = deepcopy(dormant)
    # A snapshot from before party aggression history also predates the rally ledger.
    del prior["snapshot"]["encounter_facts"]["party_aggressors"]
    del prior["snapshot"]["encounter_facts"]["opening_actors"]
    del prior["snapshot"]["encounter_facts"]["rally_pending"]
    del prior["snapshot"]["encounter_facts"]["yielded_ally_attackers"]
    if history == "absent":
        del prior["snapshot"]["encounter_facts"]
    else:
        for invalid in ({"misses": []}, {"extra": []}, {"party_aggressors": {owner: [None]}}):
            broken = deepcopy(prior)
            broken["snapshot"]["encounter_facts"].update(invalid)
            await db_mutations.set_player_flag(pid, still_scene.key(location), json.dumps(broken))
            with pytest.raises(ValueError, match="encounter_facts"):
                await still_scene.facts(
                    still.sd, queries=db_queries, location_id=location, location={"tags": ["still"]}
                )

    await db_mutations.set_player_flag(pid, still_scene.key(location), json.dumps(prior))
    _, restored = await enter(still)
    assert restored.encounter_facts["party_aggressors"] is None
    await touch(still, restored, owner, pid)
    with pytest.raises(ToolError, match="history is unknown"):
        encounter_facts.party_victims(await still.reload(), owner)


async def test_held_weapon_cannot_land_on_unrevealed_anchor(still):
    response, state = await enter(still)
    revealed, hidden = state.family_records["still"]["anchor_ids"][:2]
    await search_round(still, response["still"]["search_actions"][0])
    await still.pool.execute(
        """UPDATE players SET data=jsonb_set(data,'{divine_favor}',
           '{"patron":"kismet","level":0,"max":100,"last_whisper_level":0}'::jsonb) WHERE player_id=$1""",
        still.players[0],
    )
    await declare(still, **strike(revealed))
    with patch("check_resolution.dice_roll", return_value=_d20(20)):
        offered = await still.command("resolve_phase", {})
    assert offered["fate_offer"]["roller_id"] == still.players[0]
    state = await still.reload()
    state.ally_continuation["attack"]["target_id"] = hidden
    before = state.to_dict()
    await db_mutations.save_combat_state(state.combat_id, before)
    still.sd.combat_state = await db_mutations.load_combat_state(state.combat_id)
    events = published_payloads(still.sd.room)
    player = await db_queries.get_player(still.players[0])

    await still.command("resolve_phase", {}, error=True)
    assert (await still.reload()).to_dict() == before
    assert await db_queries.get_player(still.players[0]) == player
    assert published_payloads(still.sd.room) == events


async def test_final_anchor_write_failure_rolls_back_before_retry(still, monkeypatch):
    response, state = await enter(still)
    anchors = state.family_records["still"]["anchor_ids"]
    search = response["still"]["search_actions"][0]
    for target in anchors[:-1]:
        await search_round(still, search)
        await destroy(still, target)
    await search_round(still, search)

    save = db_mutations.save_combat_state
    failed = []

    async def fail_final_snapshot(combat_id, data, *, conn=None):
        await save(combat_id, data, conn=conn)
        if data["family_records"]["still"]["phase"] == "destroyed":
            failed.append(combat_id)
            raise RuntimeError("Injected final-anchor snapshot failure")

    target = anchors[-1]
    damage = await hit(still, target)
    for _ in range(24):
        if still.sd.combat_state.get_participant(target).hp_current <= damage:
            break
        await hit(still, target)
    else:
        raise AssertionError("Could not stage the final weapon hit")

    await declare(still, **strike(target))
    location = still.sd.location_id
    guest = f"{still.players[0]}_guest"
    outsider = f"{still.players[0]}_outsider"
    key = f"still_charm:{location}"
    charm = json.dumps(dict(location_id=location, kind="paradise_trap", remaining_zone_hours=None))
    for pid in (guest, outsider):
        await seed_player(still.pool, player_id=pid, location_id=location)
        await db_mutations.set_player_flag(pid, key, charm)
    still.sd.party.members.append(PartyMember(guest, ResonanceTrack(), ConcentrationState()))
    assert state.get_participant(guest) is None
    before, player = await still.snapshot()
    guest_before = await db_queries.get_player(guest)
    events = published_payloads(still.sd.room)
    with (
        patch("check_resolution.dice_roll", return_value=_d20(20)),
        patch("check_resolution_attack.dice_roll", return_value=_damage_die(4)),
    ):
        with monkeypatch.context() as fault:
            fault.setattr(db_mutations, "save_combat_state", fail_final_snapshot)
            await still.command("resolve_phase", {}, error=True)
        assert failed == [state.combat_id]
        assert await still.snapshot() == (before, player)
        assert await db_queries.get_player(guest) == guest_before
        assert published_payloads(still.sd.room) == events
        await still.drain()
    guest_after = await db_queries.get_player(guest)
    outsider_after = await db_queries.get_player(outsider)
    assert guest_after is not None and key not in guest_after["flags"]
    assert outsider_after is not None and outsider_after["flags"][key] == charm
    assert still.last_result["outcome"] == "victory"
    assert still.last_result["xp_granted"] == 5000
    assert {drop["item_id"] for drop in still.last_result["loot"]} == {"absorbed_memories"}


async def test_discover_check_cannot_reveal_still_anchors(still):
    entry, state = await enter(still)
    record = state.family_records["still"]
    events = published_payloads(still.sd.room)
    search_target = entry["still"]["search_actions"][0]["target_id"]
    for target in (search_target, record["owner_id"], *record["anchor_ids"]):
        roll = {
            "kind": "discover",
            "synergy_context": "none",
            "skill": "perception",
            "target": target,
            "hearing_only": False,
        }
        refusal = await still.command("check", {"roll": roll}, error=True)
        assert refusal == "Still discovery requires a declared Interact search action.", target
    assert (await still.reload()).family_records["still"]["revealed_ids"] == []
    assert published_payloads(still.sd.room) == events


async def test_still_held_search_retains_its_saved_roll(still, rolls):
    from acceptance.combat_harness_helpers import set_favor

    response, _ = await enter(still)
    search = response["still"]["search_actions"][0]
    await set_favor(still, "kismet", 40)
    await declare(still, kind="interact", action=search["action"])
    with rolls({20: [20]}):
        offer = (await still.command("resolve_phase", {}))["fate_offer"]
    assert (offer["roller_id"], offer["roll_kind"], offer["die"]) == (still.players[0], "skill", 20)
    pending = await still.reload()
    stored = pending.ally_continuation["steps"]["still_search"]["skill"]
    assert (stored["roll"], stored["dc"]) == (20, search["dc"])
    assert pending.family_records["still"]["revealed_ids"] == []
    with rolls({}):
        await fresh_session(still, pending)
        packets = await still.drain()
    [receipt] = [packet for packet in packets if packet.get("action") == search["action"]]
    assert (receipt["resolved"], receipt["roll"], receipt["skill"], receipt["dc"]) == (
        True,
        20,
        search["skill"],
        search["dc"],
    )
    state = await still.reload()
    assert state.ally_continuation is None
    assert state.family_records["still"]["revealed_ids"] == state.family_records["still"]["anchor_ids"][:1]


@pytest.mark.parametrize("started", [False, True])
async def test_still_held_touch_rechecks_range_only_before_execution(still, rolls, started):
    from acceptance.combat_harness_helpers import set_favor

    victim = still.players[0]
    if not started:
        await still.pool.execute(
            """UPDATE players SET data = data || '{"class":"whisper"}'::jsonb WHERE player_id=$1""", victim
        )
    response, state = await enter(still)
    await search_round(still, response["still"]["search_actions"][0], rolls=rolls)
    await declare(still, **strike(state.family_records["still"]["anchor_ids"][0]))
    with rolls({20: 1, 6: [6]}):
        await still.drain()
    state = await still.reload()
    owner = state.family_records["still"]["owner_id"]
    if not started:
        assert "whisper_thought_shield" in state.get_participant(victim).reaction_ids
    center = state.spatial["positions"][owner]
    state.spatial["positions"][victim] = {**center, "x": center["x"] + 50}
    before = state.get_participant(victim).hp_current
    await still.persist()
    await declare(still, actor_id=owner, **strike(victim, action="Serenity's Touch"))
    with rolls({}):
        await still.command("resolve_phase", {})
    pending = await still.reload()
    assert pending.held_actions[0]["declaration"]["action"] == "Serenity's Touch"
    assert "execution_receipt" not in pending.held_actions[0]
    if started:
        await set_favor(still, "kismet", 40)
        with rolls({6: [3, 4], 20: [1]}):
            offer = (await still.command("resolve_phase", {}))["fate_offer"]
        assert (offer["roller_id"], offer["roll_kind"], offer["die"]) == (victim, "save", 1)
        pending = await still.reload()
        head = pending.held_actions[0]
        assert head["execution_receipt"]["action"] == "serenity's touch"
        assert head["still_touch"]["landed"]["damage"] == 7
        assert pending.get_participant(victim).hp_current == before - 7

    radius = pending.get_participant(owner).hollow["corruption_aura"]
    pending.spatial["positions"][victim] = {**center, "x": center["x"] + radius + 1}
    pending = await still.persist()
    with rolls({} if started else {6: 3, 20: 1}):
        await fresh_session(still, pending)
        result = await still.command("resolve_phase", {})
    assert result["next"]["waiting_on"] is None
    [receipt] = [packet for packet in result["packets"] if packet["actor_id"] == owner]
    state = await still.reload()
    target = state.get_participant(victim)
    if started:
        assert receipt["resolved"] and receipt["damage"] == 7 and receipt["charmed"]
        assert target.hp_current == before - 7
    else:
        assert receipt == {"actor_id": owner, "resolved": False, "reason": "Target is outside the Still's zone."}
        assert target.hp_current == before
        assert not any(condition["type"] == "charmed" for condition in target.conditions)
        assert state.get_participant(owner).last_action_execution is None
