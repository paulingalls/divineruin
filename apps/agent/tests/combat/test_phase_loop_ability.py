import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from _combat_end_fixtures import default_condition_persistence, default_player_row  # noqa: F401
from combat._helpers import _resolution_state, _resolve_deps, _resolve_round
from combat.test_phase_loop import _resonance_deps
from livekit.agents.llm import ToolError
from sample_fixtures import make_context

import spells
from caster_state import ConcentrationState

pytestmark = pytest.mark.shipped_pack_pending


class TestResolvePhaseAbility:
    """Mock the cast itself to isolate phase ordering; this does not certify spell internals."""

    def _ability_state(self):
        state = _resolution_state()
        state.pending_declarations["player_1"] = {"type": "ability", "action": "arcane_detect_magic"}
        return state

    def _cast_resolver(self, result):
        mod = MagicMock()
        mod._gate_spell = MagicMock(return_value=spells.get_spell("arcane_detect_magic"))
        mod._resolve_cast = AsyncMock(return_value=result)
        return mod

    @pytest.mark.asyncio
    async def test_player_ability_resolves_in_initiative_order(self):
        from spell_casting import CastResult

        ctx = make_context()
        ctx.userdata.combat_state = self._ability_state()
        result = CastResult(
            packet={"effect": "A bolt of force.", "state": "flickering", "resonance_generated": 6},
            new_resonance=6,
            concentration_update=None,
            generated=6,
            events=[],
        )
        cast_resolver = self._cast_resolver(result)
        deps = _resolve_deps()
        res = _resonance_deps()  # the ability generates resonance -> the WRAP write path is exercised

        packets = (await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res))["packets"]

        assert packets[0]["actor_id"] == "player_1"
        assert packets[0]["resolved"] is True
        assert packets[0]["declaration_type"] == "ability"
        assert packets[0]["cast"]["effect"] == "A bolt of force."
        assert packets[1]["actor_id"] == "goblin_scout_1"
        cast_resolver._resolve_cast.assert_awaited_once()


class TestResolvePhaseAbilityResonance:
    def _ability_state(self):
        state = _resolution_state()  # enemy hp 7 -> combat continues this phase
        state.pending_declarations["player_1"] = {"type": "ability", "action": "arcane_detect_magic"}
        return state

    def _cast_resolver(self, *, new_resonance, generated=5, concentration=None, events=None):
        from spell_casting import CastResult

        result = CastResult(
            packet={"effect": "A bolt of force.", "state": "flickering"},
            new_resonance=new_resonance,
            concentration_update=ConcentrationState(concentration) if concentration is not None else None,
            generated=generated,
            events=events or [],
        )
        mod = MagicMock()
        mod._gate_spell = MagicMock(return_value=spells.get_spell("arcane_detect_magic"))
        mod._resolve_cast = AsyncMock(return_value=result)
        return mod

    @pytest.mark.asyncio
    async def test_generation_then_wrap_decay_nets_correctly(self):
        ctx = make_context()
        ctx.userdata.resonance.current = 3  # standing
        ctx.userdata.combat_state = self._ability_state()
        cast_resolver = self._cast_resolver(new_resonance=8)
        deps = _resolve_deps(damage=3)
        res = _resonance_deps()

        raw = await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res)

        assert not isinstance(raw, tuple)
        assert ctx.userdata.resonance.current == 7
        write = res["resonance_mutations"].update_player_resonance.await_args
        assert write.args == ("player_1", 7)
        # ONE push per commit in which the member's Resonance actually moved. The round now has
        # two commits and the value genuinely moves in both — the ally commit banks the cast's
        # generation (3 -> 8), the wrap commit sheds the phase decay (8 -> 7) — so the client sees
        # both real transitions rather than only the net. The ability still suppresses its own
        # RESONANCE_CHANGED, so these remain the only authoritative pushes.
        assert res["resonance_events_mod"].publish_resonance_changed.await_count == 2

    @pytest.mark.asyncio
    async def test_killing_phase_ability_resonance_pushes_hud(self):
        ctx = make_context()
        ctx.userdata.resonance.current = 3
        state = _resolution_state()
        enemy = state.get_participant("goblin_scout_1")
        assert enemy is not None
        enemy.is_fallen = True
        enemy.hp_current = 0
        state.pending_declarations = {"player_1": {"type": "ability", "action": "arcane_detect_magic"}}
        ctx.userdata.combat_state = state
        cast_resolver = self._cast_resolver(new_resonance=8)
        deps = _resolve_deps(damage=3)
        res = _resonance_deps()

        raw = await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res)

        assert isinstance(raw, tuple)  # combat ended -> handoff
        assert json.loads(raw[1])["outcome"] == "victory"
        assert ctx.userdata.resonance.current == 8
        res["resonance_events_mod"].publish_resonance_changed.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_cantrip_ability_adds_nothing_but_phase_still_decays(self):
        ctx = make_context()
        ctx.userdata.resonance.current = 3
        ctx.userdata.combat_state = self._ability_state()
        cast_resolver = self._cast_resolver(new_resonance=None, generated=0)
        deps = _resolve_deps(damage=3)
        res = _resonance_deps()

        await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res)

        assert ctx.userdata.resonance.current == 2
        write = res["resonance_mutations"].update_player_resonance.await_args
        assert write.args == ("player_1", 2)

    @pytest.mark.asyncio
    async def test_concentration_change_synced_post_commit(self):
        ctx = make_context()
        ctx.userdata.concentration.spell_id = None
        ctx.userdata.combat_state = self._ability_state()
        cast_resolver = self._cast_resolver(new_resonance=4, concentration="hold_flame")
        deps = _resolve_deps(damage=3)
        res = _resonance_deps()

        await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res)

        # The cast persisted concentration via conn; the loop syncs the in-memory SSOT IN-LOOP
        # (so a same-phase, lower-initiative concentration break sees the just-cast spell).
        assert ctx.userdata.concentration.spell_id == "hold_flame"

    @pytest.mark.asyncio
    async def test_inphase_concentration_break_sees_just_cast_spell(self):
        """A lower-initiative hit must read the just-cast concentration spell or stored and session spell state diverge."""
        ctx = make_context()
        ctx.userdata.concentration.spell_id = "spell_a"  # the prior concentration the cast replaces
        ctx.userdata.combat_state = self._ability_state()
        cast_resolver = self._cast_resolver(new_resonance=4, concentration="spell_b")

        # Spy break: record what concentration spell it observes when the lower-initiative enemy hits.
        seen: list[str | None] = []

        async def _spy_break(
            session, damage, incapacitated, *, damaged_player_id, combat_state=None, conn=None, receipt=None
        ):
            seen.append(session.concentration.spell_id)
            return None

        deps = _resolve_deps(damage=3)
        deps["concentration_break_mod"].break_concentration_on_damage = AsyncMock(side_effect=_spy_break)
        res = _resonance_deps()

        await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res)

        assert seen == ["spell_b"]

    @pytest.mark.asyncio
    async def test_cast_deferred_events_flushed_post_commit(self):
        emitted: list[str] = []

        async def _echo():
            emitted.append("hollow_echo")

        ctx = make_context()
        ctx.userdata.resonance.current = 0
        ctx.userdata.combat_state = self._ability_state()
        cast_resolver = self._cast_resolver(new_resonance=4, events=[lambda: _echo()])
        deps = _resolve_deps(damage=3)
        res = _resonance_deps()

        await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res)

        assert emitted == ["hollow_echo"]


class TestResolvePhaseAbilityFocusGate:
    def _ability_state(self):
        state = _resolution_state()
        state.pending_declarations["player_1"] = {"type": "ability", "action": "arcane_detect_magic"}
        return state

    @pytest.mark.asyncio
    async def test_insufficient_focus_raises_before_any_write(self):
        ctx = make_context()
        ctx.userdata.combat_state = self._ability_state()
        deps = _resolve_deps(damage=3)
        deps["queries"].get_player = AsyncMock(return_value={"player_id": "player_1", "focus": {"current": 0}})
        res = _resonance_deps()
        cast_resolver = MagicMock()
        cast_resolver._gate_spell = MagicMock(side_effect=ToolError("Not enough Focus for Detect Magic"))
        cast_resolver._resolve_cast = AsyncMock()

        with pytest.raises(ToolError, match="Focus"):
            await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res)

        cast_resolver._resolve_cast.assert_not_called()
        deps["mutations"].update_player_hp.assert_not_called()
        deps["mutations"].save_combat_state.assert_awaited_once()
        recovered = deps["mutations"].save_combat_state.await_args.args[1]
        assert recovered["beat"] == "declaration"
        assert recovered["pending_declarations"] == {}
        res["resonance_mutations"].update_player_resonance.assert_not_called()

    @pytest.mark.asyncio
    async def test_player_row_is_passed_through_to_the_cast(self):
        from spell_casting import CastResult

        ctx = make_context()
        ctx.userdata.combat_state = self._ability_state()
        deps = _resolve_deps(damage=3)
        player_row = {"player_id": "player_1", "focus": {"current": 9}}
        deps["queries"].get_player = AsyncMock(return_value=player_row)
        res = _resonance_deps()
        cast_resolver = MagicMock()
        cast_resolver._gate_spell = MagicMock(return_value=spells.get_spell("arcane_detect_magic"))
        cast_resolver._resolve_cast = AsyncMock(
            return_value=CastResult(
                packet={"effect": "ward"}, new_resonance=None, concentration_update=None, generated=0, events=[]
            )
        )

        await _resolve_round(ctx, cast_resolver=cast_resolver, **deps, **res)

        _args, kwargs = cast_resolver._resolve_cast.call_args
        assert kwargs["player"] is player_row
