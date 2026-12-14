"""Read encounter roles through the combat tools and persisted snapshots."""

from dataclasses import replace
from typing import Any

import pytest
from acceptance._capstone_helpers import _resolve_round
from acceptance._spatial_helpers import pos
from acceptance._spatial_helpers import spatial_entry as spatial_entry
from acceptance._structure_helpers import _save_and_reload
from acceptance.mawling_harness import MawlingHarness
from acceptance.test_combat_wall_lines import ability, enemy_across_wall
from acceptance.test_still_actions import reveal_and_wake
from acceptance.test_still_anchors import declare, strike
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.test_still_anchors import still as still

import combat_spatial
import encounter_registry
from combat_turn import declare_phase

pytestmark = pytest.mark.pack_acceptance


def replace_family(monkeypatch: pytest.MonkeyPatch, key: str, **changes: Any) -> None:
    # setitem keeps the installed lifecycle order; rebuilding from action_families() would reorder hooks.
    monkeypatch.setitem(encounter_registry._installed(), key, replace(encounter_registry._installed()[key], **changes))


async def test_registered_direct_line_roles(spatial_entry, monkeypatch, rolls) -> None:
    enemy = "choir_zone"
    ctx, player = await enemy_across_wall(spatial_entry, "hollow_choir", enemy)
    choir = next(family for family in encounter_registry.action_families() if family.key == "choir")
    replace_family(monkeypatch, "choir", actions=replace(choir.actions, direct_line_kinds=("silence",)))
    await declare_phase(ctx, [ability(enemy, "Stolen Melody", player)])
    with rolls({20: 1, 4: 3, 6: 3}):
        result = await _resolve_round(ctx)
    assert any(p.get("condition_inflicted") == "charmed" for p in result["packets"])


async def test_registered_non_executable_kind_controls_roster_and_admission(
    still: MawlingHarness, monkeypatch, rolls
) -> None:
    state = await reveal_and_wake(still, rolls=rolls)
    owner = state.family_records["still"]["owner_id"]
    illusion = "Illusory Perfection"
    player = still.players[0]
    action = strike(player, action=illusion)
    center = combat_spatial.position(state.spatial, owner)
    radius = state.get_participant(owner).hollow["corruption_aura"]
    combat_spatial.place(state, player, pos(center["x"] + radius + 1, center["y"], center["z"]))
    await still.persist()
    await declare(still, kind="defend", reshape=[])
    await still.drain()
    await still.reload()
    assert "unavailable" in await declare(still, actor_id=owner, error=True, **action)
    roster = await declare(still, kind="defend", reshape=[])
    row = next(row for row in roster["participants"] if row["id"] == owner)
    assert illusion not in {entry["id"] for entry in row["executable_actions"]}
    await still.drain()
    await still.reload()

    family = next(family for family in encounter_registry.action_families() if family.key == "still")
    replace_family(monkeypatch, "still", actions=replace(family.actions, non_executable_kinds=("attack",)))
    memory = strike(player, action="Perfect Memory")
    assert "'Perfect Memory' unavailable" in await declare(still, actor_id=owner, error=True, **memory)
    roster = await declare(still, kind="defend", reshape=[])
    row = next(row for row in roster["participants"] if row["id"] == owner)
    assert next((entry["available"] for entry in row["executable_actions"] if entry["id"] == illusion), None) is True


async def test_registered_spatial_kind_survives_snapshot_reload(spatial_entry, monkeypatch) -> None:
    ctx, _ = await spatial_entry()
    family = next(family for family in encounter_registry.action_families() if family.key == "choir")
    replace_family(monkeypatch, "choir", spatial_zone_kinds=(*family.spatial_zone_kinds, "echo"))
    spatial = ctx.userdata.combat_state.spatial
    zone = {"kind": "echo", "center_id": ctx.userdata.player_id, "radius_ft": 10}
    spatial["zones"]["echo_test"] = zone
    saved = await _save_and_reload(ctx)
    assert saved.spatial is not None
    assert saved.spatial["zones"]["echo_test"] == zone
