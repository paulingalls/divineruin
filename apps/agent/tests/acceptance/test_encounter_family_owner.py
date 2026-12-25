# proof-family: combat
"""Registered fights use renamed pack creatures and their unchanged encounter templates."""

import pytest
from acceptance.choir_harness import ChoirFight, ability, defend, enemy_declaration
from acceptance.combat_harness_helpers import fresh_session, pos
from acceptance.combat_harness_helpers import isolated_content_cache as isolated_content_cache
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.disruption_reactions_harness import open_stage
from acceptance.encounter_owner_fixtures import alternate_owner_pack as alternate_owner_pack
from acceptance.encounter_owner_fixtures import alternate_owner_seed as alternate_owner_seed
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_architect_fight import WORKS, declare_attack
from acceptance.test_architect_fight import enter as enter_works
from acceptance.test_architect_legendary import spend
from acceptance.test_choir_fight import assert_available, finish_round
from acceptance.test_guardian_intercept import tool_receipt
from acceptance.test_opportunity_strike import participant
from acceptance.test_still_anchors import declare, enemy_snapshot, enter, hit, search_round, spell

import combat_spatial

pytestmark = [pytest.mark.pack_acceptance, pytest.mark.usefixtures("alternate_owner_pack")]


async def test_renamed_architect_entombs_and_reenters(rolls) -> None:
    fight = GnasherHarness()
    try:
        await fight.prepare((20,), companion=None, location=WORKS)
        state = await enter_works(fight, "hollow_architect")
        record = state.family_records["architect"]
        owner, wall = record["owner_id"], record["structure_ids"][0]
        actor = participant(state, owner)
        assert (actor.creature_id, actor.role) == ("alternate_architect", "named")
        assert {effect["name"] for effect in actor.deferred_effects} == {"Alien Intelligence", "hollow"}
        facts = (await fight.command("query_info", {"kind": "combat", "target_id": owner}))["architect"]
        assert {action["id"] for action in facts["legendary"]["actions"]} == {
            "Geometry Strike",
            "Shift Wall",
            "Reshape",
        }

        victim = fight.players[0]
        combat_spatial.place(state, victim, pos(5))
        combat_spatial.place(state, owner, pos(0))
        await fight.persist()
        await declare_attack(fight, owner, victim, "Entomb")
        with rolls({20: [1], 6: 4}):
            packet = next(p for p in await fight.drain() if p["actor_id"] == owner)
        chamber = packet["chamber_id"]
        state = await fight.reload()
        assert participant(state, chamber).type == "structure"
        assert [(c["type"], c["source"]) for c in participant(state, victim).conditions] == [("restrained", chamber)]

        wall_geometry = combat_spatial.require_spatial(state)["structures"][wall]
        moved = {edge: {**point, "y": point["y"] + 30} for edge, point in wall_geometry.items()}
        await declare(fight, actor_id=owner, kind="defend", reshape=[])
        await fight.command("resolve_phase", {})
        result = await spend(fight, owner, "Shift Wall", operations=[{"kind": "move_wall", "wall_id": wall, **moved}])
        assert result["legendary_actions_remaining"] == 2
        assert result["packets"][0]["reshape"] == [{"kind": "move_wall", "section_id": wall}]
        with rolls({8: 2, 6: 4}):
            await fight.drain()
        await fight.command("end_combat", {"outcome": "fled"})
        await fresh_session(fight)
        after = await enter_works(fight, "hollow_architect")
        assert participant(after, owner).creature_id == "alternate_architect"
        assert participant(after, chamber).is_dead
        assert chamber not in combat_spatial.require_spatial(after).get("chambers", {})
        assert combat_spatial.require_spatial(after)["structures"][wall] == moved
    finally:
        await fight.close()


async def test_renamed_choir_exposes_suppresses_and_reenters(rolls) -> None:
    fight = ChoirFight()
    try:
        await fight.setup(("cleric", "mage", "diplomat"))
        entry = await fight.enter()
        assert fight.encounter_id == "hollow_choir"
        assert (fight.owner.creature_id, fight.owner.category) == ("alternate_choir", "named")
        assert fight.owner.condition_immunities == {"grappled": "No Physical Form", "restrained": "No Physical Form"}
        effects = {effect["name"]: effect["source"] for effect in fight.owner.deferred_effects}
        assert effects.keys() == {"Memory Predator", "Stolen Melody", "hollow"}
        assert effects["Stolen Melody"]["description"] == "The DM speaks in the stolen voice."
        assert not {"corruption_aura", "resonance_on_death"} & effects["hollow"].keys()
        search = entry["choir"]["search_actions"][1]["action"]
        mage = fight.players[1]
        await fight.declare([{"kind": "interact", "actor_id": mage, "action": search}])
        with rolls({20: 20}):
            packets = await fight.drain()
        assert next(p for p in packets if p.get("action") == search)["choir"]["phase"] == "exposed"

        hp = fight.owner.hp_current
        await fight.declare([ability(mage, "arcane_magic_missile", fight.owner_id)])
        with rolls({4: 3, 20: 20}):
            packets = await fight.drain()
        assert any(p.get("cast", {}).get("damage_results") for p in packets)
        assert participant(await fight.reload(), fight.owner_id).hp_current < hp

        target = mage
        origin = combat_spatial.position(fight.state.spatial, fight.owner_id)
        combat_spatial.place(fight.state, target, {**origin, "x": origin["x"] + 5})
        await fight.persist()
        chord = next(a for a in fight.roster(entry)["executable_actions"] if a["id"] == "Dissonant Chord")
        await fight.declare([enemy_declaration(fight.owner_id, chord, target)])
        with rolls({20: 20}):
            window = await open_stage(fight, "pre_roll")
        assert window["actor_id"] == fight.owner_id
        assert "diplomat_objection" not in {reaction["id"] for reaction in window["reactions"]}
        refused = await tool_receipt(fight, fight.players[2], "activate", {"id": "diplomat_objection"})
        assert refused.is_error and "no effect on Hollow" in refused.output
        with rolls({20: 1, 6: 4, 8: 2}):
            await fight.drain()

        target = fight.players[0]
        combat_spatial.place(fight.state, target, combat_spatial.position(fight.state.spatial, fight.owner_id))
        await fight.persist()
        with rolls({6: 4, 20: 20}):
            response, packets = await finish_round(fight, ability(fight.owner_id, "Silence Void", target))
        assert any(p.get("silence_zone") for p in packets)
        await fight.reload()
        assert_available(fight, response, "suppressed", occupied=True)
        chord = next(a for a in fight.roster(response)["executable_actions"] if a["id"] == "Dissonant Chord")
        attack = enemy_declaration(fight.owner_id, chord, target)
        assert "Choir abilities are suppressed" in await fight.declare([attack], error=True)
        with rolls({6: 4, 20: 20}):
            await finish_round(fight, defend(fight.owner_id))
        before = await fight.reload()
        owner = participant(before, fight.owner_id)
        assert not owner.family_marks["choir"]["suppression"]["active"]
        phase = before.family_records["choir"]["phase"]
        await fight.command("end_combat", {"outcome": "fled"})
        assert (await fight.reopen_home())["choir"]["encounter_id"] == "hollow_choir"
        await fight.enter(reentry=True)
        assert fight.encounter["phase"] == phase
        assert fight.owner.hp_current == owner.hp_current
        assert fight.owner.family_marks["choir"]["reaction"] == owner.family_marks["choir"]["reaction"]
    finally:
        await fight.close()


async def test_renamed_still_reveals_wakes_and_reenters(rolls) -> None:
    fight = GnasherHarness()
    try:
        await fight.prepare((18,), companion=None, location="ashmark_still")
        entry, state = await enter(fight)
        assert state.encounter_id == "hollow_still"
        record = state.family_records["still"]
        owner, anchors = record["owner_id"], record["anchor_ids"]
        assert len(anchors) == 6
        actor = participant(state, owner)
        assert actor.creature_id == "alternate_still" and actor.deferred_effects == []
        assert next(row for row in entry["participants"] if row["id"] == owner)["actions"] == []
        result = await search_round(fight, entry["still"]["search_actions"][0], rolls=rolls)
        assert result["still"]["revealed_anchor_ids"] == anchors[:1]
        damage = await hit(fight, anchors[0], rolls=rolls)
        assert damage is not None and damage > 0
        state = await fight.reload()
        assert state.family_records["still"]["pending_rejection"]["anchor_id"] == anchors[0]
        await declare(fight, actor_id=owner, **spell("Rejection"))
        with rolls({20: 20, 6: 5}):
            packets = await fight.drain()
        assert next(p for p in packets if p.get("action") == "Rejection")["origin_anchor_id"] == anchors[0]
        before = await fight.reload()
        await fight.command("end_combat", {"outcome": "fled"})
        await fresh_session(fight)
        reentry, after = await enter(fight)
        assert after.encounter_id == state.encounter_id
        assert reentry["still"]["revealed_anchor_ids"] == anchors[:1]
        assert enemy_snapshot(after) == enemy_snapshot(before)
    finally:
        await fight.close()
