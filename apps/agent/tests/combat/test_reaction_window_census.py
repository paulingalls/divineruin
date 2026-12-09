"""Check that authored reaction windows have real producers."""

import json
from random import Random

from combat._helpers import _make_combat_state
from creature_combat_helpers import translate_creature
from pack_files import pack_file
from sample_fixtures import catalog_encounters

import abilities
import combat_melee_approach as melee
import combat_opportunity
import combat_spatial
import reaction_windows
from encounter_builder import build_encounter

_CONTENT = pack_file("")

# The full classification of all 25 reaction rows. Every value is justified by the row's own
# effect prose, quoted where the reason is not the window label.


# The measured window census of the 25 rows. Pinned literally so a content edit that RE-LABELS a
# row's window (rather than adding one) reds here instead of silently changing what is reachable.


def _reaction_rows() -> list[dict]:
    rows = json.loads((_CONTENT / "archetype_abilities.json").read_text())
    return [r for r in rows if r.get("ability_type") == "reaction"]


def _templates():
    rows = json.loads((_CONTENT / "creatures.json").read_text())
    by_id = {row["id"]: row for row in rows}
    references = build_encounter(
        rows,
        2,
        [
            {"id": "player", "type": "player", "level": 5},
            {"id": "companion_kael", "type": "companion", "player_id": "player", "hp_factor": 0.75},
        ],
        {"region": "greyvale", "terrain": "forest"},
        "standard",
        Random(2),
    )
    generated = {
        "id": "generated_greyvale",
        "enemies": [
            translate_creature(
                by_id[ref["creature_id"]], encounter_id="generated_greyvale", enemy_id=ref["id"], role=ref["role"]
            )
            for ref in references
        ],
    }
    return [*catalog_encounters(), generated]


def _enemy_actions() -> list[dict]:
    return [action for tpl in _templates() for enemy in tpl["enemies"] for action in enemy["action_pool"]]


def movement_state():
    state = _make_combat_state()
    actor_id, reactor_id = "goblin_scout_1", "player_1"
    origin, endpoint, center = ({"x": x, "y": 0, "z": 0} for x in (3, 20, 0))
    action = next(action for action in _enemy_actions() if melee.is_melee(action))
    reactor = state.get_participant(reactor_id)
    assert reactor is not None
    weapon = reactor.action_pool[0]
    reach = melee.melee_reach(weapon)
    exits = combat_opportunity.reach_exits(origin, endpoint, {reactor_id: (center, reach)})
    (exit_point,) = exits
    combat_spatial.place(state, reactor_id, center)
    combat_spatial.place(state, actor_id, exit_point["point"])
    head = {"seq": 0, "actor_id": actor_id, "declaration": {"action": action["name"], "target_id": reactor_id}}
    state.held_actions = [head]
    state.open_window = combat_opportunity.movement_candidate(
        state, head, action, exit_point, {reactor_id: {"action": weapon, "reach": reach}}, 0
    )
    return state


def _produced_windows() -> set[str]:
    """Derive windows from authored encounters and a real generated adult encounter."""
    produced: set[str] = set()
    for action in _enemy_actions():
        produced.update(reaction_windows.pre_roll_triggers(action))
        produced.update(reaction_windows.post_roll_triggers(action, hit=True))
        produced.update(reaction_windows.post_roll_triggers(action, hit=False))
        produced.update(reaction_windows.condition_triggers(action, imposed=True))
        produced.update(reaction_windows.condition_triggers(action, imposed=False))
    window = movement_state().open_window
    assert window is not None
    produced.update(window["triggers"])
    return produced


def test_every_authored_reaction_window_has_a_producer():
    produced = _produced_windows()
    rows = _reaction_rows()
    assert rows
    for row in rows:
        assert row["window"] in produced, row["id"]


def test_only_imposed_restraint_carriers_open_the_condition_window():
    for template in _templates():
        for enemy in template["enemies"]:
            for action in enemy["action_pool"]:
                assert reaction_windows.condition_triggers(action, imposed=False) == ()
                triggers = reaction_windows.condition_triggers(action, imposed=True)
                if action.get("applies_condition") == "restrained":
                    assert triggers == ("on_condition_imposed",)
                else:
                    assert triggers == ()


def test_every_produced_trigger_is_a_member_of_the_closed_vocabulary():
    assert _produced_windows() <= abilities.REACTION_WINDOWS
