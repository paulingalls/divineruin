import json

import pytest
from _kismet_fate_fixtures import attack, defend
from combat._round_checkpoint_helpers import Fight
from combat._round_checkpoint_helpers import checkpoint_fight as checkpoint_fight
from combat._round_checkpoint_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from combat.test_round_checkpoint import assert_registered_entry_captures_committed_party

import architect_scene
import choir_scene
import combat_structures
import db_mutations
import dice
import still_scene

# Authored boss scenes and Kismet's Fate offer provide the retained checkpoint routes.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    ("encounter", "location", "scene"),
    (
        ("hollow_choir", "greyvale_ruins_inner", choir_scene),
        ("hollow_still", "ashmark_still", still_scene),
        ("hollow_architect", "ashmark_architect_works", architect_scene),
    ),
)
async def test_retained_entry_owns_a_new_checkpoint(fight: Fight, encounter, location, scene, monkeypatch) -> None:
    await fight.prepare(location)
    await fight.start(encounter)
    state = fight.session.combat_state
    if scene is choir_scene:
        host = fight.ids[0]
        monkeypatch.setattr("check_resolution.dice_roll", lambda *a, **kw: dice.DiceResult("d20", [20], [], 20))
        await fight.declare(
            {"kind": "interact", "actor_id": host, "action": "choir_search_perception"},
            *[defend(p.id) for p in state.participants if p.id != host],
        )
    elif scene is still_scene:
        host, guest = fight.ids
        monkeypatch.setattr("check_resolution.dice_roll", lambda *a, **kw: dice.DiceResult("d20", [20], [], 20))
        await fight.declare({"kind": "interact", "actor_id": host, "action": "still_search_perception"}, defend(guest))
    else:
        await fight.declare()
    await fight.finish_round(2)
    if scene is still_scene:
        state = fight.session.combat_state
        anchor = state.family_records["still"]["revealed_ids"][0]
        state.spatial["positions"][host] = state.spatial["positions"][anchor].copy()
        await fight.declare(attack(host, anchor, state.get_participant(host).action_pool[0]["name"]), defend(guest))
        await fight.finish_round(3)
    before = await fight.row()
    assert len(before["round_checkpoints"]) == 2
    if scene is choir_scene:
        assert before["family_records"]["choir"]["phase"] == "exposed"
    elif scene is still_scene:
        assert before["family_records"]["still"]["illusion"] is not None
    else:
        architect = fight.session.combat_state.get_participant(before["family_records"]["architect"]["owner_id"])
        assert architect.legendary_capacity > 0
        architect.legendary_actions = 0
        state = fight.session.combat_state
        reaction_wall = f"{architect.id}_reaction_wall_{state.round_number}"
        combat_structures.add_wall(
            state, reaction_wall, "Architect's reaction wall", {"x": 5, "y": -3, "z": 0}, {"x": 5, "y": 3, "z": 0}
        )
        state.family_records["architect"]["structure_ids"].append(reaction_wall)
    await fight.call("end_combat", outcome="fled")
    assert await db_mutations.load_combat_state(before["combat_id"], conn=fight.pool) is None
    flags = json.loads(await fight.pool.fetchval("SELECT data FROM players WHERE player_id=$1", fight.ids[0]))["flags"]
    dormant = json.loads(flags[scene.key(location)])
    assert dormant["status"] == "dormant"
    assert "round_checkpoints" not in dormant.get("snapshot", {})
    await fight.start(encounter)
    after = await fight.reload()
    assert after["combat_id"] != before["combat_id"]
    assert [snapshot["round_number"] for snapshot in after["round_checkpoints"]] == [before["round_number"]]
    await fight.assert_snapshot(after)
    if scene is choir_scene:
        assert after["family_records"]["choir"]["phase"] == "exposed"
    elif scene is still_scene:
        assert after["family_records"]["still"]["illusion"] is None
    else:
        owner = fight.session.combat_state.get_participant(after["family_records"]["architect"]["owner_id"])
        assert owner.legendary_actions == owner.legendary_capacity == architect.legendary_capacity
        assert fight.session.combat_state.get_participant(reaction_wall).is_dead
        assert reaction_wall not in after["spatial"]["structures"]


async def test_wrap_fate_offer_keeps_the_previous_boundary(fight: Fight, rolls) -> None:
    from conditions import apply_condition, has_condition

    await fight.prepare("ashmark_still")
    host, guest = fight.ids
    await fight.start("hollow_still")
    await fight.declare({"kind": "interact", "actor_id": host, "action": "still_search_perception"}, defend(guest))
    with rolls({20: [20]}):
        await fight.finish_round(2)
    before = await fight.row()
    state = fight.session.combat_state
    actor = state.get_participant(host)
    record = state.family_records["still"]
    (anchor,) = record["revealed_ids"]
    actor.conditions = apply_condition(actor.conditions, "frightened", source=record["owner_id"], duration=3)
    state.spatial["positions"][host] = state.spatial["positions"][anchor].copy()
    await fight.declare(attack(host, anchor, actor.action_pool[0]["name"]), defend(guest))
    with rolls({20: 1}):
        await fight.call("resolve_phase")
    await fight.pool.execute(
        "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
        host,
        json.dumps({"divine_favor": {"patron": "kismet", "level": 40, "max": 100}}),
    )
    fight.session.member_state(host).patron_id = "kismet"
    with rolls({20: [19]}):
        held = (await fight.call("resolve_phase"))["fate_offer"]
    assert held["roll_kind"] == "save" and held["roller_id"] == host
    paused = await fight.reload()
    assert paused["round_number"] == 3 and paused["wrap_continuation"] is not None
    assert paused["round_checkpoints"] == before["round_checkpoints"]
    assert paused["family_records"]["still"].get("illusion") is None
    with rolls({6: 1}):
        await fight.call("activate", id="kismet_fates_thread", offer_id=held["offer_id"], keep="original")
        await fight.finish_round(3)
    restored = await fight.reload()
    assert restored["round_checkpoints"][0] == before["round_checkpoints"][-1]
    assert len(restored["round_checkpoints"]) == 2
    assert restored["family_records"]["still"]["illusion"]["round"] == 3
    assert not has_condition(fight.session.combat_state.get_participant(host).conditions, "frightened")
    await fight.assert_snapshot(restored)


ENTRIES = (
    ("hollow_still", "ashmark_still"),
    ("hollow_architect", "ashmark_architect_works"),
    ("hollowed_scout", "greyvale_ruins_inner"),
    ("hollow_choir", "greyvale_ruins_inner"),
)


@pytest.mark.parametrize(("encounter", "location"), ENTRIES)
async def test_registered_entry_captures_committed_party(fight: Fight, encounter, location) -> None:
    await assert_registered_entry_captures_committed_party(fight, encounter, location)
