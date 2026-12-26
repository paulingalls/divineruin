import asyncio
import json
from unittest.mock import patch
from uuid import uuid4

import asyncpg
import pytest
from _patron_gateway_fixtures import GIFT, MARKET, MILL, charm, cross, offer, party_rows, prepare, snapshot, visit
from _unbound_path_fixtures import world as world
from acceptance._encounter_registry_helpers import replace_family
from acceptance.play_event_rows import ledger_rows, refuse_ledger_insert
from authored_event_fixture import authored_event, install_events
from livekit.agents.llm import ToolError
from quest_fixtures import stored_quest_progress

import db_content_queries
import db_mutations
import db_mutations_resonance
import db_queries
from encounter_places import AtPlace, FamilyPlaces

# Nythera's Gateway ability and its transaction boundaries.
pytestmark = pytest.mark.pack_acceptance


async def test_gateway_rolls_back_spend_party_arrival_and_resonance(world, monkeypatch, rolls) -> None:
    agent = await prepare(world)
    follower = world.ids[1]
    flag = "architect_entry_probe"

    async def record_entry(
        session, previous_location_id, destination_id, destination_location, member_ids, *, queries, mutations, conn
    ) -> None:
        await mutations.set_player_flag(follower, flag, destination_id, conn=conn)

    replace_family(monkeypatch, "architect", places=FamilyPlaces(entry=AtPlace(record_entry, ids=(MILL,))))
    before = await snapshot(world, agent)
    revisions = [await db_queries.get_player_at_patron_revision(pid) for pid in world.ids]
    before_events = {pid: await ledger_rows(world.pool, pid, "location") for pid in world.ids}
    async with refuse_ledger_insert(world.pool, follower, "location") as diagnostic:
        with pytest.raises(asyncpg.CheckViolationError, match=diagnostic):
            await cross(world, agent)
    assert await snapshot(world, agent) == before
    assert {pid: await ledger_rows(world.pool, pid, "location") for pid in world.ids} == before_events
    update = db_mutations_resonance.update_player_resonance

    async def fail_after_update(player_id, current, *, conn):
        assert player_id == follower and conn.is_in_transaction()
        await update(player_id, current, conn=conn)
        rows = await party_rows(world, conn=conn)
        assert {row["location_id"] for row in rows.values()} == {MILL}
        assert rows[follower]["flags"][flag] == MILL
        assert rows[follower]["patron_gifts"][GIFT]["spent"] and rows[follower]["resonance"]["current"] == 14
        raise ToolError("Injected failure after all gateway writes")

    with (
        patch.object(db_mutations_resonance, "update_player_resonance", side_effect=fail_after_update) as injected,
        pytest.raises(ToolError, match="Injected failure after all gateway writes"),
    ):
        await cross(world, agent)
    injected.assert_awaited_once()
    assert await snapshot(world, agent) == before
    assert [await db_queries.get_player_at_patron_revision(pid) for pid in world.ids] == revisions
    with rolls({}):
        assert (await cross(world, agent))["location"]["id"] == MILL
    assert (await party_rows(world))[follower]["flags"][flag] == MILL


async def test_gateway_respects_other_registered_departure_guard(world, monkeypatch) -> None:
    agent = await prepare(world)
    before = await snapshot(world, agent)

    def refuse_departure(players: dict[str, dict], destination_id: str) -> None:
        raise ToolError("The Architect has sealed the passage.")

    replace_family(
        monkeypatch, "architect", places=FamilyPlaces(departure_guard=AtPlace(refuse_departure, ids=(MARKET,)))
    )
    with pytest.raises(ToolError, match="The Architect has sealed the passage"):
        await cross(world, agent)
    assert await snapshot(world, agent) == before
    replace_family(
        monkeypatch, "architect", places=FamilyPlaces(departure_guard=AtPlace(refuse_departure, ids=(MILL,)))
    )
    assert (await cross(world, agent))["location"]["id"] == MILL


async def test_gateway_omits_and_refuses_a_retired_destination(world, monkeypatch) -> None:
    agent = await prepare(world)
    assert MILL in {row["id"] for row in (await offer(world, agent))["destinations"]}
    get_location = db_content_queries.get_location

    async def with_retired_mill(location_id, **kwargs):
        row = await get_location(location_id, **kwargs)
        assert row is not None
        return {**row, "retired": {"successor": MARKET}} if location_id == MILL else row

    monkeypatch.setattr(db_content_queries, "get_location", with_retired_mill)
    assert MILL not in {row["id"] for row in (await offer(world, agent))["destinations"]}
    before = await snapshot(world, agent)
    with pytest.raises(ToolError, match=f"Destination '{MILL}' is retired"):
        await cross(world, agent)
    assert await snapshot(world, agent) == before


async def test_gateway_saves_each_party_member_on_still_entry(world, rolls) -> None:
    agent = await prepare(world)
    host, follower = world.ids
    zone = "ashmark_still"
    await visit(world, follower, zone)

    charm_flag = f"still_charm:{zone}"
    dwell_flag = f"still_dwell:{zone}"
    saves = {host: 20, follower: 1}
    with rolls({20: [saves[player_id] for player_id in sorted(world.ids)]}):
        result = await cross(world, agent, zone)
        assert result["location"]["id"] == zone
        rows = await party_rows(world)
        assert charm_flag in rows[follower].get("flags", {})
    assert {charm_flag, dwell_flag}.isdisjoint(rows[host].get("flags", {}))
    assert json.loads(rows[follower]["flags"][charm_flag]) == {
        "location_id": zone,
        "kind": "paradise_trap",
        "remaining_zone_hours": None,
    }
    dwell = json.loads(rows[follower]["flags"][dwell_flag])
    assert dwell["elapsed"] == dwell["saves"] == 0
    assert result["still"]["charmed_players"] == [
        {"player_id": follower, "cue": "Follower does not want to leave the Still."},
    ]


async def test_gateway_locks_earlier_party_member_before_follower(world):
    earlier, follower = sorted(world.ids)
    agent = await prepare(world, follower_index=world.ids.index(follower), origin="ashmark_still")
    async with asyncio.TaskGroup() as tasks:
        async with world.pool.acquire() as blocker, blocker.transaction():
            await charm(world, earlier, "ashmark_still", conn=blocker)
            crossing = tasks.create_task(refused_crossing(world, agent, follower))
            async with asyncio.timeout(5):
                while not await world.pool.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE $1 = ANY(pg_blocking_pids(pid)))",
                    blocker.get_server_pid(),
                ):
                    assert not crossing.done(), "Gateway did not wait for the locked party member"
                    await asyncio.sleep(0.01)
            async with world.pool.acquire() as observer, observer.transaction():
                assert (
                    await observer.fetchval(
                        "SELECT player_id FROM players WHERE player_id = $1 FOR UPDATE NOWAIT", follower
                    )
                    == follower
                )
    rows = await party_rows(world)
    assert {row["location_id"] for row in rows.values()} == {"ashmark_still"}
    assert GIFT not in rows[follower]["patron_gifts"] and rows[follower]["resonance"]["current"] == 9


async def refused_crossing(world, agent, follower):
    async with asyncio.timeout(10):
        with pytest.raises(ToolError, match="Host does not want to leave the Still"):
            await cross(world, agent, actor=follower)


async def test_gateway_obeys_the_destination_gate_before_spending(world, monkeypatch):
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"gateway-gate-{uuid4().hex}:")
    agent = await prepare(world)
    row = json.loads(await world.pool.fetchval("SELECT data FROM locations WHERE id=$1", MILL))
    blocked = "The gateway hums, but the far arch stays dark."
    opened = "A bell rings through the arch. The way is clear."
    gated = dict(row, requires={"player_flag": "companion_met"}, blocked_hint=blocked, open_hint=opened)
    await world.pool.execute("UPDATE locations SET data=$2::jsonb WHERE id=$1", MILL, json.dumps(gated))
    try:
        host = world.ids[0]
        await db_mutations.set_player_flag(host, "companion_met", True)
        lifecycle = world.ctx.userdata.multiplayer_owner.lifecycle
        lifecycle._on_disconnected(lifecycle.room.remote_participants[host])
        before = await snapshot(world, agent)
        assert await cross(world, agent) == {"blocked": True, "destination": MILL, "message": blocked}
        assert await snapshot(world, agent) == before
        await db_mutations.set_player_flag(world.ids[1], "companion_met", True)
        arrived = await cross(world, agent)
        assert arrived["location"]["id"] == MILL and arrived["gate_openings"]["lines"] == [opened]
        assert (await party_rows(world))[world.ids[1]]["patron_gifts"][GIFT]["spent"]
    finally:
        await world.pool.execute("UPDATE locations SET data=$2::jsonb WHERE id=$1", MILL, json.dumps(row))


@pytest.mark.parametrize("stage", [0, 1], ids=["reaches-stage", "already-at-stage"])
async def test_gateway_arrival_surfaces_authored_cue_for_both_travelers(world, stage):
    agent = await prepare(world)
    # Parallel cases share the event table, so a neighbour's row must not carry this cue.
    cue = f"The mill wheel strikes a hollow note {uuid4().hex}."
    await db_mutations.set_player_quest(
        world.ids[0], "greyvale_anomaly", await stored_quest_progress("greyvale_anomaly", stage)
    )
    event = authored_event(
        MILL,
        cue,
        trigger={
            "moments": ["place_entered", "quest_stage_changed"],
            "location_id": MILL,
            "condition": {"quest_stage_exact": {"quest": "greyvale_anomaly", "stage": "stage_2_gather_intel"}},
        },
        world_effects=["set_flag:gateway_note:true"],
    )
    async with install_events(event):
        receipt = await cross(world, agent)
        assert json.dumps(receipt).count(cue) == 1
        assert ("authored_events" in receipt) == (stage == 1)
        rows = await party_rows(world)
        assert all(row["flags"]["gateway_note"] is True for row in rows.values())
