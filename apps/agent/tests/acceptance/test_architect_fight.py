# proof-family: combat
from copy import deepcopy
from dataclasses import replace
from unittest.mock import patch

import pytest
from acceptance.combat_harness_helpers import fresh_session
from acceptance.combat_harness_helpers import isolated_content_cache as isolated_content_cache
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.combat_harness_helpers import pos as pos
from acceptance.gnasher_harness import GnasherHarness
from livekit.agents import Agent, AgentSession
from livekit.agents.llm import ToolError
from sample_fixtures import published_payloads

import architect_scene
import combat_spatial
import combat_structures
import db_mutations
import db_queries
import encounter_registry
import event_types as E
from combat_agent import CombatAgent
from db_mutations_concentration import update_player_concentration
from db_mutations_resonance import read_player_resonance
from dice import scripted_rolls
from mode_tools import enter_mode
from movement_tools import move_player
from query_tools import query_info
from scene_tools import enter_location
from session_data import SessionData

pytestmark = pytest.mark.pack_acceptance

STILL = "ashmark_still"
WORKS = "ashmark_architect_works"


async def enter(harness: GnasherHarness, expected_template: str = "hollow_architect"):
    scene = await harness.command(enter_location.id, {"location_id": WORKS})
    entry = scene["architect"]
    assert entry["encounter_id"] == expected_template
    assert entry["entry"] == f'enter_mode(mode="combat", encounter_id="{entry["encounter_id"]}")'
    await harness.command(enter_mode.id, {"mode": "combat", "encounter_id": entry["encounter_id"]})
    assert isinstance(harness.session.current_agent, CombatAgent)
    state = await harness.reload()
    assert (state.location_id, state.encounter_id) == (WORKS, entry["encounter_id"])
    return state


@pytest.mark.parametrize("levels,warns", [((16, 16), True), ((17, 17), True), ((17, 18), False), ((18, 18), False)])
async def test_works_entry(reset_db_pool, rolls, levels, warns):
    harness = GnasherHarness()
    try:
        await harness.prepare(levels, companion=None, location=STILL, tools=(move_player,))
        scene = await harness.command(enter_location.id, {"location_id": STILL})
        destination = scene["location"]["exits"]["northwest"]["destination"]
        assert destination == WORKS
        with rolls({20: [20, 20]} if levels == (18, 18) else {}):
            moved = await harness.command(move_player.id, {"destination_id": destination})
            if levels == (18, 18):
                back = moved["location"]["exits"]["southeast"]["destination"]
                assert (await harness.command(move_player.id, {"destination_id": back}))["moved"]
                assert (await harness.command(move_player.id, {"destination_id": destination}))["moved"]
        assert moved["moved"]
        assert ("level 20" in moved.get("level_warning", "")) if warns else "level_warning" not in moved
        assert moved["location"]["exits"]["southeast"]["destination"] == STILL
        for pid in harness.players:
            row = await db_queries.get_player(pid)
            assert row is not None and row["location_id"] == WORKS
        state = await enter(harness)
        assert state.family_records.get("architect") is not None
        owner = state.get_participant(state.family_records["architect"]["owner_id"])
        assert owner is not None and owner.creature_id == "hollow_architect"
        assert len(state.family_records["architect"]["structure_ids"]) == 2
    finally:
        await harness.close()


async def reopen(harness: GnasherHarness):
    await harness.session.aclose()
    if harness.sd.background is not None:
        await harness.sd.background.stop()
    harness.sd = SessionData(player_id=harness.players[0], location_id=WORKS, room=harness.sd.room)
    harness.session = AgentSession(llm=harness.model, max_tool_steps=5, userdata=harness.sd)
    await harness.session.start(
        Agent(instructions="Execute the command.", tools=[enter_mode, query_info, enter_location])
    )


@pytest.fixture
async def fight(reset_db_pool):
    harness = GnasherHarness()
    try:
        await harness.prepare((20,), companion=None, location=WORKS)
        await enter(harness)
        yield harness
    finally:
        await harness.close()


async def test_end_combat_surfaces_registered_family_settlement(fight, monkeypatch):
    cue = "The sentinel's last bell falls quiet."

    async def end_sentinel(session, state, outcome, **deps):
        pass

    family = replace(
        next(family for family in encounter_registry.installed_families() if family.key == "architect"),
        key="sentinel",
        owner_id="sentinel",
        end=end_sentinel,
        settlement_facts=lambda state, loot: {"cue": cue},
    )
    monkeypatch.setitem(encounter_registry._installed(), family.key, family)

    result = await fight.command("end_combat", {"outcome": "fled"})

    assert result["sentinel"] == {"cue": cue}
    summary = " ".join(message.text_content or "" for message in fight.session.current_agent.chat_ctx.messages())
    assert cue in summary


async def declare_attack(harness, actor, target, action):
    state = await harness.reload()
    await harness.command(
        "declare_phase",
        {
            "declarations": [
                {
                    "reshape": [],
                    "quick_fingers_mode": "",
                    "quick_fingers_item": "",
                    "kind": "attack",
                    "actor_id": actor,
                    "target_id": target,
                    "action": action,
                    "held_item_id": "",
                    "rider": "",
                },
                *[{"reshape": [], "kind": "defend", "actor_id": p} for p in state.initiative_order if p != actor],
            ],
        },
    )


async def attack(harness, actor, target, action, *, face: int | None = 15, damage=4, faces=None):
    await declare_attack(harness, actor, target, action)
    if faces is None:
        faces = {} if face is None else {20: [face]}
        if face != 1:
            faces[8] = [damage] * (2 if face == 20 else 1)
    with scripted_rolls(faces):
        packets = await harness.drain()
    return next(p for p in packets if p["actor_id"] == actor)


@pytest.mark.parametrize("case", ["clear", "miss", "wall", "end", "beyond", "high", "off_path", "structure", "overlap"])
async def test_construct_slam(fight, case):
    state = await fight.reload()
    owner_id = state.family_records["architect"]["owner_id"]
    player_id = fight.players[0]
    combat_spatial.place(state, owner_id, pos(0))
    origin = (
        pos(3, 4, 4)
        if case == "clear"
        else pos(5, 0, 22)
        if case == "high"
        else pos(0)
        if case == "overlap"
        else pos(5)
    )
    if case == "high":
        combat_spatial.place(state, owner_id, pos(0, 0, 20))
    combat_spatial.place(state, player_id, origin)
    if case in {"wall", "end", "beyond", "high", "off_path", "structure"}:
        x = {"wall": 10, "end": 20, "beyond": 21, "high": 10, "off_path": 10, "structure": 5}[case]
        if case == "wall":
            combat_structures.add_wall(state, "far", "Far wall", pos(12, -2), pos(12, 2))
            state.get_participant(player_id).damage_affinities = {"resistant": ["bludgeoning"]}
        combat_structures.add_wall(state, "near", "Near wall", pos(x, 1 if case == "off_path" else -4), pos(x, 4))
    await fight.persist()
    target = "near" if case == "structure" else player_id
    if case == "overlap":
        faces = {}
    elif case == "miss":
        faces = {20: [1]}
    else:
        force_and_collision = [4, 2, 2] if case in {"wall", "end"} else [4]
        faces = {20: [15], 10: [1, 1], 6: force_and_collision}
    summary = await attack(fight, owner_id, target, "Construct Slam", faces=faces)
    collision = summary.get("collision")
    state = await fight.reload()
    if case == "overlap":
        assert not summary["resolved"] and "horizontal" in summary["reason"]
    elif case == "miss":
        assert not summary["hit"] and state.get_participant(target).hp_current == 100
        assert state.spatial["positions"][target] == origin
    elif case == "structure":
        assert summary["hit"] and state.get_participant(target).hp_current == 20
        assert state.spatial["positions"][target] == pos(5)
    else:
        assert summary["hit"] and summary["bonus_damage_type"] == "force" and summary["bonus_damage"] == 4
        end = state.spatial["positions"][target]
        if case in {"wall", "end"}:
            assert summary["push"]["wall_id"] == "near"
            assert end == pytest.approx(pos(10 if case == "wall" else 20))
            assert not combat_structures.blocks_path(end, origin, state.spatial["structures"]["near"])
            assert collision["damage"] == (2 if case == "wall" else 4)
            assert state.get_participant(target).hp_current == (91 if case == "wall" else 86)
        else:
            expected = pos(12, 16, 4) if case == "clear" else pos(20, 0, 22 if case == "high" else 0)
            assert end == pytest.approx(expected)
            assert state.get_participant(target).hp_current == 90
            assert collision is None


@pytest.mark.parametrize("case", ["edge", "outside", "destroyed", "unrelated", "normal_hit"])
async def test_geometry_strike(fight, case):
    state = await fight.reload()
    record = state.family_records["architect"]
    owner, wall = record["owner_id"], record["structure_ids"][0]
    player = fight.players[0]
    combat_spatial.place(state, player, pos(15, 4.999 if case in {"outside", "normal_hit"} else 5))
    if case in {"destroyed", "unrelated"}:
        ruined = state.get_participant(wall)
        combat_structures.collapse_wall(state, ruined)
        if case == "unrelated":
            combat_structures.add_wall(state, "unowned", "Other wall", pos(15, 10), pos(35, 10))
    await fight.persist()
    fight.sd.room.local_participant.publish_data.reset_mock()
    summary = await attack(
        fight, owner, player, "Geometry Strike", face=None if case == "edge" else 15 if case == "normal_hit" else 1
    )
    state = await fight.reload()
    assert state.get_participant(player).hp_current == (90 if case in {"edge", "normal_hit"} else 100)
    if case == "edge":
        assert summary["automatic_hit"] is True and "roll" not in summary
        assert not any(event["type"] == E.DICE_ROLL for event in published_payloads(fight.sd.room))
    else:
        assert summary["roll"] == (15 if case == "normal_hit" else 1)


async def test_lethal_hit_collapses_owned_walls_and_settles_once(fight, rolls, monkeypatch):
    state = await fight.reload()
    record = state.family_records["architect"]
    owner = record["owner_id"]
    player = fight.players[0]
    state.get_participant(owner).hp_current = 1
    await fight.pool.execute("UPDATE players SET data=data || $2::jsonb WHERE player_id=$1", player, '{"class":"mage"}')
    before_resonance = (await read_player_resonance(player))["current"]
    before_player = await db_queries.get_player(player)
    assert before_player is not None
    before_xp = before_player.get("xp", 0)
    already_destroyed = combat_structures.add_wall(state, "ruined", "Ruined wall", pos(30, 20), pos(30, 40))
    record["structure_ids"].append(already_destroyed.id)
    combat_structures.collapse_wall(state, already_destroyed)
    combat_spatial.place(state, player, pos(11))
    combat_structures.add_wall(state, "unrelated", "Other wall", pos(40, 0), pos(40, 20))
    await fight.persist()
    original = db_mutations.save_combat_state
    snapshots = []
    fail_once = True

    async def capture(combat_id, data, **kwargs):
        nonlocal fail_once
        await original(combat_id, data, **kwargs)
        if any(p["id"] == owner and p["hp_current"] == 0 for p in data["participants"]):
            snapshots.append(deepcopy(data))
            if fail_once:
                fail_once = False
                raise ToolError("Injected after lethal snapshot write")

    monkeypatch.setattr(db_mutations, "save_combat_state", capture)
    await declare_attack(fight, player, owner, "Longsword")
    before = await fight.snapshot()
    fight.sd.room.local_participant.publish_data.reset_mock()
    with rolls({20: [20, 20], 8: [4, 4]}):
        failed = await fight.command("resolve_phase", {}, error=True)
    assert "Injected after lethal snapshot write" in failed
    assert await fight.snapshot() == before
    assert not published_payloads(fight.sd.room)
    with rolls({20: [20, 20], 8: [4, 4]}):
        await fight.command("resolve_phase", {})
    with rolls({}):
        before_settlement = await fight.snapshot()
        fight.sd.room.local_participant.publish_data.reset_mock()
        delete = db_mutations.delete_combat_state

        async def fail_after_delete(combat_id, **kwargs):
            await delete(combat_id, **kwargs)
            raise ToolError("Injected after settlement delete")

        with patch.object(db_mutations, "delete_combat_state", fail_after_delete):
            failed = await fight.command("resolve_phase", {}, error=True)
            assert "Injected after settlement delete" in failed
        assert await fight.snapshot() == before_settlement
        assert not published_payloads(fight.sd.room)
        await fight.drain()
    assert snapshots
    collapse = snapshots[-1]
    assert set(collapse["spatial"]["structures"]) == {"unrelated"}
    assert collapse["family_records"]["architect"]["phase"] == "destroyed"
    for wall in (p for p in collapse["participants"] if p["id"] in record["structure_ids"]):
        assert wall["hp_current"] == 0 and wall["is_dead"] and wall["is_fallen"]
    assert fight.last_result["outcome"] == "victory"
    assert await db_mutations.load_combat_state(state.combat_id) is None
    assert fight.last_result["defeated_enemies"] == ["The Architect"]
    assert fight.last_result["xp_total"] == fight.last_result["xp_granted"] == 5000
    assert (await read_player_resonance(player))["current"] == before_resonance + 8
    assert fight.last_result["architect"]["cue"] == state.get_participant(owner).catalog_narration["death_cue"]
    row = await db_queries.get_player(player)
    assert row is not None and row["xp"] == before_xp + 5000
    scene_receipt = architect_scene.read(row, WORKS)
    assert scene_receipt is not None and scene_receipt["status"] == "destroyed"
    await reopen(fight)
    scene = await fight.command(enter_location.id, {"location_id": WORKS})
    assert scene["architect"] is None
    refusal = await fight.command(enter_mode.id, {"mode": "combat", "encounter_id": "hollow_architect"}, error=True)
    assert "destroyed" in refusal
    assert await db_queries.get_player(player) == row


async def setup_held_attack(fight, action):
    state = await fight.reload()
    owner, player = state.family_records["architect"]["owner_id"], fight.players[0]
    await fight.pool.execute(
        "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1",
        player,
        '{"divine_favor":{"patron":"kismet","level":40,"max":100}}',
    )
    await update_player_concentration(player, "divine_bless")
    fight.sd.concentration.spell_id = "divine_bless"
    if action == "Construct Slam":
        combat_spatial.place(state, owner, pos(0))
        combat_spatial.place(state, player, pos(5))
        combat_structures.add_wall(state, "collision", "Collision wall", pos(10, -5), pos(10, 5))
    else:
        combat_spatial.place(state, player, pos(15, 5))
    await fight.persist()
    await declare_attack(fight, owner, player, action)
    await fight.command("resolve_phase", {})
    return owner, player


async def reload_held(fight, state):
    await fresh_session(fight, state)
    fight.sd.concentration.spell_id = "divine_bless"


async def test_construct_slam_resumes_base_and_collision_saves_once(fight, rolls):
    owner, player = await setup_held_attack(fight, "Construct Slam")
    with rolls({20: [19]}):
        attack_offer = (await fight.command("resolve_phase", {}))["fate_offer"]
    assert (attack_offer["roll_kind"], attack_offer["roller_id"]) == ("attack", owner)
    with rolls({}):
        await reload_held(fight, await fight.reload())
    with rolls({10: [1, 1], 6: [4]}):
        window = await fight.command("resolve_phase", {})
    assert window["next"]["waiting_on"]["stage"] == "post_roll"
    with rolls({20: [19]}):
        base_offer = (await fight.command("resolve_phase", {}))["fate_offer"]
    assert (base_offer["roll_kind"], base_offer["roller_id"]) == ("save", player)
    state = await fight.reload()
    assert state.get_participant(player).hp_current == 90
    assert state.spatial["positions"][player] == pos(5)
    with rolls({}):
        await reload_held(fight, state)
    with rolls({6: [2, 2], 20: [19]}):
        collision_offer = (await fight.command("resolve_phase", {}))["fate_offer"]
    assert (collision_offer["roll_kind"], collision_offer["roller_id"]) == ("save", player)
    state = await fight.reload()
    pushed = state.spatial["positions"][player]
    assert pushed == pytest.approx(pos(10))
    assert state.get_participant(player).hp_current == 86
    with rolls({}):
        await reload_held(fight, state)
        resolved = await fight.command("resolve_phase", {})
    result = next(p for p in resolved["packets"] if p["actor_id"] == owner)
    assert result["damage"] == 10 and result["bonus_damage"] == 4 and result["collision"]["damage"] == 4
    state = await fight.reload()
    assert state.get_participant(player).hp_current == 86 and state.spatial["positions"][player] == pushed
    await fight.command(
        "declare_phase",
        {
            "declarations": [
                {
                    "reshape": [],
                    "movement_mode": "ground",
                    "kind": "move",
                    "nythera_step": False,
                    "actor_id": player,
                    "destination": pos(5),
                }
            ]
        },
    )


async def test_geometry_strike_resumes_automatic_damage_after_target_moves(fight, rolls):
    owner, player = await setup_held_attack(fight, "Geometry Strike")
    with rolls({8: [4], 20: [19]}):
        offer = (await fight.command("resolve_phase", {}))["fate_offer"]
    assert (offer["roll_kind"], offer["roller_id"]) == ("save", player)
    state = await fight.reload()
    assert state.get_participant(player).hp_current == 90
    combat_spatial.place(state, player, pos(0))
    state = await fight.persist()
    with rolls({}):
        await reload_held(fight, state)
        resolved = await fight.command("resolve_phase", {})
    result = next(p for p in resolved["packets"] if p["actor_id"] == owner)
    assert result["automatic_hit"] and result["damage"] == 10
    assert (await fight.reload()).get_participant(player).hp_current == 90


@pytest.mark.parametrize("starts_near", [True, False])
async def test_geometry_strike_uses_position_after_pre_roll_window(fight, rolls, starts_near):
    state = await fight.reload()
    player_id = fight.players[0]
    owner_id = state.family_records["architect"]["owner_id"]
    player = state.get_participant(player_id)
    assert player is not None
    player.reaction_ids = ["cleric_shield_of_faith"]
    player.has_reaction_ability = True
    near, far = pos(15, 5), pos(15, 4)
    combat_spatial.place(state, player_id, near if starts_near else far)
    await fight.persist()
    await declare_attack(fight, owner_id, player_id, "Geometry Strike")
    with rolls({}):
        await fight.command("resolve_phase", {})
        paused = await fight.command("resolve_phase", {})
    assert paused["next"]["waiting_on"]["stage"] == "pre_roll"
    state = await fight.reload()
    combat_spatial.place(state, player_id, far if starts_near else near)
    state = await fight.persist()
    await fresh_session(fight, state)
    with rolls({20: [1]} if starts_near else {8: [4]}):
        resolved = await fight.command("resolve_phase", {})
    result = next(p for p in resolved["packets"] if p["actor_id"] == owner_id)
    assert (result["hit"], result.get("automatic_hit")) == ((False, None) if starts_near else (True, True))


async def test_slam_landing_leaves_same_side_ally_a_clear_heal(reset_db_pool):
    from acceptance.seeds import seed_known_spells

    harness = GnasherHarness()
    try:
        await harness.prepare((20, 20), companion=None, location=WORKS)
        patient, healer = harness.players
        await harness.pool.execute(
            "UPDATE players SET data=data || $2::jsonb WHERE player_id=$1", healer, '{"class":"cleric"}'
        )
        await seed_known_spells(harness.pool, healer, ("divine_heal_wounds",))
        state = await enter(harness)
        assert state.family_records.get("architect") is not None
        owner = state.family_records["architect"]["owner_id"]
        combat_spatial.place(state, owner, pos(0))
        combat_spatial.place(state, patient, pos(5))
        combat_spatial.place(state, healer, pos(7, 1))
        combat_structures.add_wall(state, "collision", "Collision wall", pos(10, -5), pos(10, 5))
        await harness.persist()
        summary = await attack(harness, owner, patient, "Construct Slam", faces={20: [15], 10: [1, 1], 6: [4, 2, 2]})
        assert summary["push"]["wall_id"] == "collision"
        await harness.command(
            "declare_phase",
            {
                "declarations": [
                    {
                        "kind": "ability",
                        "actor_id": healer,
                        "action": "divine_heal_wounds",
                        "targets": [patient],
                        "argument_type": "",
                    }
                ]
            },
        )
        await harness.drain()
        affected = (await harness.reload()).get_participant(patient)
        assert affected is not None and affected.hp_current > 86
    finally:
        await harness.close()
