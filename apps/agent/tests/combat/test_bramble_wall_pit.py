import pytest
from creature_combat_helpers import family_row

import architect_encounter
import combat_melee_approach
from combat_participant import CombatParticipant
from combat_spatial import require_spatial
from combat_state import CombatState
from thyra_bramble_wall import bramble_wall

pytestmark = pytest.mark.pack_acceptance

CLAW = {"name": "Claw", "type": "melee", "damage": "1d6", "kind": "attack"}


def field(enemy_x: float, player_x: float, speed: int):
    enemy = CombatParticipant("brute", "Brute", "enemy", 10, 30, 30, 12)
    player = CombatParticipant("rook", "Rook", "player", 10, 30, 30, 12)
    state = CombatState("c", [enemy, player], ["brute", "rook"])
    state.spatial = {
        "positions": {"brute": {"x": enemy_x, "y": 0.0, "z": 0.0}, "rook": {"x": player_x, "y": 0.0, "z": 0.0}},
        "locations": {},
        "zones": {},
        "speeds": {"brute": speed, "rook": 30},
        "structures": {},
    }
    return state, enemy, player


async def test_enemy_short_of_bramble_wall_cannot_strike_across_it():
    state, enemy, player = field(14.0, 8.0, 3)
    state, gift = bramble_wall(
        state, player.id, destination={"start": {"x": 10, "y": -10, "z": 0}, "end": {"x": 10, "y": 10, "z": 0}}
    )
    actors = state.get_participant
    enemy, player = actors(enemy.id), actors(player.id)
    assert enemy is not None and player is not None

    facts = await combat_melee_approach.prepare(None, state, enemy, player, CLAW, {})
    assert facts is not None

    assert require_spatial(state)["positions"]["brute"]["x"] == 11.0
    assert (
        facts["attack_resolved"] is False and facts["reason"] == f"Line blocked by Bramble Wall ({gift['wall']['id']})"
    )
    assert "structure_contact_id" not in facts


async def test_pitted_enemy_climbs_out_instead_of_reaching_bramble_wall():
    state, enemy, player = field(25.0, 0.0, 30)
    owner = CombatParticipant("architect", "Architect", "enemy", 10, 30, 30, 12)
    owner.creature_id = family_row("architect")["id"]
    owner.hollow = {"corruption_aura": 60}
    state.participants.append(owner)
    assert state.spatial is not None
    state.spatial["positions"][owner.id] = {"x": 50, "y": 0, "z": 0}
    state.spatial["speeds"][owner.id] = 30
    architect_encounter.initialize(state)
    record = state.family_records["architect"]
    record["floors"]["f"] = {"min": {"x": 15, "y": -10, "z": 0}, "max": {"x": 30, "y": 10, "z": 0}}
    record["pits"]["brute"] = "f"
    state, _ = bramble_wall(
        state, player.id, destination={"start": {"x": 10, "y": -10, "z": 0}, "end": {"x": 10, "y": 10, "z": 0}}
    )
    actors = state.get_participant
    enemy, player = actors(enemy.id), actors(player.id)
    assert enemy is not None and player is not None

    facts = await combat_melee_approach.prepare(None, state, enemy, player, CLAW, {})
    assert facts is not None

    assert facts["left_pit"] is True
    assert "structure_contact_id" not in facts
    assert require_spatial(state)["positions"]["brute"]["x"] == 25.0
    assert "brute" not in state.family_records["architect"]["pits"]
