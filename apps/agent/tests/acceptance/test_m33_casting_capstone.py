"""Resonance state derives from stored current; casts in this lane gate Focus rather than archetype or level."""

from __future__ import annotations

from dataclasses import asdict
from types import SimpleNamespace
from typing import NoReturn

import pytest
from _zhael_fate_fixtures import game_tools
from acceptance.seeds import seed_player_with_pools
from livekit.agents.llm import ToolError
from sample_fixtures import make_context, make_mock_room, published_payloads

import character_spells
import db
import db_mutations_concentration
import db_mutations_resonance
import db_queries
import resonance
import spell_casting
import spells
from activate_tools import activate
from caster_state import ConcentrationState
from participant_lifecycle import PartyLifecycle
from session_hydration import hydrate_session_state
from spell_casting import _cast_spell_impl

_M33_FIELDS = ("resonance_by_source", "audio_cue", "concentration")

_SPELL_ID = "arcane_fireball"


async def _focus_current(player_id: str) -> int:
    """Read the Focus pool back from players.data JSONB on real PG."""
    player = await db_queries.get_player(player_id, conn=await db.get_pool())
    assert player is not None
    return player["focus"]["current"]


async def test_catalog_loads_with_reconciled_m33_schema(reset_db_pool: str) -> None:
    await spells.load_spells()
    loaded = (
        spells.get_spells_by_source("arcane")
        + spells.get_spells_by_source("divine")
        + spells.get_spells_by_source("primal")
    )
    assert len(loaded) == 87

    row = asdict(spells.get_spell(_SPELL_ID))
    for field in _M33_FIELDS:
        assert field in row
    # story-008: the orphaned per-row level column is gone everywhere (4-field contract).
    assert "level_requirement" not in row


@pytest.mark.parametrize("role, rollback", [("host", False), ("guest", False), ("guest", True)])
async def test_cast_deducts_focus_and_persists_resonance(
    reset_db_pool: str, monkeypatch: pytest.MonkeyPatch, role: str, rollback: bool
) -> None:
    pool = await db.get_pool()
    spell_id = "arcane_invisibility"
    ids = {"host": "cap_cast_host", "guest": "cap_cast_guest"}
    actor = ids[role]
    bystander = ids["guest" if role == "host" else "host"]
    pools = {ids["host"]: (8, 2), ids["guest"]: (10, 4)}
    for pid, (focus, standing) in pools.items():
        await seed_player_with_pools(pool, player_id=pid, focus_current=focus, known_spells=(spell_id,))
        await db_mutations_resonance.update_player_resonance(pid, standing, conn=pool)
    await spells.load_spells()

    room = make_mock_room()
    room.remote_participants = {pid: SimpleNamespace(identity=pid) for pid in ids.values()}
    session = make_context(ids["host"], room=room).userdata
    host = await db_queries.get_player(ids["host"], conn=pool)
    assert host is not None
    await hydrate_session_state(session, host)
    lifecycle = PartyLifecycle(
        room,
        session,
        queries=db_queries,
        resonance_mod=db_mutations_resonance,
        concentration_mod=db_mutations_concentration,
    )
    try:
        generations = {pid: await lifecycle.authorize(pid) for pid in ids.values()}
        generation = generations[actor]
        assert all(g is not None for g in generations.values()) and generation is not None
        assert (actor == session.primary_player_id) == (role == "host")
        room.local_participant.publish_data.reset_mock()
        baseline = {pid: await db_queries.get_player(pid, conn=pool) for pid in ids.values()}
        focus, standing = pools[actor]
        spell = spells.get_spell(spell_id)
        generated = spell.resonance_by_source[spell.source]
        total = standing - 1 + generated
        band = {"host": "stable", "guest": "flickering"}[role]
        concentration = ConcentrationState(spell_id)
        resolve = spell_casting._resolve_cast

        async def fail_after_writes(*args, **kwargs) -> NoReturn:
            await resolve(*args, **kwargs)
            staged = await db_queries.get_player(actor, conn=kwargs["conn"])
            assert staged is not None and staged["focus"]["current"] == focus - spell.focus_cost
            assert staged["resonance"]["current"] == total
            assert staged.get("concentration") == asdict(concentration)
            raise RuntimeError("cast failure after writes")

        cast = game_tools(session, activate)
        with session._bind_authenticated_actor(actor, generation, lifecycle.require_authorized):
            if rollback:
                monkeypatch.setattr(spell_casting, "_resolve_cast", fail_after_writes)
                with pytest.raises(RuntimeError, match="cast failure after writes"):
                    await cast("activate", id=spell_id)
            else:
                receipt = await cast("activate", id=spell_id)
                assert "target_id" not in receipt
                assert (receipt["resonance_generated"], receipt["state"]) == (generated, band)
                assert await _focus_current(actor) == focus - spell.focus_cost
                assert await db_mutations_resonance.read_player_resonance(actor, conn=pool) == {
                    "current": total,
                    "flickering_bonus": 0,
                    "state": band,
                }
                assert await db_mutations_concentration.read_player_concentration(actor, conn=pool) == asdict(
                    concentration
                )

        member = session.member_state(actor)
        if rollback:
            assert await db_queries.get_player(actor, conn=pool) == baseline[actor]
            assert not published_payloads(room)
            assert (member.resonance.current, member.concentration) == (standing, ConcentrationState())
        else:
            assert (member.resonance.current, member.concentration) == (total, concentration)
            assert [p for p in published_payloads(room) if p["type"] == "resonance_changed"] == [
                {"type": "resonance_changed", "caster_id": actor, "state": band},
            ]

        other = session.member_state(bystander)
        assert await db_queries.get_player(bystander, conn=pool) == baseline[bystander]
        assert (other.resonance.current, other.concentration) == (pools[bystander][1], ConcentrationState())
    finally:
        await lifecycle.aclose()


async def test_repeated_casts_cross_resonance_bands(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    player_id = "cap_cast_bands"
    # 20 Focus funds 4 casts at focus 5: under per-round (cast-paced) decay (story-010) each
    # post-first cast nets +2, so reaching Overreach takes 4 casts, not 3.
    await seed_player_with_pools(pool, player_id=player_id, focus_current=20, known_spells=(_SPELL_ID,))
    await spells.load_spells()

    spell = spells.get_spell(_SPELL_ID)
    # Cast reads the catalog's designed resonance (decision resonance-by-source-ssot). The
    # band-walk below assumes a 3-Resonance accrual; under per-round decay it walks
    # 0 -> 3 -> 5 -> 7 -> 9. Guard gen so a catalog re-tune fails here with a clear cause.
    gen = spell.resonance_by_source[spell.source]
    assert gen == 3

    ctx = make_context(player_id)  # one session -> resonance accumulates in-memory + persists
    focus_left = 20
    total = 0
    observed_states = []
    for _ in range(4):
        await _cast_spell_impl(ctx, _SPELL_ID)
        focus_left -= spell.focus_cost
        # Cast-paced decay sheds one round (base 1, race-less player) before this cast generates.
        total = resonance.apply_resonance_decay(total, 0) + gen
        # Focus deducted on real PG.
        assert await _focus_current(player_id) == focus_left
        # Resonance value persisted + round-trips, state derived from the persisted value.
        got = await db_mutations_resonance.read_player_resonance(player_id, conn=pool)
        assert got["current"] == total
        assert got["state"] == resonance.get_resonance_state(total)
        observed_states.append(got["state"])

    # Walked the full spec band ladder end-to-end (two flickering steps under per-round decay).
    assert observed_states == ["stable", "flickering", "flickering", "overreach"]


@pytest.mark.parametrize(
    "focus, known, targets, reason",
    [
        (10, False, {}, "arcane_fireball isn't a spell you know"),
        (4, True, {}, "Not enough Focus for Fireball: costs 5, you have 4."),
        (10, True, {"target_id": "bad id!"}, "Invalid target_id: 'bad id!'"),
    ],
    ids=["not-known", "unaffordable", "invalid-target"],
)
async def test_registered_cast_refusal_leaves_state_unchanged(
    reset_db_pool: str, focus: int, known: bool, targets: dict, reason: str
) -> None:
    pool = await db.get_pool()
    actor = await seed_player_with_pools(pool, focus_current=focus, known_spells=(_SPELL_ID,) if known else ())
    await spells.load_spells()
    await db_mutations_resonance.update_player_resonance(actor, 2, conn=pool)
    concentration = ConcentrationState("arcane_invisibility")
    await db_mutations_concentration.update_player_concentration(actor, concentration, conn=pool)

    room = make_mock_room()
    session = make_context(actor, room=room).userdata
    player = await db_queries.get_player(actor, conn=pool)
    assert player is not None
    await hydrate_session_state(session, player)
    member = session.member_state(actor)
    assert member.concentration == concentration
    baseline = await pool.fetchrow("SELECT * FROM players WHERE player_id = $1", actor)
    library = await character_spells.get_known(actor, conn=pool)
    standing = asdict(member.resonance)
    room.local_participant.publish_data.reset_mock()
    cast = game_tools(session, activate)

    try:
        receipt = await cast("activate", id=_SPELL_ID, **targets)
    except ToolError as error:
        assert str(error) == reason
    else:
        pytest.fail(f"Refused cast returned a receipt: {receipt}")
    assert await pool.fetchrow("SELECT * FROM players WHERE player_id = $1", actor) == baseline
    assert await character_spells.get_known(actor, conn=pool) == library
    assert asdict(member.resonance) == standing
    assert member.concentration == concentration
    assert not published_payloads(room)
