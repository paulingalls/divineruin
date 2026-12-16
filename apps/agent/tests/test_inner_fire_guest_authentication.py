from unittest.mock import AsyncMock, MagicMock

import pytest
from sample_fixtures import make_context, make_db_mod

from combat_participant import CombatParticipant
from combat_state import CombatState
from draethar_inner_fire import _inner_fire_impl

pytestmark = pytest.mark.pack_acceptance


def _fire_fixture():
    ctx = make_context(party_member_ids=["player_2"])
    host, guest = ctx.userdata.party.members
    host.resonance.current = 12
    host.concentration.spell_id = "host_spell"
    guest.resonance.current = 9
    guest.concentration.spell_id = "guest_spell"
    ctx.userdata.combat_state = CombatState(
        combat_id="c1",
        participants=[
            CombatParticipant(id=pid, name=pid, type="player", initiative=10, hp_current=20, hp_max=20, ac=14)
            for pid in ("player_1", "player_2")
        ],
        initiative_order=["player_1", "player_2"],
    )
    db_mod, conn = make_db_mod()
    queries = MagicMock(
        get_players_for_update=AsyncMock(
            side_effect=lambda ids, **_: {pid: {"player_id": pid, "race": "draethar"} for pid in ids}
        )
    )
    hp = MagicMock(update_player_hp=AsyncMock(), save_combat_state=AsyncMock())
    resonance = MagicMock(update_player_resonance=AsyncMock())
    events = MagicMock(publish_resonance_changed=AsyncMock())
    dice = MagicMock(roll=MagicMock(return_value=MagicMock(total=4)))
    concentration = MagicMock(break_concentration_on_damage=AsyncMock(return_value=None))
    return ctx, db_mod, conn, queries, hp, resonance, events, dice, concentration


async def _fire(ctx, db_mod, queries, hp, resonance, events, dice, concentration):
    return await _inner_fire_impl(
        ctx,
        db_mod=db_mod,
        queries_mod=queries,
        hp_mutations_mod=hp,
        resonance_mutations_mod=resonance,
        resonance_events_mod=events,
        dice_mod=dice,
        concentration_break_mod=concentration,
    )


async def test_inner_fire_revoked_during_resonance_write_leaves_participant_intact():
    ctx, db_mod, _conn, queries, hp, resonance, events, dice, concentration = _fire_fixture()
    live = True

    def validate(*_):
        if not live:
            raise RuntimeError("stale authenticated actor")

    async def revoke(*_args, **_kwargs):
        nonlocal live
        live = False

    resonance.update_player_resonance.side_effect = revoke
    with ctx.userdata._bind_authenticated_actor("player_2", 4, validate):
        with pytest.raises(RuntimeError, match="stale"):
            await _fire(ctx, db_mod, queries, hp, resonance, events, dice, concentration)
    assert ctx.userdata.combat_state.get_participant("player_2").hp_current == 20
    assert ctx.userdata.party.members[1].resonance.current == 9
    assert "draethar_inner_fire" not in ctx.userdata.combat_state.ability_records
    hp.update_player_hp.assert_not_awaited()


async def test_inner_fire_revoked_after_player_lock_refuses_before_mutation():
    ctx, db_mod, _conn, queries, hp, resonance, events, dice, concentration = _fire_fixture()
    live = True

    def validate(*_):
        if not live:
            raise RuntimeError("stale authenticated actor")

    read_rows = queries.get_players_for_update.side_effect

    async def lock(ids, **kwargs):
        nonlocal live
        live = False
        return read_rows(ids, **kwargs)

    queries.get_players_for_update.side_effect = lock
    with ctx.userdata._bind_authenticated_actor("player_2", 4, validate):
        with pytest.raises(RuntimeError, match="stale"):
            await _fire(ctx, db_mod, queries, hp, resonance, events, dice, concentration)
    resonance.update_player_resonance.assert_not_awaited()
    hp.update_player_hp.assert_not_awaited()
    assert ctx.userdata.combat_state.get_participant("player_2").hp_current == 20
    assert "draethar_inner_fire" not in ctx.userdata.combat_state.ability_records
