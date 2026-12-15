"""Exercise roll fact composition through public registration and dispatch."""

import json
import random
import sys
from types import ModuleType, SimpleNamespace
from typing import cast

from asyncpg import Connection
from pack_files import pack_file

import ability_registry
import ability_roll_registry
import check_resolution_attack


async def test_player_roll_facts_keep_each_providers_value(monkeypatch) -> None:
    expected_player = {"name": "Adventurer"}
    connection = cast(Connection, object())

    async def first(player, *, conn, skill) -> str:
        assert (player, conn, skill) == (expected_player, connection, "insight")
        return "first value"

    async def second(player, *, conn, skill) -> ability_roll_registry.JsonValue:
        assert (player, conn, skill) == (expected_player, connection, "insight")
        return [2]

    for key, load in (("first", first), ("second", second)):
        module = ModuleType(f"test_roll_facts_{key}")
        module.__dict__["register"] = lambda key=key, load=load: ability_registry.AbilityRegistration(
            key, player_roll_facts=load
        )
        monkeypatch.setitem(sys.modules, module.__name__, module)

    original = ability_registry.admit_ability_modules(json.loads(pack_file("ability_modules.json").read_text()))
    registrations = ability_registry.admit_ability_modules(
        {"first": "test_roll_facts_first", "second": "test_roll_facts_second"}
    )
    ability_registry.install(registrations)
    try:
        facts = await ability_roll_registry.player_roll_facts(expected_player, conn=connection, skill="insight")
        assert facts == {"first": "first value", "second": [2]}
    finally:
        ability_registry.install(original)


def test_registered_roll_facts_stay_apart_from_attacker_fields(monkeypatch) -> None:
    from combat_attack_roll import attack_roll_inputs
    from session_data import CombatParticipant

    def apply(player, fact, damage_type) -> int:
        return fact

    module = ModuleType("test_roll_facts_divine_favor")
    module.__dict__["register"] = lambda: ability_registry.AbilityRegistration(
        "divine_favor", damage_bonus=ability_roll_registry.DamageBonus(lambda damage_type: damage_type == "fire", apply)
    )
    monkeypatch.setitem(sys.modules, module.__name__, module)
    attacker, target = (
        CombatParticipant(
            id=pid, name=pid, type=kind, initiative=10, hp_current=40, hp_max=40, ac=10, attributes={}, level=1
        )
        for pid, kind in (("attacker", "player"), ("target", "enemy"))
    )
    favor = {"patron": "none", "level": 0, "max": 100}
    action = {"name": "Bolt", "damage": "1d6", "damage_type": "fire"}

    original = ability_registry.admit_ability_modules(json.loads(pack_file("ability_modules.json").read_text()))
    ability_registry.install(ability_registry.admit_ability_modules({"divine_favor": module.__name__}))
    try:
        damage = []
        for bonus in (0, 3):
            attacker_data, _, _ = attack_roll_inputs(
                attacker,
                target,
                0,
                None,
                action,
                weapon_attack=False,
                player={"divine_favor": favor, "flags": {}},
                roll_facts={"divine_favor": bonus},
            )
            assert attacker_data["divine_favor"] == favor
            rng = cast(random.Random, SimpleNamespace(randint=lambda low, high: high - 1))
            damage.append(check_resolution_attack.resolve_attack(attacker_data, action, 10, 40, rng=rng).damage)
        assert damage[1] - damage[0] == 3
    finally:
        ability_registry.install(original)
