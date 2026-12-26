# proof-family: combat
"""Fight pairs and member facts read from the committed play ledger."""

from datetime import timedelta
from types import SimpleNamespace
from typing import cast

import pytest
from _kismet_fate_fixtures import attack, defend
from _kismet_unravel_fixtures import activate, favor, keep_original, patch_player
from _kismet_unravel_fixtures import fight as fight
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.gnasher_harness import GnasherHarness
from acceptance.play_event_rows import assert_death_event, ledger_rows, poll_session_closures, registered_ledger_session
from acceptance.test_still_anchors import enter as enter_still
from acceptance.test_still_anchors import still as still
from combat._round_checkpoint_helpers import Fight
from livekit import rtc
from session_lifecycle._helpers import leave

import conditions
import db_queries
from combat_down import is_terminally_down
from combat_spatial import require_spatial
from participant_lifecycle import _setup_party_join
from rules_engine import XP_FOR_LEVEL

pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
def mock_combat_agent_factory() -> None:
    return None


async def test_authored_fights_pair_by_combat_id(reset_db_pool) -> None:
    h = GnasherHarness()
    await h.prepare(companion=None)
    host = h.players[0]
    try:
        async with registered_ledger_session(h.pool, h.sd) as sid:
            starts, ends = [], []
            for outcome in ("fled", "defeat"):
                entered = await h.command("enter_mode", {"mode": "combat", "encounter_id": h.encounter_id})
                identity = {"combat_id": entered["combat_id"], "encounter_id": h.encounter_id}
                starts.append((sid, {**identity, "round": 1}))
                assert await ledger_rows(h.pool, host, "fight_start") == starts
                result = await h.command("end_combat", {"outcome": outcome})
                assert result["outcome"] == outcome
                ends.append((sid, {**identity, "rounds": 1, "outcome": outcome}))
                assert await ledger_rows(h.pool, host, "fight_end") == ends
            assert starts[0][1]["combat_id"] != starts[1][1]["combat_id"]
    finally:
        await h.close()


async def members(fight: Fight, combat_id: str) -> dict[str, tuple]:
    rows = await fight.pool.fetch(
        """
        SELECT m.player_id, m.level, m.hp_at_exit, m.times_downed, m.died
        FROM fight_members m JOIN play_events e ON m.start_event_id=e.id
        WHERE e.data->>'combat_id'=$1
        """,
        combat_id,
    )
    return {row[0]: tuple(row)[1:] for row in rows}


async def test_generated_fight_keeps_its_family_after_reload(reset_db_pool) -> None:
    h = GnasherHarness()
    await h.prepare(companion=None)
    try:
        async with registered_ledger_session(h.pool, h.sd) as sid:
            entered = await h.command(
                "enter_mode", {"mode": "combat", "encounter_id": "", "difficulty": "standard", "tier": None}
            )
            await h.reload()
            assert (await h.command("end_combat", {"outcome": "fled"}))["outcome"] == "fled"
            identity = {"combat_id": entered["combat_id"], "generated_family": "generated_standard"}
            host = h.players[0]
            assert await ledger_rows(h.pool, host, "fight_start") == [(sid, {**identity, "round": 1})]
            assert await ledger_rows(h.pool, host, "fight_end") == [(sid, {**identity, "rounds": 1, "outcome": "fled"})]
    finally:
        await h.close()


async def test_resumed_scene_counts_rounds_from_its_new_entry(still, rolls) -> None:
    host = still.players[0]
    async with registered_ledger_session(still.pool, still.sd):
        await enter_still(still)
        await still.command("declare_phase", {"declarations": [defend(host)]})
        with rolls({20: 1}):
            await still.drain()
        assert (await still.command("end_combat", {"outcome": "fled"}))["outcome"] == "fled"
        _, resumed = await enter_still(still)
        assert resumed.round_number == 2
        assert (await still.command("end_combat", {"outcome": "fled"}))["outcome"] == "fled"
        assert [data["round"] for _, data in await ledger_rows(still.pool, host, "fight_start")] == [1, 2]
        assert [data["rounds"] for _, data in await ledger_rows(still.pool, host, "fight_end")] == [2, 1]


async def test_guest_can_delete_their_facts_after_ending_fight(fight: Fight) -> None:
    host, guest = fight.ids
    async with registered_ledger_session(fight.pool, fight.session, guest):
        entered = await fight.start()
        cid = entered["combat_id"]
        state = fight.session.combat_state
        expected = {
            pid: (state.get_participant(pid).level, state.get_participant(pid).hp_current, 0, False)
            for pid in fight.ids
        }
        _, result = await fight.invoke(fight.tools, "end_combat", actor=guest, outcome="fled")
        assert result["outcome"] == "fled"
        assert await members(fight, cid) == expected
        starts = await ledger_rows(fight.pool, host, "fight_start")
        ends = await ledger_rows(fight.pool, host, "fight_end")
        await fight.pool.execute("DELETE FROM players WHERE player_id=$1", guest)
        assert await members(fight, cid) == {host: expected[host]}
        assert await ledger_rows(fight.pool, host, "fight_start") == starts
        assert await ledger_rows(fight.pool, host, "fight_end") == ends
        assert not await fight.pool.fetchval(
            "SELECT EXISTS(SELECT 1 FROM play_events WHERE player_id=$1 OR data::text LIKE '%' || $1 || '%')", guest
        )


async def test_lost_close_reads_only_survivors_in_persisted_image(fight: Fight) -> None:
    host, guest = fight.ids
    async with registered_ledger_session(fight.pool, fight.session, guest) as sid:
        await fight.start()
        _, result = await fight.call("end_combat", outcome="fled")
        assert result["outcome"] == "fled"
        entered = await fight.start()
        cid = entered["combat_id"]
        await fight.declare()
        await fight.finish_round(2)
        await fight.reload()
        standing = fight.session.combat_state.get_participant(host)
        await fight.pool.execute("DELETE FROM players WHERE player_id=$1", guest)
        await fight.pool.execute(
            "UPDATE sessions SET last_alive_at=last_alive_at-$2::interval WHERE session_id=$1",
            sid,
            timedelta(minutes=5),
        )
        await poll_session_closures()
        await poll_session_closures()
        assert await fight.pool.fetchval("SELECT end_reason FROM sessions WHERE session_id=$1", sid) == "lost"
        assert [data["outcome"] for _, data in await ledger_rows(fight.pool, host, "fight_end")] == [
            "fled",
            "unfinished",
        ]
        assert (await ledger_rows(fight.pool, host, "fight_end"))[-1] == (
            sid,
            {"combat_id": cid, "encounter_id": "ruins_gnasher_pair", "rounds": 2, "outcome": "unfinished"},
        )
        assert await members(fight, cid) == {host: (standing.level, standing.hp_current, 0, False)}
        assert not await fight.pool.fetchval("SELECT 1 FROM combat_instances WHERE combat_id=$1", cid)


async def claws(fight: Fight, guest: str, rolls, *, both: bool, face: int = 19) -> list[dict]:
    state = fight.session.combat_state
    foes = sorted((p for p in state.participants if p.type == "enemy"), key=lambda p: p.id)
    attacks = foes if both else foes[:1]
    await fight.declare(
        *(attack(p.id, guest, "Claw") for p in attacks),
        *(defend(p.id) for p in state.participants if not p.is_fallen and p not in attacks),
    )
    packets = []
    with rolls({20: face, 4: 4}):
        for _ in range(8):
            result = await fight.call("resolve_phase")
            packets.extend(result["packets"])
            while "fate_offer" in result:
                result = await keep_original(fight, result["fate_offer"])
                packets.extend(result["packets"])
            if fight.session.combat_state.beat == "declaration":
                return packets
    pytest.fail("Claw attacks did not wrap")


async def test_fall_recovery_departure_and_rewind_keep_each_members_facts(fight: Fight, rolls) -> None:
    host, guest = fight.ids
    await patch_player(fight, guest, hp={"current": 2, "max": 30}, temp_hp=0)
    async with registered_ledger_session(fight.pool, fight.session, guest):
        entered = await fight.start()
        state = fight.session.combat_state
        positions = require_spatial(state)["positions"]
        positions.update({p.id: {"x": 5, "y": 0, "z": 0} for p in state.participants})
        packets = await claws(fight, guest, rolls, both=True)
        assert sum(p.get("target_fallen") is True for p in packets) == 2
        await fight.reload()
        assert fight.session.combat_state.get_participant(guest).times_downed == 1
        with rolls({20: 20}):
            saved = await fight.call("request_death_save", player_id=guest)
        if "fate_offer" in saved:
            saved = await keep_original(fight, saved["fate_offer"])
        assert saved["revived"]
        await claws(fight, guest, rolls, both=False)
        await fight.reload()
        hp = fight.session.combat_state.get_participant(guest)
        assert hp.times_downed == 2 and hp.hp_current == 0
        level = hp.level
        assert fight.lifecycle is not None and await fight.lifecycle.authorize(guest)
        await leave(fight.session, guest)
        await fight.lifecycle.aclose()
        fight.session.room.remote_participants = {host: SimpleNamespace(identity=host)}
        fight.lifecycle = _setup_party_join(fight.session.room, fight.session)
        fight.lifecycle._on_connected(cast(rtc.RemoteParticipant, SimpleNamespace(identity=guest)))
        assert await fight.lifecycle.authorize(guest) and fight.session.party.contains(guest)
        await fight.finish_round(3)
        await activate(fight)
        await fight.reload()
        assert fight.session.combat_state.round_number == 2
        _, result = await fight.call("end_combat", outcome="fled")
        assert result["outcome"] == "fled"
        assert (await members(fight, entered["combat_id"]))[guest] == (level, 0, 2, False)


async def test_winner_facts_precede_level_reward_and_mortaen_revival(fight: Fight, rolls) -> None:
    host, guest = fight.ids
    await favor(fight, host, "thyra")
    await favor(fight, guest, "mortaen")
    await patch_player(fight, guest, hp={"current": 1, "max": 2}, temp_hp=0)
    await patch_player(fight, host, level=1, xp=XP_FOR_LEVEL[2] - 1)
    async with registered_ledger_session(fight.pool, fight.session, guest) as sid:
        entered = await fight.start()
        state = fight.session.combat_state
        state.terrain = "forest"
        positions = require_spatial(state)["positions"]
        positions.update({p.id: {"x": 5, "y": 0, "z": 0} for p in state.participants})
        guest_level = state.get_participant(guest).level
        host_hp = state.get_participant(host).hp_current
        await claws(fight, guest, rolls, both=True, face=20)
        down = fight.session.combat_state.get_participant(guest)
        assert down.is_fallen
        if not is_terminally_down(down):
            with rolls({20: 1}):
                assert (await fight.call("request_death_save", player_id=guest))["dead"]
        with rolls({8: 8}):
            _, result = await fight.call("activate", id="thyra_wildmothers_wrath")
        assert result["outcome"] == "victory"
        host_row = await db_queries.get_player(host)
        guest_row = await db_queries.get_player(guest)
        assert host_row is not None and host_row["level"] == 2
        assert guest_row is not None and guest_row["hp"]["current"] > 0
        cid = entered["combat_id"]
        assert await members(fight, cid) == {host: (1, host_hp, 0, False), guest: (guest_level, 0, 1, True)}
        await assert_death_event(
            fight.pool,
            guest,
            guest_level,
            state.location_id,
            session_id=sid,
            encounter=state.encounter_id,
            combat=cid,
            waived=True,
        )


async def test_rewind_discards_a_survivors_fall_and_hp_loss(fight: Fight, rolls) -> None:
    host, guest = fight.ids
    await patch_player(fight, guest, hp={"current": 2, "max": 30}, temp_hp=0)
    async with registered_ledger_session(fight.pool, fight.session, guest):
        entered = await fight.start()
        state = fight.session.combat_state
        before = state.get_participant(guest)
        positions = require_spatial(state)["positions"]
        positions.update({p.id: {"x": 5, "y": 0, "z": 0} for p in state.participants})
        await claws(fight, guest, rolls, both=False)
        fallen = fight.session.combat_state.get_participant(guest)
        assert fallen.is_fallen and fallen.times_downed == 1
        assert fight.session.combat_state.round_number == 2
        await activate(fight)
        await fight.reload()
        assert fight.session.combat_state.round_number == 1
        _, result = await fight.call("end_combat", outcome="fled")
        assert result["outcome"] == "fled"
        assert (await members(fight, entered["combat_id"]))[guest] == (before.level, before.hp_current, 0, False)
        assert await ledger_rows(fight.pool, host, "fight_end")


@pytest.mark.parametrize("warded", [True, False], ids=["warded", "savable"])
async def test_surviving_winner_retains_exit_hp_and_fall_count(fight: Fight, rolls, warded: bool) -> None:
    _, guest = fight.ids
    if warded:
        await favor(fight, guest, "mortaen", 40)
    await patch_player(fight, guest, hp={"current": 2, "max": 30}, temp_hp=0)
    async with registered_ledger_session(fight.pool, fight.session, guest):
        entered = await fight.start()
        state = fight.session.combat_state
        level = state.get_participant(guest).level
        positions = require_spatial(state)["positions"]
        positions.update({p.id: {"x": 5, "y": 0, "z": 0} for p in state.participants})
        packets = await claws(fight, guest, rolls, both=False)
        assert any(p.get("gift_triggered") == "Death Ward" for p in packets) is warded
        _, result = await fight.call("end_combat", outcome="victory")
        assert result["outcome"] == "victory"
        guest_row = await db_queries.get_player(guest)
        assert guest_row is not None and guest_row["hp"]["current"] == 1
        assert (await members(fight, entered["combat_id"]))[guest] == (level, int(warded), int(not warded), False)
        assert await ledger_rows(fight.pool, guest, "death") == []


@pytest.mark.parametrize("departs", [True, False], ids=["departure", "lost"])
async def test_a_risen_hollowed_player_is_recorded_dead_without_settlement(fight: Fight, rolls, departs) -> None:
    _, guest = fight.ids
    hollowed = conditions.apply_condition(conditions.apply_condition([], "hollowed"), "hollowed")
    await patch_player(fight, guest, hp={"current": 2, "max": 30}, temp_hp=0, conditions=hollowed)
    async with registered_ledger_session(fight.pool, fight.session, guest) as sid:
        entered = await fight.start()
        state = fight.session.combat_state
        level = state.get_participant(guest).level
        positions = require_spatial(state)["positions"]
        positions.update({p.id: {"x": 5, "y": 0, "z": 0} for p in state.participants})
        await claws(fight, guest, rolls, both=False)
        echo = fight.session.combat_state.get_participant(guest)
        assert echo.type == "temporary_hollowed" and echo.hp_current > 0
        if departs:
            assert fight.lifecycle is not None and await fight.lifecycle.authorize(guest)
            await leave(fight.session, guest)
        else:
            await fight.pool.execute(
                "UPDATE sessions SET last_alive_at=last_alive_at-$2::interval WHERE session_id=$1",
                sid,
                timedelta(minutes=5),
            )
            await poll_session_closures()
        assert (await members(fight, entered["combat_id"]))[guest] == (level, 0, 0, True)
