import json
from copy import deepcopy

import pytest
from _kismet_fate_fixtures import attack, defend
from combat._round_checkpoint_helpers import ORDINARY, Fight, checkpoint_fight, mock_combat_agent_factory  # noqa: F401

import db_mutations
import lost_scout_scene
from encounter_registry import installed_families


async def assert_registered_entry_captures_committed_party(fight: Fight, encounter, location) -> None:
    is_still = any(family.key == "still" and encounter in family.template_ids for family in installed_families())
    await fight.prepare(location)
    if encounter == "hollowed_scout":
        await db_mutations.set_player_flag(fight.ids[0], f"{lost_scout_scene.TOKEN}.discovered", True)
    if is_still:
        await db_mutations.set_player_flag(
            fight.ids[1],
            f"still_charm:{location}",
            json.dumps(dict(location_id=location, kind="paradise_trap", remaining_zone_hours=None)),
        )
    await fight.start(encounter)
    row = await fight.reload()
    assert [snapshot["round_number"] for snapshot in row["round_checkpoints"]] == [1]
    await fight.assert_snapshot(row)
    if is_still:
        assert any(c["type"] == "charmed" for c in fight.session.combat_state.get_participant(fight.ids[1]).conditions)


async def test_registered_wrap_keeps_the_last_two_starts(fight: Fight) -> None:
    await fight.prepare("fixture_cave", mage=True)
    await fight.start()
    first = (await fight.row())["round_checkpoints"][0]
    host, guest = fight.ids
    state = fight.session.combat_state
    foe = state.get_participant("gnasher_1")
    state.spatial["positions"][host] = state.spatial["positions"][foe.id].copy()
    await fight.declare(
        attack(host, foe.id, state.get_participant(host).action_pool[0]["name"]),
        {**defend(guest), "kind": "ability", "action": "arcane_haste", "targets": [guest]},
        *[defend(p.id) for p in state.participants if p.type == "enemy"],
    )
    await fight.call("resolve_phase")
    partial = await fight.reload()
    assert partial["round_checkpoints"] == [first]
    assert partial["beat"] != "declaration"
    joiner = await fight.join()
    assert fight.session.combat_state.get_participant(joiner) is None
    await fight.finish_round(2)
    second = await fight.row()
    assert second["round_checkpoints"][0] == first
    await fight.assert_snapshot(second)
    flags = second["round_checkpoints"][-1]["players"]
    assert flags[host]["session_flags"]["weapon_used"]
    assert not flags[host]["session_flags"]["unbound_veil_mastery_used"]
    assert flags[guest]["session_flags"]["unbound_veil_mastery_used"]
    assert flags[guest]["data"]["focus"]["current"] < first["players"][guest]["data"]["focus"]["current"]
    assert flags[guest]["data"]["concentration"]
    assert flags[host]["data"]["resonance"]["current"] == first["players"][host]["data"]["resonance"]["current"] - 1
    assert joiner not in first["players"]
    assert joiner in flags
    await fight.declare(
        {"kind": "consume", "actor_id": guest, "item_id": "healing_potion_minor", "target_id": host},
        defend(host),
        *[defend(p.id) for p in fight.session.combat_state.participants if p.type == "enemy"],
    )
    await fight.finish_round(3)
    third = await fight.row()
    assert [snapshot["round_number"] for snapshot in third["round_checkpoints"]] == [2, 3]
    assert third["round_checkpoints"][0] == second["round_checkpoints"][-1]
    assert all("round_checkpoints" not in snapshot["combat"] for snapshot in third["round_checkpoints"])
    await fight.assert_snapshot(third)

    assert (
        next(
            slot["data"]["quantity"]
            for slot in third["round_checkpoints"][1]["players"][guest]["inventory"]
            if slot["item_id"] == "healing_potion_minor"
        )
        == 1
    )
    await fight.call("end_combat", outcome="fled")
    assert await db_mutations.load_combat_state(fight.combats[-1], conn=fight.pool) is None


async def test_legacy_gets_its_first_checkpoint_at_next_wrap(fight: Fight) -> None:
    await fight.prepare("fixture_cave")
    await fight.start()
    row = await fight.row()
    del row["round_checkpoints"]
    await fight.write_row(row)
    await fight.reload()
    assert fight.session.combat_state.round_checkpoints == []
    await fight.declare()
    await fight.call("resolve_phase")
    await fight.reload()
    assert fight.session.combat_state.round_checkpoints == []
    await fight.finish_round(2)
    row = await fight.row()
    assert [snapshot["round_number"] for snapshot in row["round_checkpoints"]] == [2]
    await fight.assert_snapshot(row)


def _put(row: dict, path: tuple, value) -> None:
    for key in path[:-1]:
        row = row[key]
    row[path[-1]] = value


@pytest.mark.parametrize(
    ("path", "value"),
    (
        ((), None),
        ((), {}),
        ((0,), None),
        ((0, "combat_id"), "another_combat"),
        ((0, "round_number"), True),
        ((0, "round_number"), 0),
        ((0, "combat"), []),
        ((0, "combat", "round_checkpoints"), []),
        ((0, "combat", "combat_id"), "another_combat"),
        ((0, "combat", "round_number"), True),
        ((0, "combat", "round_number"), 2),
        ((0, "combat", "participants", 0), {}),
        ((0, "combat", "beat"), "narration"),
        ((0, "combat", "wrap_continuation"), {}),
        ((0, "players"), []),
        ((0, "players", "actor"), []),
        ((0, "players", "actor", "data"), []),
        ((0, "players", "actor", "data", "conditions"), []),
        ((0, "players", "actor", "data", "flags"), {"story": True}),
        ((0, "players", "actor", "data", "flags"), {"shadow_veil": True}),
        ((0, "players", "actor", "data", "flags"), {"encounter_concealment": True}),
        ((0, "players", "actor", "data", "flags"), {"concealed": True, "encounter_concealment": 1}),
        ((0, "players", "actor", "data", "flags"), []),
        ((0, "players", "actor", "session_flags"), []),
        ((0, "players", "actor", "session_flags"), {}),
        ((0, "players", "actor", "session_flags", "weapon_used"), 0),
        ((0, "players", "actor", "inventory"), {}),
        ((0, "players", "actor", "inventory", 0), []),
        ((0, "players", "actor", "inventory", 0), {"item_id": "longsword_guild"}),
        ((0, "players", "actor", "inventory", 0, "item_id"), ""),
        ((0, "players", "actor", "inventory", 0, "tainted"), 0),
        ((0, "players", "actor", "inventory", 0, "data"), []),
    ),
)
async def test_loader_refuses_a_corrupt_checkpoint(fight: Fight, path, value) -> None:
    await fight.prepare("fixture_cave")
    await fight.start()
    row = await fight.row()
    path = tuple(fight.ids[0] if key == "actor" else key for key in path)
    _put(row, ("round_checkpoints", *path), value)
    await fight.write_row(row)
    with pytest.raises(ValueError, match="Malformed round checkpoint"):
        await fight.reload()


@pytest.mark.parametrize(
    "damage", ("too_many", "missing", "bad_id", "blank_combat_id", "future", "duplicate", "reversed", "gap")
)
async def test_loader_refuses_invalid_checkpoint_history(fight: Fight, damage) -> None:
    await fight.prepare("fixture_cave")
    await fight.start()
    row = await fight.row()
    first = row["round_checkpoints"][0]
    second = deepcopy(first)
    second["round_number"] = second["combat"]["round_number"] = row["round_number"] = 3
    row["round_checkpoints"] = [second]
    match damage:
        case "too_many":
            row["round_checkpoints"] = [second, second, second]
        case "missing":
            del second["players"]
        case "bad_id":
            second["players"][""] = second["players"].pop(fight.ids[0])
        case "blank_combat_id":
            row["combat_id"] = second["combat_id"] = second["combat"]["combat_id"] = ""
        case "future":
            row["round_number"] = 2
        case "duplicate":
            row["round_checkpoints"] = [second, second]
        case "reversed":
            first["round_number"] = first["combat"]["round_number"] = 2
            row["round_checkpoints"] = [second, first]
        case "gap":
            row["round_checkpoints"] = [first, second]
    await fight.write_row(row)
    with pytest.raises(ValueError, match="Malformed round checkpoint"):
        await fight.reload()


async def test_registered_entry_captures_committed_party(fight: Fight) -> None:
    await assert_registered_entry_captures_committed_party(fight, ORDINARY, "fixture_cave")
