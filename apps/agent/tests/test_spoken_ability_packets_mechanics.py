from unittest.mock import AsyncMock, MagicMock

import pytest
from combat._reaction_helpers import _guarded_ally_state
from livekit.agents.llm import ToolError
from sample_fixtures import make_context
from test_spoken_ability_packets import activate
from voice_condition_fixtures import participant, spatial_record

import ability_tools
import mentor_variants
from conditions import apply_condition

pytestmark = pytest.mark.shipped_pack_pending


@pytest.mark.parametrize("ability_id", ["guardian_fortify", "bard_silver_tongue"])
@pytest.mark.asyncio
async def test_mentor_form_inherits_guard_and_existing_packet(ability_id):
    variant = mentor_variants.get_variants_for_ability(ability_id)[0]
    with pytest.raises(ToolError, match=r"silenced|speak"):
        await activate(
            ability_id,
            combat=True,
            source_silent=True,
            variant=variant.id,
            entry=ability_tools._request_ability_activation_unlocked,
        )
    result, _, _ = await activate(ability_id, variant=variant.id)
    assert result["effect"] == variant.effect
    assert result["cultural_attribution"] == variant.cultural_attribution


@pytest.mark.parametrize("entry", ["declaration", "resolution"])
@pytest.mark.parametrize("restriction", ["source_silence", "recipient_deafened", "recipient_silence"])
@pytest.mark.asyncio
async def test_spoken_combat_boundaries_refuse_before_mutations_or_delegate(entry, restriction):
    import combat_ability
    from combat_turn import _declare_phase_impl
    from declarations import resolve_declaration

    state = _guarded_ally_state()
    state.beat = "declaration"
    ctx = make_context()
    ctx.userdata.combat_state = state
    if restriction.endswith("silence"):
        actor_id = "player_1" if restriction.startswith("source") else "player_2"
        spatial_record(state)["positions"][actor_id]["x"] = 100
        spatial_record(state)["zones"]["quiet"] = {"kind": "silence", "center_id": actor_id, "radius_ft": 5}
    else:
        participant(state, "player_2").conditions = apply_condition([], "deafened", source="test")
    raw = {"type": "ability", "action": "warrior_taunt_drathian", "target_id": "player_2"}
    before = state.to_dict()
    mutations = MagicMock(save_combat_state=AsyncMock())
    caster = MagicMock(_resolve_cast=AsyncMock(side_effect=AssertionError("delegated")))
    with pytest.raises((ValueError, ToolError), match=r"speak|silenced|hear"):
        if entry == "declaration":
            await _declare_phase_impl(ctx, {"player_1": raw}, mutations=mutations)
        else:
            await combat_ability._resolve_ability_packet(
                ctx.userdata,
                participant(state, "player_1"),
                resolve_declaration(raw),
                state=state,
                cast_resolver=caster,
                conn=None,
                player={"stamina": {"current": 100}},
                cast_outcome=combat_ability.AbilityCastOutcome(),
            )
    assert state.to_dict() == before
    mutations.save_combat_state.assert_not_awaited()
    caster._resolve_cast.assert_not_awaited()
