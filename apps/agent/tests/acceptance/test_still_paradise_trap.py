# proof-family: combat
import json
import os
from collections.abc import AsyncIterator
from unittest.mock import patch
from uuid import uuid4

import pytest
from acceptance._encounter_registry_helpers import replace_place_callback
from acceptance.gnasher_harness import GnasherHarness
from acceptance.seeds import seed_known_spells
from acceptance.test_still_anchors import declare, destroy, enter, search_round, spell, strike
from acceptance.test_still_anchors import mock_combat_agent_factory as mock_combat_agent_factory
from livekit.agents import Agent, AgentSession
from sample_fixtures import published_payloads

import db
import db_activity_queries
import db_content_queries
import db_mutations
import db_mutations_conditions
import db_queries
import encounter_registry
import event_types as E
import still_scene
from activate_tools import activate
from caster_state import ConcentrationState, ResonanceTrack
from check_resolution import D20Roll
from fate_tool_boundary import wrap_tool
from mode_tools import enter_mode
from movement_tools import move_player
from party_state import PartyMember
from query_tools import query_info
from scene_tools import enter_location
from session_data import SessionData
from travel_tools import travel

pytestmark = pytest.mark.pack_acceptance


@pytest.fixture
async def paradise(reset_db_pool) -> AsyncIterator[tuple[GnasherHarness, str, str]]:
    walk = GnasherHarness()
    origin, zone = (f"still_test_{uuid4().hex}" for _ in range(2))
    pool = await db.get_pool()
    try:
        await walk.prepare((18, 18), companion=None, location=origin)
        for location, other, tags, navigation in (
            (origin, zone, [], "known_trail"),
            (zone, origin, ["still"], "established_road"),
        ):
            data = dict(
                id=location,
                name=location,
                tags=tags,
                terrain="grassland",
                region="ashmark",
                region_type="wilderness",
                navigation=navigation,
                exits={"east": {"destination": other}},
            )
            await walk.pool.execute(
                """
                INSERT INTO locations (id, data)
                SELECT $1, data || $2::jsonb FROM locations WHERE id = 'greyvale_south_road'
                """,
                location,
                json.dumps(data),
            )
        for index, pid in enumerate(walk.players):
            row = await player_row(pid)
            row.update(name=("Rowan", "Iona")[index], location_id=origin, saving_throw_proficiencies=[])
            row["attributes"]["wisdom"] = (12, 10)[index]
            await walk.pool.execute("UPDATE players SET data=$2::jsonb WHERE player_id=$1", pid, json.dumps(row))
        await exploration(walk)
        yield walk, origin, zone
    finally:
        try:
            await walk.close()
        finally:
            await pool.execute("DELETE FROM locations WHERE id = ANY($1)", [origin, zone])
            if os.environ.get("REDIS_URL"):
                await (await db.get_redis()).delete(f"location:{origin}", f"location:{zone}")


async def exploration(walk):
    await walk.session.aclose()
    rows = [await player_row(pid) for pid in walk.players]
    walk.sd = SessionData(player_id=walk.players[0], location_id=rows[0]["location_id"], room=walk.sd.room)
    for pid in walk.players[1:]:
        walk.sd.party.members.append(PartyMember(pid, ResonanceTrack(), ConcentrationState()))
    walk.session = AgentSession(llm=walk.model, max_tool_steps=5, userdata=walk.sd)
    await walk.session.start(
        Agent(
            instructions="Execute the command.",
            tools=[wrap_tool(tool) for tool in (enter_mode, query_info, enter_location, move_player, travel, activate)],
        )
    )


async def command(walk, verb, destination, *, actor=None):
    args = {"destination_id": destination}
    if verb == "travel":
        args.update(mode="compressed", hours=1)
    walk.model.commands.append((verb, args))
    with walk.sd._bind_authenticated_actor(actor or walk.players[0], 1, lambda *_: None):
        await walk.session.run(user_input="Execute the next command.")
    result = list(walk.model.receipts.values())[-1]
    assert result.name == verb
    return result.output if result.is_error else json.loads(result.output)


async def player_row(player_id) -> dict:
    player = await db_queries.get_player(player_id)
    assert player is not None
    return player


async def row_snapshot(walk):
    return [(await player_row(pid), await db_activity_queries.get_player_map_progress(pid)) for pid in walk.players]


async def arrive(walk, verb, zone, *, held=False):
    with patch.object(D20Roll, "roll", lambda self, _rng=None: self.evaluate(17 if self.dc == 18 else 20)):
        result = await command(walk, verb, zone)
        assert ("fate_offer" in result) is held
        if held:
            kept = await walk.command("query_info", {"kind": "inventory"})
            return kept["settled_fate"]
        return result


@pytest.mark.parametrize(
    "verb, navigation",
    [
        ("move_player", "established_road"),
        ("travel", "established_road"),
        ("travel", "known_trail"),
    ],
)
async def test_arrival_saves_and_party_departure(paradise, verb, navigation, monkeypatch) -> None:
    walk, origin, zone = paradise
    if navigation != "established_road":
        await walk.pool.execute(
            "UPDATE locations SET data=jsonb_set(data,'{navigation}',$2::jsonb) WHERE id=$1",
            zone,
            json.dumps(navigation),
        )
        await walk.pool.execute(
            "UPDATE players SET data=jsonb_set(data,'{divine_favor}',$2::jsonb) WHERE player_id=$1",
            walk.players[0],
            json.dumps({"patron": "kismet", "level": 0, "max": 100, "last_whisper_level": 0}),
        )
    family = next(family for family in encounter_registry.installed_families() if family.key == "still")
    entry = family.places.entry
    guard = family.places.departure_guard
    assert entry is not None and guard is not None

    async def registered_entry(session, previous_id, dest_id, destination, members, **deps):
        assert dest_id == zone
        await entry.callback(session, previous_id, dest_id, destination, members, **deps)

    def registered_guard(players, destination):
        assert {player["location_id"] for player in players.values()} == {zone}
        guard.callback(players, destination)

    replace_place_callback(monkeypatch, "still", "entry", registered_entry)
    replace_place_callback(monkeypatch, "still", "departure_guard", registered_guard)

    if verb == "travel":
        arrival = family.places.arrival
        assert arrival is not None

        async def registered_arrival(session, *, queries, location_id: str, location: dict) -> dict:
            assert location_id == zone
            additions = await arrival.callback(session, queries=queries, location_id=location_id, location=location)
            additions["still"] = {**(additions["still"] or {}), "registered_probe": location_id}
            return additions

        replace_place_callback(monkeypatch, "still", "arrival", registered_arrival)

    result = await arrive(walk, verb, zone, held=navigation == "known_trail")
    if verb == "travel":
        location = await db_content_queries.get_location(zone)
        assert location is not None
        expected = await still_scene.facts(walk.sd, queries=db_queries, location_id=zone, location=location)
        expected = {**(expected or {}), "registered_probe": zone}
        assert result["still"] == expected
        assert list(result)[-1] == "still"
        assert {"architect", "choir"}.isdisjoint(result)
    host, guest = [row for row, _ in await row_snapshot(walk)]
    assert host["location_id"] == guest["location_id"] == zone
    key = f"still_charm:{zone}"
    assert key not in host.get("flags", {})
    assert json.loads(guest.get("flags", {}).get(key, "null")) == dict(
        location_id=zone, kind="paradise_trap", remaining_zone_hours=None
    )
    assert "Iona does not want to leave" in json.dumps(result["still"])
    assert "Rowan" not in json.dumps(result["still"])

    before, events = await row_snapshot(walk), published_payloads(walk.sd.room)
    for speaker in walk.players:
        with patch(
            "travel_tools.check_resolution.resolve_skill_check_dc", side_effect=AssertionError("rolled navigation")
        ):
            refusal = await command(walk, verb, origin, actor=speaker)
        assert "Iona does not want to leave" in refusal
        assert await row_snapshot(walk) == before
        assert published_payloads(walk.sd.room) == events
        assert walk.sd.location_id == zone

    import still_charm

    await db_mutations.set_player_flag(
        walk.players[1],
        f"still_charm:{origin}",
        json.dumps(dict(location_id=origin, kind="final_stillness", remaining_zone_hours=None)),
    )
    async with walk.pool.acquire() as conn, conn.transaction():
        await still_charm.clear([walk.players[1]], zone, conn=conn)
    await exploration(walk)
    result = await arrive(walk, verb, origin, held=navigation == "known_trail")
    assert isinstance(result, dict) and result.get("moved", result.get("arrived"))
    if verb == "travel":
        assert {"architect", "choir", "still"}.isdisjoint(result)
    assert all(row["location_id"] == origin for row, _ in await row_snapshot(walk))


async def test_same_location_move_does_not_repeat_still_save(paradise, rolls) -> None:
    walk, _, zone = paradise
    await walk.pool.execute(
        "UPDATE locations SET data = jsonb_set(data, '{exits,loop}', $2::jsonb) WHERE id = $1",
        zone,
        json.dumps({"destination": zone}),
    )
    with rolls({20: 17}):
        assert (await command(walk, "move_player", zone))["moved"]
    before = [row.get("flags", {}) for row, _ in await row_snapshot(walk)]
    assert f"still_charm:{zone}" in before[1] and f"still_dwell:{zone}" in before[1]

    with rolls({}):
        result = await command(walk, "move_player", zone)
        assert isinstance(result, dict) and result["moved"], result
    assert [row.get("flags", {}) for row, _ in await row_snapshot(walk)] == before


async def test_registered_still_arrival_only_reads_scene(paradise, rolls) -> None:
    walk, _, zone = paradise
    location = await db_content_queries.get_location(zone)
    assert location is not None
    family = next(family for family in encounter_registry.installed_families() if family.key == "still")
    assert family.places.arrival is not None
    before = await row_snapshot(walk)

    with rolls({}):
        result = await family.places.arrival.callback(walk.sd, queries=db_queries, location_id=zone, location=location)
    encounter_id = encounter_registry.scene_template_id("still")
    assert result == {
        "still": {"encounter_id": encounter_id, "entry": f'enter_mode(mode="combat", encounter_id="{encounter_id}")'},
    }
    assert await row_snapshot(walk) == before


async def test_failed_navigation_has_no_arrival_facts(paradise, rolls) -> None:
    walk, origin, zone = paradise
    await walk.pool.execute(
        "UPDATE locations SET data=jsonb_set(data,'{navigation}','\"hollow_corrupted\"') WHERE id=$1",
        zone,
    )
    with rolls({20: [1]}):
        result = await command(walk, "travel", zone)
    assert result["wrong_area"] and result["arrived"] is False
    assert {"architect", "choir", "still"}.isdisjoint(result)
    assert walk.sd.location_id == origin


@pytest.mark.parametrize("return_verb", ["move_player", "travel"])
async def test_combat_projects_the_stored_charm(paradise, return_verb, rolls) -> None:
    walk, origin, zone = paradise
    await arrive(walk, "move_player", zone)
    await exploration(walk)
    await seed_known_spells(walk.pool, walk.players[1], ("arcane_bolt",))
    response, state = await enter(walk)
    owner = state.family_records["still"]["owner_id"]
    host, guest = walk.players
    assert not any(c["type"] == "charmed" for c in state.get_participant(host).conditions)
    assert any(c["type"] == "charmed" and c["source"] == owner for c in state.get_participant(guest).conditions)
    assert response["still"]["charmed_player_ids"] == [guest]
    hud = [p for p in published_payloads(walk.sd.room) if p["type"] == E.COMBAT_UI_UPDATE][-1]
    hud_guest = next(p for p in hud["combatants"] if p["id"] == guest)
    assert {"type": "charmed", "source": owner, "stacks": 1} in hud_guest["conditions"]

    search = response["still"]["search_actions"][0]
    await search_round(walk, search)
    revealed = await walk.reload()
    (anchor,) = revealed.family_records["still"]["revealed_ids"]
    for action in (strike(anchor), spell("arcane_bolt", anchor)):
        assert "Charmed" in await declare(walk, actor_id=guest, error=True, **action)
    assert (await walk.reload()).to_dict() == revealed.to_dict()

    await destroy(walk, anchor)
    for other in revealed.family_records["still"]["anchor_ids"][1:]:
        await search_round(walk, search)
        await destroy(walk, other)
    assert walk.last_result["still"]["charmed_player_ids"] == []
    guest_row = await player_row(guest)
    assert f"still_charm:{zone}" not in guest_row["flags"]
    await exploration(walk)
    assert (await command(walk, "move_player", origin))["moved"]
    with rolls({}):
        result = await command(walk, return_verb, zone)
    assert result["arrived" if return_verb == "travel" else "moved"]
    assert result["still"] is None


@pytest.mark.parametrize(
    "combat, removed",
    [(False, "charmed"), (True, "charmed"), (True, "petrified")],
    ids=["exploration-charm", "combat-charm", "combat-petrified"],
)
async def test_restoration_cleanses_registered_zone_conditions(paradise, rolls, combat, removed) -> None:
    walk, _, zone = paradise
    host, guest = walk.players
    with rolls({20: 16}):
        assert (await command(walk, "move_player", zone))["moved"]
    restoration = "divine_greater_restoration"
    await seed_known_spells(walk.pool, host, (restoration,))
    host_row = await player_row(host)
    host_row.update({"class": "cleric", "level": 20, "focus": {"current": 30, "max": 30}})
    await walk.pool.execute("UPDATE players SET data=$2::jsonb WHERE player_id=$1", host, json.dumps(host_row))
    await db_mutations.set_player_flag(guest, "unrelated", True)
    if removed == "petrified":
        await db_mutations_conditions.save_player_conditions(
            guest, [{"type": "petrified", "stacks": 1, "duration": None}]
        )
    before = await player_row(guest)
    charm_keys = {f"still_charm:{zone}", f"still_dwell:{zone}"}
    assert charm_keys <= before["flags"].keys()
    await exploration(walk)
    if combat:
        await enter(walk)
    host_flags = (await player_row(host))["flags"]
    assert charm_keys <= host_flags.keys()
    if combat:
        await declare(
            walk,
            kind="ability",
            action=restoration,
            targets=[guest],
            argument_type="petrified" if removed == "petrified" else "",
        )
        with rolls({20: 20}):
            packets = await walk.drain()
        receipt = next(packet["cast"] for packet in packets if packet.get("action") == restoration)
    else:
        receipt = await walk.command("activate", {"id": restoration, "target_id": guest})
    assert receipt["condition_removed"] == removed and receipt["target_id"] == guest
    assert f"removes {removed.capitalize()} from Iona" in receipt["narration_cue"]
    after = await player_row(guest)
    kept_charm = removed == "petrified"
    assert after["flags"] == {
        key: value for key, value in before["flags"].items() if kept_charm or key not in charm_keys
    }
    assert (await player_row(host))["flags"] == host_flags
    if not combat:
        await enter(walk)
    active = (await walk.reload()).get_participant(guest).conditions
    assert {condition["type"] for condition in active} == ({"charmed"} if kept_charm else set())
