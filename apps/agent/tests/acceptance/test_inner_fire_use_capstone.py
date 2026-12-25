# proof-family: combat
"""Exercise registered Inner Fire use in the shipped pack."""

import json

import pytest
from acceptance._guardian_intercept_fixtures import tool_receipt
from acceptance._wild_shape_hp_helpers import failed_landing_rolls_back_pools_and_events
from acceptance._wild_shape_hp_helpers import fight as fight
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.defensive_reactions_harness import defense_fight, player_row, reload_session
from acceptance.seeds import _set_race, seed_player_with_pools
from acceptance.test_paladin_oath_swear import patch_player
from sample_fixtures import make_context, published_payloads
from voice_condition_fixtures import place_actors

import db
import db_mutations_concentration
import db_mutations_resonance
import db_queries
import event_types
import racial_resonance
import spells
from activate_tools import _activate_impl
from session_data import CombatParticipant, CombatState
from spell_casting import _cast_spell_impl

pytestmark = pytest.mark.pack_acceptance
KEY = "draethar_inner_fire"


async def _hp_current(player_id: str) -> int:
    """Read the persisted HP back from players.data JSONB on real PG."""
    player = await db_queries.get_player(player_id, conn=await db.get_pool())
    assert player is not None
    return player["hp"]["current"]


async def test_draethar_inner_fire_after_overreach_cast_composes(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_m34_draethar"
    await seed_player_with_pools(pool, player_id=player_id, focus_current=18, known_spells=("arcane_fly",))
    await _set_race(pool, player_id, "draethar")
    await spells.load_spells()
    await racial_resonance.load_racial_resonance()

    ctx = make_context(player_id)
    # Seed prior accrual: a single concentration cast can't reach Overreach from 0 (max
    # concentration generation is 4). Start at 7 — this cast is IN COMBAT, so its cast-paced
    # per-round shed is SUPPRESSED (story-007, decision resonance-decay-phase-canonical: the
    # combat phase owns decay, not the cast path), so +2 lands exactly at 9 (Overreach) with no shed.
    ctx.userdata.resonance.current = 7
    ctx.userdata.combat_state = place_actors(
        CombatState(
            combat_id="cap_m34_combat",
            participants=[
                CombatParticipant(
                    id=player_id, name="Pyre", type="player", initiative=14, hp_current=28, hp_max=28, ac=14
                ),
                CombatParticipant(
                    id="hollow_1", name="Hollow", type="enemy", initiative=8, hp_current=9, hp_max=9, ac=12
                ),
            ],
            initiative_order=[player_id, "hollow_1"],
        )
    )

    # Cast arcane_fly (concentration, +2): 7 + 2 = 9 = Overreach (no in-combat shed; echo auto-rolls).
    cast = json.loads(await _cast_spell_impl(ctx, "arcane_fly"))
    assert cast["state"] == "overreach"
    assert (await db_mutations_resonance.read_player_resonance(player_id, conn=pool))["current"] == 9
    assert (await db_mutations_concentration.read_player_concentration(player_id, conn=pool))["spell_id"] == (
        "arcane_fly"
    )

    # inner_fire (real dice): drop Resonance by 3 (9 -> 6) and take 1d6 self fire damage.
    fire = json.loads(await _activate_impl(ctx, KEY))
    assert fire["resonance_reduced"] == 3
    assert 1 <= fire["fire_damage"] <= 6  # 1d6 self damage — a dice-expr regression (e.g. 2d6) trips here
    assert (await db_mutations_resonance.read_player_resonance(player_id, conn=pool))["current"] == 6
    # Participant (28) syncs from the seeded pool, so the persisted hp is source-agnostic: 28 - rolled.
    assert await _hp_current(player_id) == 28 - fire["fire_damage"]
    # The self-damage now rolls a real concentration CON save (story-008), so the cast's
    # concentration either holds or is cleanly ended — both are valid composed states. Branch on the
    # actual outcome (the packet) rather than assuming survival, and cross-check it against the
    # persisted DB: held -> packet None + spell_id retained; broken -> packet names the spell + DB null.
    persisted_conc = (await db_mutations_concentration.read_player_concentration(player_id, conn=pool))["spell_id"]
    if fire["concentration_broken"] is None:
        assert persisted_conc == "arcane_fly"  # the save held — still concentrating
    else:
        assert fire["concentration_broken"] == "arcane_fly"
        assert persisted_conc is None  # the save failed — concentration cleanly ended, persisted


async def test_activate_spends_once_per_actor_until_the_next_fight(reset_db_pool, rolls):
    async with defense_fight("warrior") as fight:
        host, guest = fight.players
        for actor in (guest, host):
            await patch_player(actor, race="draethar")
            fight.sd.member_state(actor).resonance.current = 9
        before = await player_row(guest)
        host_before = await player_row(host)
        with rolls({6: [4]}):
            activated = await tool_receipt(fight, guest, "activate", {"id": KEY})
        assert not activated.is_error, activated.output
        receipt = json.loads(activated.output)
        assert (receipt["resonance_reduced"], receipt["fire_damage"]) == (3, 4)
        spent = await player_row(guest)
        assert spent["hp"]["current"] == before["hp"]["current"] - 4
        assert spent["resonance"]["current"] == 6
        assert await player_row(host) == host_before
        assert fight.sd.member_state(guest).resonance.current == 6
        assert fight.sd.member_state(host).resonance.current == 9
        event = [
            event for event in published_payloads(fight.sd.room) if event["type"] == event_types.RESONANCE_CHANGED
        ][-1]
        assert event["caster_id"] == guest
        assert event["state"] == fight.sd.member_state(guest).resonance.state

        state = await fight.reload()
        assert state.ability_records[KEY] == {"used_by": [guest]}
        assert "inner_fire_used_by" not in state.to_dict()
        assert "draethar_inner_fire_used" not in json.dumps(state.round_checkpoints)
        await reload_session(fight)
        refused = await tool_receipt(fight, guest, "activate", {"id": KEY})
        assert refused.is_error and "Inner Fire is already spent this encounter." in refused.output
        assert await player_row(guest) == spent

        with rolls({6: [3]}):
            other = await tool_receipt(fight, host, "activate", {"id": KEY})
        assert not other.is_error, other.output
        assert json.loads(other.output)["fire_damage"] == 3
        assert (await fight.reload()).ability_records[KEY] == {"used_by": [guest, host]}

        await fight.command("end_combat", {"outcome": "fled"})
        await fight.command("enter_mode", {"mode": "combat", "encounter_id": fight.encounter_id})
        with rolls({6: [2]}):
            next_fight = await tool_receipt(fight, guest, "activate", {"id": KEY})
        assert not next_fight.is_error, next_fight.output
        assert json.loads(next_fight.output)["fire_damage"] == 2
        assert (await fight.reload()).ability_records[KEY] == {"used_by": [guest]}


@pytest.mark.parametrize("fight", ["phase:inner_fire"], indirect=True)
async def test_failed_inner_fire_rolls_back_beast_and_player_pools(fight, monkeypatch, rolls):
    with rolls({6: [6, 6]}):
        await failed_landing_rolls_back_pools_and_events(fight, monkeypatch, "activate", 28)
