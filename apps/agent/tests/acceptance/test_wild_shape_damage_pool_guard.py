# proof-family: combat
"""Damage cannot settle against competing registered HP pools."""

import json
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import replace
from types import ModuleType

import pytest
from acceptance._wild_shape_hp_helpers import declare_hit
from acceptance._wild_shape_hp_helpers import fight as fight
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_wild_shape import mock_combat_agent_factory as mock_combat_agent_factory

import ability_registry
from ability_registry_catalog import load_ability_modules


async def test_attack_refuses_two_active_damage_pools(
    fight: GnasherHarness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    rolls: Callable[[dict[int, int]], AbstractContextManager[None]],
) -> None:
    pid = fight.players[0]
    registration = next(iter(ability_registry.installed_registrations()))
    assert registration.runtime is not None
    runtime = registration.runtime()
    second = ModuleType("second_pool_provider")
    second.__dict__["register"] = lambda: replace(
        registration,
        key="second_pool",
        ability_ids=(),
        spell_ids=(),
        dismissal_ids=(),
        runtime=lambda: replace(
            runtime,
            validate=lambda state: None,
            damage_pool=lambda actor: 5,
            land_damage=lambda actor, impact: {},
        ),
    )
    monkeypatch.setitem(sys.modules, second.__name__, second)
    manifest = json.loads(await fight.pool.fetchval("SELECT data FROM ability_modules WHERE id = 'ability_modules'"))
    ability_registry.install(ability_registry.admit_ability_modules({**manifest, "second_pool": second.__name__}))
    try:
        state = await fight.reload()
        actor = state.get_participant(pid)
        assert actor is not None
        actor.ability_states["second_pool"] = {}
        await fight.persist()
        await declare_hit(fight)

        with rolls({20: 17, 8: 4}):
            await fight.command("resolve_phase", {})
            before = await fight.snapshot()
            assert "internal error" in await fight.command("resolve_phase", {}, error=True)
        assert f"{pid}: multiple active ability damage pools" in caplog.text
        assert await fight.snapshot() == before
    finally:
        await load_ability_modules()
