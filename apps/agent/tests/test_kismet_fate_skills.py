import json
from contextlib import nullcontext

import asyncpg
import pytest
from _kismet_fate_skills_fixtures import (
    DESTINATION,
    DISCOVER,
    FATE,
    GATHER,
    INSPIRED,
    JOURNAL,
    ORIGIN,
    SKILL,
    SOCIAL,
    event_types,
    herb_node,
    keep,
    place_party,
    prepare_discovery,
    quantity,
    quest_stage,
)
from _kismet_fate_skills_fixtures import party as party
from _kismet_fate_skills_fixtures import travel_quest as travel_quest
from _patron_engine_fixtures import configure
from _unbound_path_fixtures import row
from _unbound_path_fixtures import world as world
from acceptance.play_event_rows import ledger_rows, refuse_ledger_insert
from authored_event_fixture import authored_event, install_events
from livekit.agents.llm import ToolError
from sample_fixtures import published_payloads

import db_mutations
import db_mutations_gathering
import db_queries
import db_relationship_queries
from db_content_queries import get_gathering_nodes_at_location
from party_state import PartyState
from patron_gifts import VEYTHAR_INSIGHT

# Requires the shipped kismet_fates_thread row.
pytestmark = pytest.mark.pack_acceptance
HALL = "accord_guild_hall"


async def test_remote_persuasion_refuses_before_offering_fate(world, party, set_aethos_clock):
    call, _ = party
    session = world.ctx.userdata
    guest = world.ids[1]
    await place_party(world, HALL)
    set_aethos_clock(23)
    npc = SOCIAL["npc_id"]
    await db_mutations.set_npc_disposition(npc, guest, "neutral", "setup")
    before = await row(world)
    with world.rolls({20: 20, 4: 1}), pytest.raises(ToolError, match=f"{npc} isn't here"):
        receipt = await call(1, "check", roll=SOCIAL)
        pytest.fail(f"Remote persuasion returned {receipt}")
    assert session.fate_offer is None
    assert await row(world) == before
    assert await db_relationship_queries.get_npc_disposition(npc, guest) == "neutral"
    assert not event_types(session)


@pytest.mark.parametrize("new_standing", [None, "unfriendly"])
async def test_ally_social_sway_waits_and_uses_current_standing(world, party, new_standing, set_aethos_clock):
    await place_party(world, HALL)
    call, _ = party
    host, guest = world.ids
    session = world.ctx.userdata
    npc = SOCIAL["npc_id"]
    await db_mutations.set_npc_disposition(npc, guest, "neutral", "setup")
    with world.rolls({20: [1, 20], 4: [1]}):
        offer = (await call(1, "check", roll=SOCIAL))["fate_offer"]
        assert offer["roller_id"] == guest
        assert await db_relationship_queries.get_npc_disposition(npc, guest) == "neutral"
        assert (await row(world))["conditions"] == INSPIRED
        assert not event_types(session)
        if new_standing:
            await db_mutations.set_npc_disposition(npc, guest, new_standing, "another session")
        set_aethos_clock(23)
        kept = await keep(call, offer)
    expected = "friendly" if new_standing else "trusted"
    assert (kept["previous_disposition"], kept["new_disposition"]) == (new_standing or "neutral", expected)
    assert await db_relationship_queries.get_npc_disposition(npc, guest) == expected
    assert await db_relationship_queries.get_npc_disposition(npc, host) is None
    assert (await row(world))["conditions"] == []
    assert (await row(world, 0))["conditions"] == INSPIRED
    dice, changed = published_payloads(session.room)
    assert dice["type"] == "dice_roll" and dice["roll_type"] == "social_check"
    assert (dice["roll"], dice["modifier"], dice["total"], dice["success"]) == (
        20,
        kept["total"] - 20,
        kept["total"],
        True,
    )
    assert (dice["dramatic"], dice["context"]) == (kept["dramatic"], kept["context"])
    assert changed == {
        "type": "disposition_changed",
        "npc_id": npc,
        "npc_name": "Guildmaster Torin",
        "previous": new_standing or "neutral",
        "new": expected,
        "reason": "social_check: persuasion",
    }


@pytest.mark.parametrize("depleted", [False, True])
async def test_ally_gather_waits_and_selects_from_current_nodes(world, party, depleted):
    call, _ = party
    session = world.ctx.userdata
    host, guest = world.ids
    await place_party(world, DESTINATION)
    await world.pool.execute(
        "INSERT INTO skill_advancement (player_id,skill_id,tier,use_counter) VALUES ($1,'nature','expert',0)", guest
    )
    async with herb_node(world) as node_id:

        async def node():
            return next(n for n in await get_gathering_nodes_at_location(DESTINATION) if n["id"] == node_id)

        with world.rolls({20: [1, 20], 4: [1]}):
            offer = (await call(1, "check", roll=GATHER))["fate_offer"]
            assert offer["roller_id"] == guest
            assert (await node())["quantity"] == 1 and not (await node())["discovered"]
            assert await db_queries.get_player_inventory(guest) == []
            assert (await row(world))["conditions"] == INSPIRED
            assert not event_types(session)
            if depleted:
                await db_mutations_gathering.deplete_node_quantity(node_id, 1, conn=world.pool)
            kept = await keep(call, offer)
        assert (await node())["quantity"] == 0
        assert (await node())["discovered"] is not depleted
        assert kept["node_revealed"] == (None if depleted else node_id)
    assert kept["materials"].count("quality_wood") == 2
    assert kept["materials"].count("plant_fiber") == (0 if depleted else 1)
    for item in set(kept["materials"]):
        assert await quantity(guest, item) == kept["materials"].count(item)
    assert await db_queries.get_player_inventory(host) == []
    assert (await row(world))["conditions"] == []
    [packet] = [e for e in published_payloads(session.room) if e.get("roll_type") == "gathering_check"]
    assert (packet["roll"], packet["modifier"], packet["total"], packet["success"]) == (
        20,
        kept["total"] - 20,
        kept["total"],
        True,
    )
    assert (packet["dramatic"], packet["context"]) == (kept["dramatic"], kept["context"])
    assert event_types(session).count("dice_roll") == 1
    assert [event.event_type for event in session.event_bus.drain()].count("hidden_revealed") == int(not depleted)
    assert "hidden_revealed" not in event_types(session)
    assert event_types(session).count("inventory_updated") == 1
    assert event_types(session).count("play_sound") == 1
    assert not session.session_items_found
    assert session.player_summary_metrics[guest]["items_found"]


@pytest.mark.parametrize("kept_face,party_quest", [(20, True), (1, True), (20, False)])
async def test_ally_discovery_waits_before_granting_and_advances_primary_quest(world, party, kept_face, party_quest):
    call, _ = party
    host, guest = world.ids
    session = world.ctx.userdata
    if party_quest:
        await prepare_discovery(world)
    else:
        await place_party(world, "greyvale_ruins_entrance")
    quest_id = "greyvale_anomaly"
    with world.rolls({20: [21 - kept_face, kept_face], 4: [1]}):
        result = await call(1, "check", roll=DISCOVER)
        token = result["guaranteed_discovery"]["element_id"]
        assert token == "ressa_corrow_scout_token"
        assert (await row(world))["flags"][f"{token}.discovered"] is True
        offer = result["fate_offer"]
        assert offer["roller_id"] == guest
        assert not (await row(world))["flags"].get(f"{JOURNAL}.discovered")
        assert (await row(world))["conditions"] == INSPIRED
        if party_quest:
            assert await quest_stage(host, quest_id) == 3
        else:
            session.party.members.extend(PartyState.solo("new_ally").members)
        assert not session.attempted_discoveries
        assert [
            event.payload["element_id"] for event in session.event_bus.drain() if event.event_type == "hidden_revealed"
        ] == [token]
        assert event_types(session) == []
        kept = await keep(call, offer)
    discovered = kept_face == 20
    assert kept["outcome"] == ("discovered" if discovered else "not_found")
    assert (await row(world))["flags"].get(f"{JOURNAL}.discovered", False) == discovered
    assert await quantity(guest, JOURNAL) == int(discovered)
    assert await db_queries.get_inventory_item(host, JOURNAL) is None
    if party_quest:
        assert await quest_stage(host, quest_id) == 3 + discovered
    assert session.attempted_discoveries == {f"{guest}:investigation:{JOURNAL}"}
    assert (await row(world))["conditions"] == []
    assert event_types(session).count("dice_roll") == 1
    [packet] = [e for e in published_payloads(session.room) if e.get("roll_type") == "skill_check"]
    assert (packet["roll"], packet["modifier"], packet["total"]) == (kept_face, kept["modifier"], kept["total"])
    assert "success" not in packet
    assert [event.event_type for event in session.event_bus.drain()].count("hidden_revealed") == int(discovered)
    assert "hidden_revealed" not in event_types(session)
    assert event_types(session).count("quest_updated") == int(discovered and party_quest)


@pytest.mark.parametrize("kept_face", [20, 1, None], ids=["arrival", "lost", "established-road"])
async def test_ally_navigation_waits_before_party_writes(world, party, travel_quest, kept_face, set_aethos_clock):
    call, agent = party
    host, guest = world.ids
    session = world.ctx.userdata
    original_players = [await row(world, i) for i in range(2)]
    location = DESTINATION if kept_face else "greyvale_south_road"
    hours = 4 if kept_face != 1 else 12
    set_aethos_clock(10 if kept_face else 21)
    cue = "The trail rings under your feet."
    event = authored_event(
        location,
        cue,
        trigger={
            "moments": ["place_entered", "quest_stage_changed"],
            "location_id": location,
            "condition": {
                "quest_stage_exact": {"quest": travel_quest, "stage": "go" if kept_face is None else "finish"}
            },
        },
        world_effects=["set_flag:fate_travel_cue:true"],
    )
    async with install_events(event):
        with world.rolls({20: [21 - kept_face, kept_face] if kept_face else [], 4: [1] if kept_face else []}):
            result = await call(
                1,
                "travel",
                destination_id=location,
                mode="scenic",
                hours=hours,
                forced_march=hours > 8,
            )
            if kept_face:
                assert result["fate_offer"]["roller_id"] == guest
                assert [await row(world, i) for i in range(2)] == original_players
                assert session.location_id == ORIGIN
                assert not event_types(session)
                assert await quest_stage(host, travel_quest) == 0
                set_aethos_clock(21)
                result = await keep(call, result["fate_offer"])
            else:
                assert "fate_offer" not in result
    arrived = kept_face != 1
    assert result["arrived"] == arrived
    assert json.dumps(result).count(cue) == int(arrived)
    assert result["time_cost"] == (16 if not arrived else 4)
    for i in range(2):
        player = await row(world, i)
        assert player["travel_hours_since_rest"] == hours
        assert player["location_id"] == (location if arrived else ORIGIN)
        assert player.get("travel_state") == (
            None
            if arrived
            else {
                "destination": DESTINATION,
                "mode": "scenic",
                "wrong_area": True,
            }
        )
        assert ("inspired" in {c["type"] for c in player["conditions"]}) == (i == 0 or kept_face is None)
        assert [c["stacks"] for c in player["conditions"] if c["type"] == "exhausted"] == ([] if arrived else [1])
    arrivals = [packet for packet in published_payloads(session.room) if packet["type"] == "location_changed"]
    assert [packet["time_of_day"] for packet in arrivals] == (["night"] if arrived else [])
    navigation = [e for e in published_payloads(session.room) if e.get("roll_type") == "navigation_check"]
    assert [event["skill"] for event in navigation] == ([] if kept_face is None else ["survival"])
    if kept_face is not None:
        [packet] = navigation
        assert (packet["roll"], packet["modifier"], packet["total"], packet["success"]) == (
            kept_face,
            result["total"] - kept_face,
            result["total"],
            arrived,
        )
        assert (packet["dramatic"], packet["context"]) == (result["dramatic"], result["context"])
    assert await quest_stage(host, travel_quest) == int(kept_face == 20)
    if kept_face == 20:
        assert agent._agent_type == result["quest_updates"][0]["scene_transition"]["region"] == "wilderness"
    else:
        assert agent._agent_type == "city"


@pytest.mark.parametrize("refused", [False, True], ids=["commit", "ledger-refusal"])
async def test_held_arrival_advances_the_quest_it_just_started(world, party, travel_quest, set_aethos_clock, refused):
    call, _ = party
    host, _ = world.ids
    set_aethos_clock(10)
    await world.pool.execute(
        "DELETE FROM public.player_quests WHERE player_id = $1 AND quest_id = $2", host, travel_quest
    )
    cue = "Tracks cross the path ahead."
    event = authored_event(DESTINATION, cue, world_effects=[f"start_quest:{travel_quest}"])
    async with install_events(event):
        with world.rolls({20: [1, 20], 4: [1]}):
            offer = await call(1, "travel", destination_id=DESTINATION, mode="scenic", hours=4)
            assert "authored_events" not in offer
            if refused:
                before = await row(world)
                prior_places = await ledger_rows(world.pool, host, "location")
                async with refuse_ledger_insert(world.pool, host, "quest") as diagnostic:
                    with pytest.raises(asyncpg.CheckViolationError, match=diagnostic):
                        await keep(call, offer["fate_offer"])
                assert await row(world) == before
                assert not await ledger_rows(world.pool, host, "quest")
                assert await ledger_rows(world.pool, host, "location") == prior_places
                assert not await world.pool.fetchval("SELECT 1 FROM event_occurrences WHERE event_id=$1", event["id"])
                return
            result = await keep(call, offer["fate_offer"])
        assert json.dumps(result).count(cue) == 1
        assert await quest_stage(host, travel_quest) == 1
        assert result["quest_updates"][0]["objective"] == "Inspect the ruins"


@pytest.mark.parametrize("roll", [SKILL, DISCOVER], ids=["skill", "discover"])
async def test_veythar_reroll_gets_its_own_fate_offer(world, party, roll):
    call, _ = party
    host, guest = world.ids
    session = world.ctx.userdata
    if roll is DISCOVER:
        await prepare_discovery(world)

    async def uses():
        return await world.pool.fetchval(
            "SELECT use_counter FROM skill_advancement WHERE player_id=$1 AND skill_id=$2",
            guest,
            roll["skill"],
        )

    with world.rolls({20: [1, 2, 20], 4: [1]}):
        original = (await call(1, "check", roll=roll))["fate_offer"]
        await call(0, "activate", id=FATE, offer_id=original["offer_id"], keep="original")
        expected_uses = 1 if roll is SKILL else None
        assert await uses() == expected_uses
        events = published_payloads(session.room)
        held = (await call(1, "activate", id=VEYTHAR_INSIGHT))["fate_offer"]
        assert held["offer_id"] != original["offer_id"] and held["roller_id"] == guest
        assert (await row(world))["patron_gifts"][VEYTHAR_INSIGHT] == {"spent": True, "pending": None}
        assert published_payloads(session.room) == events
        assert await quantity(guest, JOURNAL) == 0
        choice = {"id": FATE, "offer_id": held["offer_id"]}
        await call(0, "activate", **choice)
        kept = await call(0, "activate", **choice, keep="reroll")
    assert kept["roll"] == 20 and "reroll_offer" not in kept

    assert await uses() == expected_uses
    assert (await row(world, 0))["patron_gifts"][FATE] == {"uses_spent": 1}
    if roll is DISCOVER:
        assert await quantity(guest, JOURNAL) == 1
        assert await quantity(host, JOURNAL) == 0
        assert await quest_stage(host, "greyvale_anomaly") == 4
        assert session.attempted_discoveries == {f"{guest}:investigation:{JOURNAL}"}


@pytest.mark.parametrize("producer", ["skill", "insight", "discover", "insight_discover", "social", "gather", "travel"])
async def test_departed_roller_cancels_the_held_operation(world, party, producer):
    call, _ = party
    guest = world.ids[1]
    session = world.ctx.userdata
    if producer == "gather":
        await place_party(world, DESTINATION)
    if producer == "social":
        await place_party(world, HALL)
    if "discover" in producer:
        await prepare_discovery(world)
    checks = {
        "skill": SKILL,
        "insight": SKILL,
        "discover": DISCOVER,
        "insight_discover": DISCOVER,
        "social": SOCIAL,
        "gather": GATHER,
    }
    with world.rolls({20: [1, 1] if producer.startswith("insight") else [1], 4: [1]}):
        if producer == "travel":
            held = await call(1, "travel", destination_id=DESTINATION, mode="scenic")
        else:
            held = await call(1, "check", roll=checks[producer])
        if producer.startswith("insight"):
            await call(0, "activate", id=FATE, offer_id=held["fate_offer"]["offer_id"], keep="original")
            held = await call(1, "activate", id=VEYTHAR_INSIGHT)
        assert held["fate_offer"]["roller_id"] == guest
        player_before = await row(world)
        events_before = event_types(session).count("dice_roll")
        session.multiplayer_owner.lifecycle.mark_departed(guest)
        cancelled = (await call(0, "query_info", kind="inventory"))["settled_fate"]
    assert cancelled["outcome"] == "cancelled" and "no longer present" in cancelled["reason"]
    assert session.fate_offer is None
    assert await row(world) == player_before
    assert event_types(session).count("dice_roll") == events_before


@pytest.mark.parametrize("change", ["origin", "roster", "db-location", "revealed", "foraged-out"])
async def test_held_operation_surfaces_changed_precondition(world, party, change):
    call, _ = party
    host, guest = world.ids
    session = world.ctx.userdata
    if change == "origin":
        await place_party(world, HALL)
    if change == "revealed":
        await prepare_discovery(world)
    # Millhaven has no resource_table, so its one finite node is all there is to forage.
    node = herb_node(world, ORIGIN) if change == "foraged-out" else nullcontext()
    async with node as node_id:
        with world.rolls({20: [20], 4: [1]}):
            if change == "origin":
                held = await call(1, "check", roll=SOCIAL)
                session.location_id = DESTINATION
                expected = "original location"
            elif change == "revealed":
                held = await call(1, "check", roll=DISCOVER)
                await db_mutations.set_player_flag(guest, f"{JOURNAL}.discovered", True)
                expected = "already been revealed"
            elif change == "foraged-out":
                held = await call(1, "check", roll=GATHER)
                assert node_id is not None
                await db_mutations_gathering.deplete_node_quantity(node_id, 1, conn=world.pool)
                expected = "nothing left to forage"
            else:
                held = await call(1, "travel", destination_id=DESTINATION, mode="scenic")
                if change == "roster":
                    session.party.members.extend(PartyState.solo("new_ally").members)
                    expected = "party roster"
                else:
                    await db_mutations.update_player_location(host, DESTINATION)
                    expected = "original location"
            assert held["fate_offer"]["roller_id"] == guest
            before = [await row(world, i) for i in range(2)]

            # Other workers' herb_node fixtures come and go at the same location on the shared dev DB.
            async def nodes():
                rows = await get_gathering_nodes_at_location(ORIGIN)
                return [n for n in rows if not n["id"].startswith("fate_herb_") or n["id"] == node_id]

            nodes_before = await nodes()
            cancelled = (await call(0, "query_info", kind="inventory"))["settled_fate"]
            assert await nodes() == nodes_before
    assert cancelled["outcome"] == "cancelled" and expected in cancelled["reason"]
    assert [await row(world, i) for i in range(2)] == before
    assert await db_queries.get_player_inventory(guest) == []
    assert not session.attempted_discoveries
    assert "location_changed" not in event_types(session) and "dice_roll" not in event_types(session)


@pytest.mark.parametrize("route", ["immediate", "sage", "held"])
async def test_ledger_refusal_rolls_back_discovery_and_quest(world, party, route):
    call, _ = party
    host, guest = world.ids
    session = world.ctx.userdata
    quest_id = "greyvale_anomaly"
    if route != "held":
        await configure(world, "none", "warrior")
    await prepare_discovery(world)
    command = ("check", {"roll": DISCOVER})
    if route != "immediate":
        with world.rolls({20: 1, 4: 1}):
            original = await call(1, "check", roll=DISCOVER)
        if route == "sage":
            assert original["outcome"] == "not_found"
            command = ("activate", {"id": VEYTHAR_INSIGHT})
        else:
            choice = {"id": FATE, "offer_id": original["fate_offer"]["offer_id"]}
            with world.rolls({20: 20, 4: 1}):
                await call(0, "activate", **choice)
            command = ("activate", {**choice, "keep": "reroll"})
    actor = 0 if route == "held" else 1
    before = await row(world)
    prior_events = await ledger_rows(world.pool, host, "quest")
    published = published_payloads(session.room)
    name, args = command
    async with refuse_ledger_insert(world.pool, host, "quest") as diagnostic:
        with world.rolls({20: 20, 4: 1}), pytest.raises(asyncpg.CheckViolationError, match=diagnostic):
            await call(actor, name, **args)
    assert await quest_stage(host, quest_id) == 3
    assert not await quantity(guest, JOURNAL)
    assert not (await row(world))["flags"].get(f"{JOURNAL}.discovered")
    assert await ledger_rows(world.pool, host, "quest") == prior_events
    assert published_payloads(session.room) == published
    if route == "sage":
        assert (await row(world))["patron_gifts"][VEYTHAR_INSIGHT] == before["patron_gifts"][VEYTHAR_INSIGHT]
    if route != "held":
        with world.rolls({20: 20, 4: 1}):
            assert (await call(actor, name, **args))["outcome"] == "discovered"
        assert await quest_stage(host, quest_id) == 4
