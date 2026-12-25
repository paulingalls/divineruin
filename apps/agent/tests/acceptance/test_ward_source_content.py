# proof-family: magic
"""An archetype added to a pack can raise its own ward through the registered tool."""

import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from acceptance.combat_harness_helpers import mock_combat_agent_factory as mock_combat_agent_factory
from acceptance.gnasher_harness import GnasherHarness
from acceptance.test_creature_catalog import seed_content
from catalog_fixtures import install_session_catalogs, install_test_catalogs
from db_reset import reset_db_globals
from livekit.agents import Agent, AgentSession
from pack_files import edit_plain_words, scratch_pack
from sample_fixtures import make_mock_room, published_payloads

import db
import db_queries
import event_types as E
from activate_tools import activate
from db_mutations_veil_ward import read_active_ward
from movement_tools import move_player
from production_preflight import load_catalogs
from session_data import SessionData
from session_hydration import hydrate_session_state
from veil_ward import WardScope

RAISE_WARD = {"id": "veil_ward"}
ROUNDS_SOURCE = "scratch_warder"
TIME_SOURCE = "scratch_timewarder"
Rolls = Callable[[Mapping[int, int | Sequence[int]]], AbstractContextManager[None]]


@pytest.fixture(autouse=True)
def default_unwarded_scope() -> None:
    """Use the real location read from the test-owned seeded database."""


def author_wards(pack: Path) -> None:
    archetype_path = pack / "archetypes.json"
    archetypes = json.loads(archetype_path.read_text())
    paladin = next(row for row in archetypes if row["id"] == "paladin")
    for identity, duration in (
        (ROUNDS_SOURCE, {"kind": "rounds", "rounds": 2}),
        (TIME_SOURCE, {"kind": "real_time", "seconds": 37}),
    ):
        ward = {"min_level": 6, "focus": 2, "stamina": 1, "duration": duration}
        if identity == ROUNDS_SOURCE:
            ward["terrain_focus"] = {"city": 1}
        else:
            ward["natural_terrain_only"] = True
        archetypes.append(
            paladin
            | {
                "id": identity,
                "name": identity.replace("_", " ").title(),
                "veil_ward": ward,
            }
        )
    archetype_path.write_text(json.dumps(archetypes))
    edit_plain_words(pack, "scratch", "timewarder", "warder")

    ability_path = pack / "archetype_abilities.json"
    abilities = json.loads(ability_path.read_text())
    flame = next(row for row in abilities if row["id"] == "paladin_sacred_flame")
    abilities.append(flame | {"id": f"{ROUNDS_SOURCE}_sacred_flame", "archetype_id": ROUNDS_SOURCE})
    ability_path.write_text(json.dumps(abilities))

    god_path = pack / "gods.json"
    gods = json.loads(god_path.read_text())
    for god in gods:
        matrix = god["layer_4_synergy_matrix"]
        matrix[ROUNDS_SOURCE] = matrix[TIME_SOURCE] = matrix["paladin"]
    god_path.write_text(json.dumps(gods))


async def select_class(walk: GnasherHarness, archetype: str, level: int) -> None:
    await walk.pool.execute(
        "UPDATE players SET data = data || $2::jsonb WHERE player_id = $1",
        walk.players[0],
        json.dumps({"class": archetype, "level": level}),
    )


def ward_events(walk: GnasherHarness) -> list[dict]:
    return [packet for packet in published_payloads(walk.sd.room) if packet["type"] == E.VEIL_WARD_CHANGED]


async def test_seeded_archetypes_raise_wards_with_authored_costs_and_clocks(
    fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rolls: Rolls
) -> None:
    with monkeypatch.context() as config:
        author_wards(scratch_pack(tmp_path, config))
        config.setenv("SEED_PRODUCTION", "0")
        config.setenv("DATABASE_URL", fresh_migrated_db)
        config.setenv("CONTENT_CACHE_PREFIX", f"ward-pack:{uuid4()}:")
        await reset_db_globals()
        walk = GnasherHarness()
        try:
            await seed_content.main()
            await load_catalogs("agent")
            await walk.prepare(levels=(5,), companion=None, location="fixture_quay", tools=(activate, move_player))
            await check_encounter_ward(walk, rolls)
            await check_location_ward(walk)
        finally:
            await walk.close()
            await db.close_all()
            config.undo()
            install_session_catalogs()
            install_test_catalogs()


async def check_encounter_ward(walk: GnasherHarness, rolls: Rolls) -> None:
    player_id = walk.players[0]
    await select_class(walk, ROUNDS_SOURCE, 5)
    before = await db_queries.get_player(player_id)
    assert before is not None
    assert "requires level 6" in await walk.command("activate", RAISE_WARD, error=True)
    assert await db_queries.get_player(player_id) == before
    assert walk.sd.location_ward is None and not ward_events(walk)
    assert await read_active_ward(WardScope.location(walk.sd.location_id)) is None

    await select_class(walk, ROUNDS_SOURCE, 6)
    with rolls({20: 10}):
        await walk.command("enter_mode", {"mode": "combat", "encounter_id": walk.encounter_id})
    receipt = await walk.command("activate", RAISE_WARD)
    assert receipt == {
        "active": True,
        "source": ROUNDS_SOURCE,
        "scope": "encounter",
        "deducted": {"focus": 1, "stamina": 1},
    }
    paid = await db_queries.get_player(player_id)
    assert paid is not None
    assert paid["focus"]["current"] == before["focus"]["current"] - 1
    assert paid["stamina"]["current"] == before["stamina"]["current"] - 1
    assert (await walk.reload()).veil_ward == {"source": ROUNDS_SOURCE, "rounds_remaining": 2}
    assert ward_events(walk)[-1]["source"] == ROUNDS_SOURCE
    with rolls({20: 2}):
        for remaining in (1, None):
            await walk.command(
                "declare_phase", {"declarations": [{"reshape": [], "kind": "defend", "actor_id": player_id}]}
            )
            await walk.drain()
            expected = None if remaining is None else {"source": ROUNDS_SOURCE, "rounds_remaining": remaining}
            assert (await walk.reload()).veil_ward == expected
            assert ward_events(walk)[-1]["active"] is (remaining is not None)
    await walk.command("end_combat", {"outcome": "fled"})
    assert walk.sd.combat_state is None


async def check_location_ward(walk: GnasherHarness) -> None:
    player_id = walk.players[0]
    city_scope = WardScope.location(walk.sd.location_id)
    for archetype, level, message in (
        ("druid", 8, "requires level 9"),
        ("artificer", 6, "The artificer archetype cannot raise a Veil Ward at will."),
    ):
        await select_class(walk, archetype, level)
        before = await db_queries.get_player(player_id)
        assert before is not None
        assert message in await walk.command("activate", RAISE_WARD, error=True)
        assert await db_queries.get_player(player_id) == before
        assert await read_active_ward(city_scope) is None

    await select_class(walk, TIME_SOURCE, 6)
    assert "requires natural terrain" in await walk.command("activate", RAISE_WARD, error=True)
    assert await read_active_ward(city_scope) is None
    assert (await walk.command("move_player", {"destination_id": "fixture_road"}))["moved"]
    scope = WardScope.location(walk.sd.location_id)

    start = datetime.now(UTC)
    receipt = await walk.command("activate", RAISE_WARD)
    finish = datetime.now(UTC)
    ward = await read_active_ward(scope)
    assert ward is not None
    assert receipt["source"] == ward["source"] == ward_events(walk)[-1]["source"] == TIME_SOURCE
    assert start + timedelta(seconds=37) <= ward["expires_at"] <= finish + timedelta(seconds=37)
    assert walk.sd.location_ward == ward
    assert receipt["deducted"] == {"focus": 2, "stamina": 1}
    paid = await db_queries.get_player(player_id)
    assert paid is not None

    await walk.session.aclose()
    resumed = SessionData(player_id=player_id, location_id=scope.id, room=make_mock_room())
    await hydrate_session_state(resumed, paid)
    assert resumed.location_ward == ward
    walk.sd = resumed

    walk.session = AgentSession(llm=walk.model, max_tool_steps=5, userdata=resumed)
    await walk.session.start(Agent(instructions="Execute the command.", tools=[activate]))
    assert "already active" in await walk.command("activate", RAISE_WARD, error=True)
    after = await db_queries.get_player(player_id)
    assert after is not None
    assert (after["focus"], after["stamina"]) == (paid["focus"], paid["stamina"])
    assert await walk.command("activate", {"id": "veil_ward_dismiss"}) == {"active": False}
    assert await read_active_ward(scope) is None
    assert resumed.location_ward is None
