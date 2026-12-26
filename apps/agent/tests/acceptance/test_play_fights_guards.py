# proof-family: combat
"""Failure and retry through registered fight and session exits."""

import asyncio
import json
from datetime import timedelta

import pytest
from _kismet_fate_fixtures import attack, defend, game_tools
from _kismet_fate_skills_fixtures import argument
from _kismet_unravel_fixtures import favor, keep_original, patch_player
from _kismet_unravel_fixtures import fight as fight
from acceptance._spell_hostile_condition_helpers import dev_db_pool as dev_db_pool
from acceptance.gnasher_harness import GnasherHarness
from acceptance.play_event_rows import (
    ledger_rows,
    poll_session_closures,
    refuse_ledger_insert,
    registered_ledger_session,
)
from asyncpg import CheckViolationError
from combat._round_checkpoint_helpers import Fight
from session_lifecycle._helpers import leave

import db_mutations
import db_mutations_inventory
import play_events
import play_fights
import session_ledger
from combat_spatial import require_spatial
from mode_tools import enter_mode

pytestmark = pytest.mark.pack_acceptance


async def profile(fight: Fight) -> list[dict]:
    rows = await fight.pool.fetch("SELECT data FROM players WHERE player_id=ANY($1) ORDER BY player_id", fight.ids)
    return [json.loads(row["data"]) for row in rows]


async def critical_exit(fight: Fight, route: str, rolls):
    host, guest = fight.ids
    state = fight.session.combat_state
    foes = [p for p in state.participants if p.type == "enemy"]
    if route == "direct":

        async def finish():
            return await fight.call("end_combat", outcome="defeat")

        return finish
    if route == "patron":
        state.terrain = "forest"
        for foe in foes:
            foe.hp_current = 2

        async def finish():
            with rolls({8: 8}):
                return await fight.invoke(fight.tools, "activate", actor=guest, id="thyra_wildmothers_wrath")

        return finish

    if route == "held":
        positions = require_spatial(state)["positions"]
        positions.update({p.id: {"x": 5, "y": 0, "z": 0} for p in state.participants})

        async def offer():
            await fight.declare(argument(host, "evidence"), defend(guest), *(defend(p.id) for p in foes))
            with rolls({20: 20}):
                return (await fight.call("resolve_phase"))["fate_offer"]

        await keep_original(fight, await offer())
        await fight.finish_round(2)
        held = await offer()
        assert not await ledger_rows(fight.pool, host, "fight_end")

        async def finish():
            return await fight.call("activate", id="kismet_fates_thread", offer_id=held["offer_id"], keep="original")

        return finish

    for foe in foes:
        foe.hp_current = 1
    positions = require_spatial(state)["positions"]
    positions.update({p.id: {"x": 5, "y": 0, "z": 0} for p in foes})
    await fight.declare(
        attack(host, foes[0].id, "Longsword"),
        attack(guest, foes[1].id, "Longsword"),
        *(defend(p.id) for p in foes),
    )

    with rolls({20: 19, 8: 8}):
        opening = await fight.call("resolve_phase")
    assert fight.session.combat_state.beat == "narration", opening.get("fate_offer")
    assert all(p.is_fallen for p in fight.session.combat_state.participants if p.type == "enemy"), [
        (p.get("action"), p.get("damage"), p.get("reason")) for p in opening["packets"]
    ]

    async def finish():
        with rolls({20: 19, 8: 8}):
            return await fight.call("resolve_phase")

    return finish


@pytest.mark.parametrize(
    "route,outcome", [("direct", "defeat"), ("phase", "victory"), ("held", "deescalated"), ("patron", "victory")]
)
async def test_each_settlement_rolls_back_after_ledger_insert(fight: Fight, route, outcome, rolls, monkeypatch) -> None:
    host, guest = fight.ids
    if route == "held":
        await patch_player(
            fight, host, **{"class": "diplomat"}, focus={"current": 12, "max": 12}, attributes={"charisma": 28}
        )
    if route == "phase":
        from weapon_fixtures import LONGSWORD

        await patch_player(fight, guest, equipment={"main_hand": LONGSWORD})
        await favor(fight, host, "veythar", 0)
    if route == "patron":
        await favor(fight, guest, "thyra")
    async with registered_ledger_session(fight.pool, fight.session, guest) as sid:
        entered = await fight.start()
        assert entered["combat_id"] == fight.combats[-1]
        starts = await ledger_rows(fight.pool, host, "fight_start")
        assert len(starts) == 1
        final_command = await critical_exit(fight, route, rolls)
        image, players = await fight.row(), await profile(fight)
        write = play_fights.end

        async def fail_after_end(*args, **kwargs):
            await write(*args, **kwargs)
            raise RuntimeError("post-fight write failure")

        with monkeypatch.context() as fault:
            fault.setattr(play_fights, "end", fail_after_end)
            with pytest.raises(RuntimeError, match="post-fight write failure"):
                await final_command()
        assert await fight.row() == image
        assert await profile(fight) == players
        assert await ledger_rows(fight.pool, host, "fight_start") == starts
        assert await ledger_rows(fight.pool, host, "fight_end") == []
        assert not await fight.pool.fetchval(
            "SELECT 1 FROM play_events WHERE session_id=$1 AND kind IN ('death', 'xp', 'gold')", sid
        )
        assert await fight.pool.fetchval("SELECT count(*) FROM fight_members WHERE player_id=ANY($1)", fight.ids) == 0

        _, result = await final_command()
        assert result["outcome"] == outcome
        if route == "direct":
            [(_, death)] = await ledger_rows(fight.pool, host, "death")
            assert death["combat_id"] == entered["combat_id"] and death["cost_waived"] is False
        assert await ledger_rows(fight.pool, host, "fight_end") == [
            (
                sid,
                {
                    "combat_id": entered["combat_id"],
                    "encounter_id": "ruins_gnasher_pair",
                    "outcome": outcome,
                    "rounds": 2 if route == "held" else 1,
                },
            )
        ]
        assert await fight.pool.fetchval("SELECT count(*) FROM fight_members WHERE player_id=ANY($1)", fight.ids) == 2


async def test_refused_start_leaves_no_combat_image(fight: Fight) -> None:
    host, guest = fight.ids
    async with registered_ledger_session(fight.pool, fight.session, guest):
        call = game_tools(fight.session, enter_mode)
        before = await fight.pool.fetchval("SELECT count(*) FROM combat_instances")
        async with refuse_ledger_insert(fight.pool, host, "fight_start") as constraint:
            with pytest.raises(CheckViolationError, match=constraint):
                await fight.invoke(call, "enter_mode", mode="combat", encounter_id="ruins_gnasher_pair")
        assert fight.session.combat_state is None
        assert await fight.pool.fetchval("SELECT count(*) FROM combat_instances") == before
        await fight.start()
        assert len(await ledger_rows(fight.pool, host, "fight_start")) == 1


@pytest.mark.parametrize("close_first", [True, False], ids=["close-first", "end-first"])
async def test_session_close_serializes_against_combat_end(fight: Fight, close_first, monkeypatch, caplog) -> None:
    host, guest = fight.ids
    await favor(fight, guest, "thyra")
    async with registered_ledger_session(fight.pool, fight.session, guest):
        await fight.start()
        waiting, resume = asyncio.Event(), asyncio.Event()
        lifetime = fight.session.lifetime
        assert lifetime is not None
        name = "interrupt" if close_first else "end"
        original = getattr(play_fights, name)

        async def pause(*args, **kwargs):
            waiting.set()
            try:
                await resume.wait()
            finally:
                resume.set()
            await original(*args, **kwargs)

        monkeypatch.setattr(play_fights, name, pause)
        lock_owner, lock_name = (play_fights, "lock_session") if close_first else (session_ledger, "_lock_open")
        original_lock = getattr(lock_owner, lock_name)
        lock_attempt = asyncio.get_running_loop().create_future()

        async def observe_lock(conn, *args, **kwargs):
            if not lock_attempt.done():
                lock_attempt.set_result(conn.get_server_pid())
            return await original_lock(conn, *args, **kwargs)

        monkeypatch.setattr(lock_owner, lock_name, observe_lock)
        async with asyncio.timeout(10):
            async with asyncio.TaskGroup() as tasks:

                async def end():
                    if close_first:
                        with pytest.raises(RuntimeError, match="Fight requires an open session"):
                            await fight.invoke(fight.tools, "activate", actor=guest, id="thyra_wildmothers_wrath")
                    else:
                        _, result = await fight.call("end_combat", outcome="defeat")
                        assert result["outcome"] == "defeat"

                first, second = (
                    (lifetime.close("disconnect"), end()) if close_first else (end(), lifetime.close("disconnect"))
                )
                tasks.create_task(first)
                await waiting.wait()
                tasks.create_task(second)
                backend = await lock_attempt
                while not await fight.pool.fetchval("SELECT pg_blocking_pids($1)", backend):
                    await asyncio.sleep(0.01)
                resume.set()
        [(_, data)] = await ledger_rows(fight.pool, host, "fight_end")
        assert data["outcome"] == ("unfinished" if close_first else "defeat")
        deaths = await ledger_rows(fight.pool, host, "death")
        assert len(deaths) == (0 if close_first else 1)
        if close_first:
            assert f"Dropped late tool event for session {lifetime.session_id}" in caplog.messages


@pytest.mark.parametrize("lost", [False, True], ids=["live", "worker"])
async def test_session_close_retries_after_end_insert(fight: Fight, lost, monkeypatch, caplog) -> None:
    host, guest = fight.ids
    async with registered_ledger_session(fight.pool, fight.session, guest) as sid:
        await fight.start()
        lifetime = fight.session.lifetime
        assert lifetime is not None
        image, players = await fight.row(), await profile(fight)
        finish = play_fights._finish

        async def fail_after_end(*args, **kwargs):
            await finish(*args, **kwargs)
            raise RuntimeError("post-interrupt write failure")

        async def close():
            if lost:
                await poll_session_closures()
            else:
                await lifetime.close("disconnect")

        if lost:
            await fight.pool.execute(
                "UPDATE sessions SET last_alive_at=last_alive_at-$2::interval WHERE session_id=$1",
                sid,
                timedelta(minutes=5),
            )
        with monkeypatch.context() as fault:
            fault.setattr(play_fights, "_finish", fail_after_end)
            if lost:
                await close()
                assert "post-interrupt write failure" in caplog.text
            else:
                with pytest.raises(RuntimeError, match="post-interrupt write failure"):
                    await close()
        assert await fight.row() == image
        assert await profile(fight) == players
        assert await ledger_rows(fight.pool, host, "fight_end") == []
        assert await fight.pool.fetchval("SELECT ended_at FROM sessions WHERE session_id=$1", sid) is None
        assert (
            await fight.pool.fetchval(
                "SELECT count(*) FROM session_members WHERE session_id=$1 AND left_at IS NULL", sid
            )
            == 2
        )

        await close()
        await close()
        [(_, end)] = await ledger_rows(fight.pool, host, "fight_end")
        assert end["outcome"] == "unfinished"
        assert await fight.pool.fetchval("SELECT end_reason FROM sessions WHERE session_id=$1", sid) == (
            "lost" if lost else "disconnect"
        )
        assert await profile(fight) == players


async def test_a_missing_combat_image_does_not_starve_other_lost_sessions(fight: Fight, caplog) -> None:
    host, guest = fight.ids
    other = GnasherHarness()
    await other.prepare(companion=None)
    try:
        async with (
            registered_ledger_session(fight.pool, fight.session, guest) as damaged,
            registered_ledger_session(other.pool, other.sd) as healthy,
        ):
            entered = await fight.start()
            combat_id = entered["combat_id"]
            await other.command("enter_mode", {"mode": "combat", "encounter_id": other.encounter_id})
            image = await fight.row()
            await db_mutations.delete_combat_state(combat_id, conn=fight.pool)
            await fight.pool.execute(
                """
                UPDATE sessions SET last_alive_at=clock_timestamp() -
                    CASE WHEN session_id=$1 THEN interval '10 minutes' ELSE interval '5 minutes' END
                WHERE session_id IN ($1, $2)
                """,
                damaged,
                healthy,
            )
            try:
                await poll_session_closures()
                assert f"Missing combat image for open fight {combat_id}" in caplog.text
                assert "Error closing lost sessions" in caplog.text
                assert await fight.pool.fetchval("SELECT end_reason FROM sessions WHERE session_id=$1", damaged) is None
                assert await ledger_rows(fight.pool, host, "fight_end") == []
                assert (
                    await fight.pool.fetchval("SELECT end_reason FROM sessions WHERE session_id=$1", healthy) == "lost"
                )
                [(_, end)] = await ledger_rows(other.pool, other.players[0], "fight_end")
                assert end["outcome"] == "unfinished"
            finally:
                await fight.write_row(image)
    finally:
        await other.close()


async def test_another_open_session_cannot_claim_the_fight_start(fight: Fight) -> None:
    host, guest = fight.ids
    other = GnasherHarness()
    await other.prepare(companion=None)
    try:
        async with (
            registered_ledger_session(fight.pool, fight.session, guest) as sid,
            registered_ledger_session(other.pool, other.sd) as foreign_sid,
        ):
            entered = await fight.start()
            before = await fight.row()
            original = fight.session.lifetime
            fight.session.lifetime = other.sd.lifetime
            try:
                with pytest.raises(
                    RuntimeError, match=f"Missing fight start for {entered['combat_id']} in session {foreign_sid}"
                ):
                    await fight.call("end_combat", outcome="fled")
            finally:
                fight.session.lifetime = original
            assert await fight.row() == before
            assert await ledger_rows(fight.pool, host, "fight_end") == []
            _, result = await fight.call("end_combat", outcome="fled")
            assert result["outcome"] == "fled"
            [(end_sid, _)] = await ledger_rows(fight.pool, host, "fight_end")
            assert end_sid == sid
    finally:
        await other.close()


async def test_departure_after_close_does_not_restore_the_settled_image(fight: Fight) -> None:
    _, guest = fight.ids
    async with registered_ledger_session(fight.pool, fight.session, guest):
        entered = await fight.start()
        await fight.declare()
        lifetime = fight.session.lifetime
        assert lifetime is not None and fight.lifecycle is not None
        await lifetime.close("disconnect")
        with pytest.raises(RuntimeError, match="Fight requires an open session"):
            await fight.call("resolve_phase")
        assert not await fight.pool.fetchval("SELECT 1 FROM combat_instances WHERE combat_id=$1", entered["combat_id"])
        assert await fight.lifecycle.authorize(guest)
        await leave(fight.session, guest)
        assert fight.session.combat_state.get_participant(guest) is None
        assert not await fight.pool.fetchval("SELECT 1 FROM combat_instances WHERE combat_id=$1", entered["combat_id"])
        assert await fight.pool.fetchval("SELECT count(*) FROM fight_members WHERE player_id=$1", guest) == 1


async def test_close_waits_for_a_reward_already_holding_the_fighter(fight: Fight, monkeypatch) -> None:
    host, guest = fight.ids
    needs_fighters = asyncio.Event()
    interrupt = play_fights.interrupt

    async def interrupting(*args):
        needs_fighters.set()
        await interrupt(*args)

    monkeypatch.setattr(play_fights, "interrupt", interrupting)
    async with registered_ledger_session(fight.pool, fight.session, guest):
        await fight.start()
        lifetime = fight.session.lifetime
        assert lifetime is not None
        async with fight.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT 1 FROM players WHERE player_id=$1 FOR UPDATE", host)
            closing = asyncio.create_task(session_ledger.close(fight.pool, lifetime.session_id, "player_leave"))
            await needs_fighters.wait()
            async with play_events.bind(lifetime):
                await db_mutations_inventory.credit_player_gold(host, 1, source="combat", conn=conn)
        closed = await closing
        assert closed is not None and closed["end_reason"] == "player_leave"
