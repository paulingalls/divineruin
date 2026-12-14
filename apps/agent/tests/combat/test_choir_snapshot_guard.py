"""Pre-affinity Choir snapshots must fail before silently accepting physical damage."""

from unittest.mock import AsyncMock

import pytest
from combat.test_choir_encounter import start_choir

from combat_damage import apply_attack_result
from combat_damage_results import AutomaticDamageResult
from session_data import CombatState

# The legacy snapshot represents the named Choir encounter.
pytestmark = pytest.mark.pack_acceptance


async def test_old_choir_snapshot_requires_reset(mock_combat_agent_factory):
    ctx, _, mutations, queries = await start_choir()
    raw = ctx.userdata.combat_state.to_dict()
    for p in raw["participants"]:
        p.pop("damage_affinities", None)
    state = CombatState.from_dict(raw)
    assert state.family_records.get("choir") is not None
    state.family_records["choir"]["phase"] = "exposed"
    target = next(p for p in state.participants if p.creature_id == "hollow_choir")
    hp = target.hp_current
    with pytest.raises(ValueError, match="reset/reseed old snapshots"):
        await apply_attack_result(
            ctx.userdata,
            state.participants[0],
            {},
            target,
            AutomaticDamageResult(5, "slashing"),
            target.ac,
            combat_state=state,
            mutations=mutations,
            queries=queries,
            publish_roll=False,
            concentration_break_mod=AsyncMock(),
        )
    assert target.hp_current == hp


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["search", "exposed"])
async def test_choir_search_and_exposed_reload(phase, mock_combat_agent_factory):
    ctx, _, _, _ = await start_choir()
    state = ctx.userdata.combat_state
    state.family_records["choir"]["phase"] = phase
    assert CombatState.from_dict(state.to_dict()).to_dict() == state.to_dict()
    for defect in [
        "missing",
        "bad_phase",
        "dangling",
        "owner_removed",
        "false_destroyed",
        "bad_receipt",
        "unknown_receipt",
        "future_receipt",
    ]:
        data = state.to_dict()
        if defect == "missing":
            data["family_records"].pop("choir")
        elif defect == "bad_phase":
            data["family_records"]["choir"]["phase"] = "invalid"
        elif defect == "dangling":
            data["family_records"]["choir"]["owner_id"] = "absent"
        elif defect == "owner_removed":
            owner = data["family_records"]["choir"]["owner_id"]
            data["participants"] = [row for row in data["participants"] if row["id"] != owner]
            data["initiative_order"].remove(owner)
            data["spatial"]["positions"].pop(owner)
            data["spatial"]["speeds"].pop(owner)
            zones = data["spatial"]["zones"]
            data["spatial"]["zones"] = {key: zone for key, zone in zones.items() if zone["center_id"] != owner}
        elif defect == "false_destroyed":
            data["family_records"]["choir"]["phase"] = "destroyed"
        else:
            actor = "unknown" if defect == "unknown_receipt" else "player_1"
            turn = False if defect == "bad_receipt" else state.round_number + 1 if defect == "future_receipt" else 1
            data["family_records"]["choir"]["aura_receipts"] = {actor: turn}
        with pytest.raises(ValueError, match="Choir"):
            CombatState.from_dict(data)
