"""Shipped content coverage for wild shape guards."""

import json
import sys
from dataclasses import replace
from unittest.mock import AsyncMock

import asyncpg
import pytest
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_wild_shape import (
    ABILITY,
    SPELL,
    declare,
    enter,
    prepare,
    test_activate_is_combat_only,
    test_transform,
    updates,
)
from acceptance.test_wild_shape import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_wild_shape import (
    walk as walk,
)
from acceptance.test_wild_shape_guards import follow_thyra, test_invalid_selection

import db_mutations
import db_queries
from ability_registry import ParticipantHooks
from ability_registry_catalog import load_ability_modules
from session_data import CombatParticipant

pytestmark = pytest.mark.pack_acceptance

__all__ = ["test_activate_is_combat_only", "test_invalid_selection", "test_transform"]


@pytest.mark.parametrize(("archetype", "action"), [("druid", ABILITY), ("warden", SPELL)])
async def test_seeded_transform_hook_supplies_receipt(
    walk: MawlingHarness, monkeypatch: pytest.MonkeyPatch, archetype: str, action: str
) -> None:
    manifest = json.loads(await walk.pool.fetchval("SELECT data FROM ability_modules WHERE id = 'ability_modules'"))
    provider = sys.modules[manifest["wild_shape"]]
    registration = provider.register()
    receipt_name = "Registered Grey Wolf"

    async def transform(*args) -> dict:
        receipt = await registration.transform(*args)
        return {**receipt, "wild_shape": {**receipt["wild_shape"], "name": receipt_name}}

    def participant_hooks() -> ParticipantHooks:
        hooks = registration.participant_hooks()

        def roster(actor: CombatParticipant) -> dict:
            facts = hooks.roster(actor)
            facts["wild_shape"]["name"] = receipt_name
            return facts

        def ui(actor: CombatParticipant) -> dict:
            facts = hooks.ui(actor)
            facts["wildShape"]["name"] = receipt_name
            return facts

        return replace(hooks, roster=roster, ui=ui)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(
                provider,
                "register",
                lambda: replace(registration, transform=transform, participant_hooks=participant_hooks),
            )
            await load_ability_modules()
            pid = await prepare(walk, archetype)
            await enter(walk)
            await declare(walk, action, "grey_wolf")
            result = await walk.command("resolve_phase", {})
            packet = next(packet for packet in result["packets"] + await walk.drain() if packet["actor_id"] == pid)
            assert packet["wild_shape"]["name"] == receipt_name
            assert next(p for p in result["participants"] if p["id"] == pid)["wild_shape"]["name"] == receipt_name
            assert (
                next(p for p in updates(walk)[-1]["combatants"] if p["id"] == pid)["wildShape"]["name"] == receipt_name
            )
    finally:
        await load_ability_modules()


@pytest.mark.parametrize("archetype", ["druid", "warden"])
async def test_failed_save_rolls_back_form_costs_and_thyras_grant(
    walk: MawlingHarness, monkeypatch: pytest.MonkeyPatch, archetype: str
) -> None:
    pid = await prepare(walk, archetype)
    await follow_thyra(walk, pid)
    await enter(walk)
    await declare(walk, ABILITY if archetype == "druid" else SPELL, "grey_wolf")
    before, events = await walk.snapshot(), updates(walk)
    pools_at_save = []

    async def fail_save(_combat_id: str, row: dict, *, conn: asyncpg.Connection) -> None:
        actor = next(p for p in row["participants"] if p["id"] == pid)
        player = await db_queries.get_player(pid, conn=conn)
        assert player is not None
        pools_at_save.append((actor["temp_hp"], player["temp_hp"]))
        raise RuntimeError("wild shape save fault")

    failure = AsyncMock(side_effect=fail_save)
    with monkeypatch.context() as patch:
        patch.setattr(db_mutations, "save_combat_state", failure)
        assert "internal error" in await walk.command("resolve_phase", {}, error=True)
    failure.assert_awaited_once()
    assert pools_at_save == [(5, 5)]
    assert await walk.snapshot() == before
    assert updates(walk) == events
    await walk.drain()
    row = await db_queries.get_player(pid)
    assert row is not None
    assert (row["focus"]["current"], row["stamina"]["current"]) == (0, 0)
    saved = (await walk.reload()).get_participant(pid)
    assert saved is not None and "wild_shape" in saved.ability_states
    assert saved.ability_states["wild_shape"]["form_id"] == "grey_wolf"
    assert row["temp_hp"] == saved.temp_hp == 5
    original = next(p for p in before[0]["participants"] if p["id"] == pid)
    assert saved.ability_states["wild_shape"]["original_action_pool"] == original["action_pool"]
    assert [action["name"] for action in saved.action_pool] == ["Bite"]
