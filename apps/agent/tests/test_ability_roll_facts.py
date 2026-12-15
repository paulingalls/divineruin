"""Exercise roll fact composition through public registration and dispatch."""

import json
import sys
from types import ModuleType
from typing import cast

from asyncpg import Connection
from pack_files import pack_file

import ability_registry
import ability_roll_registry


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
