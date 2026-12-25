import pytest
from acceptance._encounter_registry_helpers import replace_family, replace_place_callback
from acceptance.gnasher_harness import GnasherHarness
from livekit.agents.llm import ToolError

import aethos_clock
import architect_scene
import choir_scene
import db_content_queries
import db_queries
import still_scene
from encounter_places import AtPlace, FamilyPlaces
from movement_tools import move_player
from tool_support import location_for_period

pytestmark = pytest.mark.pack_acceptance

MARKET = "accord_market_square"
INFIRMARY = "accord_guild_infirmary"

FAMILY_FACTS = {"architect": architect_scene.facts, "choir": choir_scene.facts, "still": still_scene.facts}


@pytest.mark.parametrize(
    "location_id, family",
    [
        ("ashmark_architect_works", "architect"),
        ("ashmark_lost_voices", "choir"),
        ("ashmark_still", "still"),
    ],
)
async def test_location_receipt_uses_registered_family_facts(reset_db_pool, monkeypatch, location_id, family):
    async def registered_facts(session, **deps):
        assert deps["location_id"] == location_id
        facts = await FAMILY_FACTS[family](session, **deps)
        assert facts is not None
        return {**facts, "registered_probe": location_id}

    async def unowned_facts(session, **deps):
        pytest.fail(f"Off-site family facts called at {deps['location_id']}")

    walk = GnasherHarness()
    try:
        await walk.prepare((5,), companion=None, location="accord_guild_hall")
        for key in FAMILY_FACTS:
            replace_place_callback(
                monkeypatch, key, "location_facts", registered_facts if key == family else unowned_facts
            )
        scene = await walk.command("enter_location", {"location_id": location_id})

        location = await db_content_queries.get_location(location_id)
        assert location is not None
        location = location_for_period(location, aethos_clock.period(aethos_clock.now()))
        expected = await FAMILY_FACTS[family](
            walk.sd, queries=db_queries, content=db_content_queries, location_id=location_id, location=location
        )
        assert expected is not None
        assert scene[family] == {**expected, "registered_probe": location_id}
        assert all(scene[key] is None for key in FAMILY_FACTS if key != family)
    finally:
        await walk.close()


async def test_moves_dispatch_entry_to_destination_and_guard_to_source(reset_db_pool, monkeypatch):
    hall = "accord_guild_hall"
    flag = "market_entry_probe"
    permitted = False

    def guard(players, destination):
        assert {player["location_id"] for player in players.values()} == {MARKET}
        if not permitted:
            raise ToolError("The market gate is closed.")

    async def entry(
        session, previous_location_id, destination_id, destination_location, member_ids, *, mutations, queries, conn
    ):
        assert destination_id == MARKET
        await mutations.set_player_flag(session.primary_player_id, flag, previous_location_id, conn=conn)

    walk = GnasherHarness()
    try:
        await walk.prepare((5,), companion=None, location=MARKET, tools=(move_player,))
        replace_family(
            monkeypatch,
            "architect",
            places=FamilyPlaces(
                entry=AtPlace(entry, ids=(MARKET,)),
                departure_guard=AtPlace(guard, ids=(MARKET,)),
            ),
        )
        refusal = await walk.command("move_player", {"destination_id": hall}, error=True)
        assert "The market gate is closed." in refusal
        permitted = True
        for destination in (hall, INFIRMARY, hall, MARKET):
            assert (await walk.command("move_player", {"destination_id": destination}))["moved"]
            assert walk.sd.location_id == destination
        player = await db_queries.get_player(walk.players[0])
        assert player is not None and player["flags"][flag] == hall
    finally:
        await walk.close()
