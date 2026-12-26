# proof-family: sessions
"""A fresh session repairs retired place references against its own release."""

import json
from functools import partial

import asyncpg
import pytest
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.play_event_rows import ledger_rows, refuse_ledger_insert
from acceptance.release_snapshot_fixtures import apply
from acceptance.release_snapshot_fixtures import authored_release as authored_release
from acceptance.test_content_retirement import retire_destination

import agent
import db
import db_activity_queries
import db_queries

OLD = "fixture_fallow"
NEW = "fixture_road"


async def saved_player(player_id: str) -> dict:
    row = await db_queries.get_player(player_id)
    assert row is not None
    return row


async def test_pinned_reconnect_and_next_session(
    authored_release, fresh_migrated_db, livekit_server, tmp_path, monkeypatch
):
    delivery = agent.deliver_speech
    greetings = []

    async def capture(session, **kwargs):
        if "greeting" in kwargs["description"]:
            greetings.append(kwargs["instructions"])
        return await delivery(session, **kwargs)

    monkeypatch.setattr(agent, "deliver_speech", capture)
    first = await apply(fresh_migrated_db)
    async with episode(
        livekit_server,
        tmp_path,
        prepare=partial(prepare_persisted_player, location=OLD),
        initial_agent="ExplorationAgent",
        preserve=True,
    ) as run:
        player_id = run.player_id
        assert db.pinned_content_release() == first
        retire_destination(authored_release)
        second = await apply(fresh_migrated_db)
        before = len(run.packets("session_init"))
        await run.reconnect()
        await until(lambda: len(run.packets("session_init")) > before)
        assert db.pinned_content_release() == first
        assert run.session.userdata.location_id == OLD
        assert run.packets("session_init")[-1]["location"]["name"] == "East Fallow"
        assert any(row["location_id"] == OLD for row in run.packets("session_init")[-1]["map_locations"])
        assert (await saved_player(player_id))["location_id"] == OLD
        await until(lambda: run.instructed("The player reconnected after a brief drop."))
        assert len(greetings) == 1 and "no longer reachable" not in greetings[0]
        for destination in (NEW, OLD):
            await run.command("move_player", {"destination_id": destination})
            assert (await saved_player(player_id))["location_id"] == destination
        progress = await db_activity_queries.get_player_map_progress(player_id)
        assert any(OLD in row["connections"] for row in progress)

    for resumed in (True, False):
        await db.close_all()
        greetings.clear()
        async with episode(
            livekit_server,
            tmp_path,
            player_id=player_id,
            initial_agent="ExplorationAgent",
            preserve=resumed,
        ) as run:
            assert db.pinned_content_release() == second
            assert run.session.userdata.location_id == NEW
            assert (await saved_player(player_id))["location_id"] == NEW
            if resumed:
                relocations = await ledger_rows(await db.get_pool(), player_id, "location")
                assert relocations[-1] == (run.session.userdata.session_id, {"old_location": OLD, "new_location": NEW})
            packet = run.packets("session_init")[-1]
            assert packet["location"]["name"] == "Lime Road"
            assert packet["map_locations"] and packet["map_progress"]
            assert all(row["location_id"] != OLD for row in packet["map_locations"])
            assert all(row["location_id"] != OLD for row in packet["map_progress"])
            road = next(row for row in packet["map_progress"] if row["location_id"] == NEW)
            assert OLD not in road["connections"]
            assert "fixture_quay" in road["connections"]
            assert await db_activity_queries.get_player_map_progress(player_id) == progress
            assert len(greetings) == 1
            assert f"enter_location with '{NEW}'" in greetings[0]
            assert ("East Fallow" in greetings[0]) is resumed
            if resumed:
                assert "Lime Road" in greetings[0] and "no longer reachable" in greetings[0]


async def test_guest_admission_moves_only_guest_and_rolls_back_all_fields(
    authored_release, fresh_migrated_db, livekit_server, tmp_path, monkeypatch
):
    from uuid import uuid4

    import db_mutations_resurrection
    import db_mutations_travel
    import participant_lifecycle
    import session_hydration

    retire_destination(authored_release)
    await apply(fresh_migrated_db)
    guest = f"retired-guest-{uuid4().hex}"
    await prepare_persisted_player(guest, location=OLD)
    await db_mutations_resurrection.set_last_rested_settlement(guest, OLD)
    journey = {"destination": OLD, "mode": "dangerous", "wrong_area": True}
    await db_mutations_travel.update_player_travel_state(guest, journey)
    original = await saved_player(guest)
    speeches = []
    delivery = participant_lifecycle.deliver_speech

    async def capture(session, **kwargs):
        speeches.append(kwargs["instructions"])
        return await delivery(session, **kwargs)

    monkeypatch.setattr(participant_lifecycle, "deliver_speech", capture)
    async with episode(
        livekit_server,
        tmp_path,
        prepare=partial(prepare_persisted_player, location="fixture_quay"),
        initial_agent="ExplorationAgent",
    ) as run:
        host = await saved_player(run.player_id)
        member, packets = await run.connect_member(guest)
        await until(lambda: any(event["type"] == "session_init" for event, _ in packets))
        packet = next(event for event, _ in packets if event["type"] == "session_init")
        assert packet["character"]["player_id"] == guest
        assert packet["location"]["name"] == "Lime Road"
        assert run.session.userdata.location_id == "fixture_quay"
        assert await saved_player(run.player_id) == host
        repaired = await saved_player(guest)
        assert repaired["location_id"] == repaired["last_rested_settlement_id"] == NEW
        assert await ledger_rows(await db.get_pool(), guest, "location") == [
            (run.session.userdata.session_id, {"old_location": OLD, "new_location": NEW})
        ]
        assert repaired["travel_state"] == {**journey, "destination": NEW}
        assert repaired["attributes"] == original["attributes"]
        await until(lambda: bool(speeches))
        assert len(speeches) == 1
        assert "Vale" in speeches[0] and "East Fallow" in speeches[0] and "Lime Road" in speeches[0]
        assert "use travel" not in speeches[0]

        owner = run.session.userdata.multiplayer_owner
        assert owner is not None
        await member.disconnect()
        await until(lambda: not owner.lifecycle.is_live(guest))
        _, packets = await run.connect_member(guest)
        await until(lambda: any(event["type"] == "session_init" for event, _ in packets))
        assert await owner.lifecycle.authorize(guest) is not None
        assert len(speeches) == 1

        # An older session can still write the retired location back.
        from db_mutations import update_player_location

        await update_player_location(guest, OLD)
        await db_mutations_resurrection.set_last_rested_settlement(guest, OLD)
        await db_mutations_travel.update_player_travel_state(guest, journey)
        before = await saved_player(guest)
        pool = await db.get_pool()
        before_events = await ledger_rows(pool, guest, "location")
        async with refuse_ledger_insert(pool, guest, "location") as diagnostic:
            with pytest.raises(asyncpg.CheckViolationError, match=diagnostic):
                await session_hydration.admit_player_places(guest, before)
        assert await saved_player(guest) == before
        assert await ledger_rows(pool, guest, "location") == before_events

        async def fail_final_write(*args, **kwargs):
            raise RuntimeError("injected travel write failure")

        with monkeypatch.context() as fault:
            fault.setattr(db_mutations_travel, "update_player_travel_state", fail_final_write)
            with pytest.raises(RuntimeError, match="injected travel write failure"):
                await session_hydration.admit_player_places(guest, before)
        observer = await asyncpg.connect(fresh_migrated_db)
        try:
            assert await db_queries.get_player(guest, conn=observer) == before
            assert await ledger_rows(pool, guest, "location") == before_events
        finally:
            await observer.close()


async def test_lost_journey_retries_to_the_destination_named_in_the_opening(
    authored_release, fresh_migrated_db, livekit_server, tmp_path, rolls
):
    import re

    from acceptance.release_snapshot_fixtures import replace_row

    replace_row(authored_release, "locations", OLD, navigation="dense_forest")
    await apply(fresh_migrated_db)
    with rolls({20: 1}):
        async with episode(
            livekit_server,
            tmp_path,
            prepare=partial(prepare_persisted_player, location="fixture_quay"),
            initial_agent="ExplorationAgent",
            preserve=True,
        ) as run:
            player_id = run.player_id
            lost = await run.command("travel", {"destination_id": OLD, "mode": "dangerous"})
            assert not lost["arrived"] and lost["wrong_area"]
            journey = (await saved_player(player_id))["travel_state"]
            assert journey == {"destination": OLD, "mode": "dangerous", "wrong_area": True}
    await db.close_all()
    retire_destination(authored_release)
    await apply(fresh_migrated_db)
    async with episode(livekit_server, tmp_path, player_id=player_id, initial_agent="ExplorationAgent") as run:
        assert run.session.userdata.location_id == "fixture_quay"
        assert (await saved_player(player_id))["travel_state"] == {**journey, "destination": NEW}
        cue = next(
            (
                match
                for request in run.requests
                for item in request["chat_ctx"].items
                if (
                    match := re.search(
                        r"use travel with destination_id '([^']+)'", getattr(item, "text_content", None) or ""
                    )
                )
            ),
            None,
        )
        assert cue is not None
        receipt = await run.command("travel", {"destination_id": cue[1], "mode": "compressed"})
        assert receipt["arrived"] and receipt["destination"] == NEW
        arrived = await saved_player(player_id)
        assert arrived["location_id"] == NEW and arrived["travel_state"] is None


async def test_last_rest_moves_before_defeat(authored_release, fresh_migrated_db, livekit_server, tmp_path):
    from uuid import uuid4

    from acceptance.release_snapshot_fixtures import replace_row
    from acceptance.test_m44_death_system_capstone import _terminal_state
    from sample_fixtures import make_context, make_mock_room

    import combat_end
    import db_mutations
    from rest_mechanics import record_last_rested_settlement
    from session_data import CombatParticipant

    smithy = "fixture_smithy"
    replace_row(
        authored_release,
        "locations",
        smithy,
        exits={"fallow": {"destination": OLD}, "out": {"destination": "fixture_quay"}},
    )
    replace_row(
        authored_release,
        "locations",
        OLD,
        exits={"smithy": {"destination": smithy}, "west": {"destination": NEW}},
        settlement_tier="city",
        personality="frontier",
    )
    await apply(fresh_migrated_db)
    player_id = f"retired-rest-{uuid4().hex}"
    location = "fixture_crag_pass"
    await prepare_persisted_player(player_id, location=location)
    assert await record_last_rested_settlement([player_id], smithy) == OLD
    await db.close_all()
    retire_destination(authored_release)
    await apply(fresh_migrated_db)

    async with episode(livekit_server, tmp_path, player_id=player_id, initial_agent="ExplorationAgent") as run:
        assert run.session.userdata.location_id == location
        saved = await saved_player(player_id)
        assert saved["last_rested_settlement_id"] == NEW
        assert not run.instructed("East Fallow is no longer reachable")

        player = CombatParticipant(
            id=player_id,
            name="Vale",
            type="player",
            initiative=15,
            hp_current=0,
            hp_max=saved["hp"]["max"],
            ac=14,
            is_fallen=True,
            is_dead=True,
        )
        enemy = CombatParticipant(
            id="goblin", name="Goblin", type="enemy", initiative=12, hp_current=7, hp_max=7, ac=10
        )
        state = _terminal_state("combat-retired-rest", player, enemy)
        state.location_id = location
        await db_mutations.save_combat_state(state.combat_id, state.to_dict())
        ctx = make_context(player_id, location_id=location, room=make_mock_room())
        ctx.userdata.combat_state = state
        _, receipt = await combat_end._end_combat_impl(ctx, "defeat")
        assert json.loads(receipt)["death_contexts"][0]["anchor"] == NEW
        assert ctx.userdata.location_id == (await saved_player(player_id))["location_id"] == NEW


async def test_onboarding_return_moves_out_of_a_retired_place(
    authored_release, fresh_migrated_db, livekit_server, monkeypatch
):
    from acceptance.fresh_recap_harness import RecapHarness
    from acceptance.test_fresh_recap import seed

    retire_destination(authored_release)
    await apply(fresh_migrated_db)
    captured = []
    async with RecapHarness(livekit_server) as harness:
        pid = await harness.player(location=OLD, beat=1)
        await seed(pid, "saved")
        delivery = agent.deliver_speech

        async def capture(session, **kwargs):
            captured.append(kwargs["instructions"])
            return await delivery(session, **kwargs)

        with monkeypatch.context() as speech:
            speech.setattr(agent, "deliver_speech", capture)
            job = await harness.start(pid)
            assert (await job.wait()).location_id == NEW
        assert (await saved_player(pid))["location_id"] == NEW
        notices = [cue for cue in captured if "East Fallow is no longer reachable" in cue]
        assert len(notices) == 1


def test_journey_cue_names_a_successor_without_navigation():
    from retired_places import relocation_cue

    cue = relocation_cue("Vale", None, NEW, "fixture_quay", {NEW: {"name": "Lime Road"}})
    assert f"Lime Road ('{NEW}')" in cue
    assert "use travel" not in cue
