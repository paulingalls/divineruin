"""Authored deeds through registered tools and caller-owned transactions."""

import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest
from acceptance._capstone_helpers import _d20
from acceptance.mawling_harness import MawlingHarness
from livekit.agents import Agent, AgentSession
from livekit.agents.llm import ToolError
from pack_files import party_companion, wilds_location

import db
from _gods_content import load_gods
from activate_tools import activate
from check_tools import check
from unbound_autonomy import load_unbound

GIFT = "veythar_lorekeepers_insight"


@pytest.fixture
def mock_combat_agent_factory():
    yield


@pytest.fixture
async def walk(dev_db_pool):
    h = MawlingHarness()
    with (
        patch("combat_agent.CombatAgent._enter", new_callable=AsyncMock),
        patch("exploration_agent.ExplorationAgent._enter", new_callable=AsyncMock),
    ):
        try:
            await h.prepare((3, 3), companion=party_companion(), location=wilds_location())
            yield h
        finally:
            await h.close()


async def rows(h, conn=None):
    if conn is None:
        async with h.pool.acquire() as reader:
            return await rows(h, reader)
    return [json.loads(await conn.fetchval("SELECT data FROM players WHERE player_id=$1", p)) for p in h.players]


async def journals(h, expected, conn=None):
    for kind in {k for journal in expected for k in journal}:
        assert kind in load_unbound()[0] or any(
            a["action"] == kind for g in load_gods() for c in ("positive", "negative") for a in g["favor_actions"][c]
        ), kind
    assert [r.get("patron_deeds", {}) for r in await rows(h, conn)] == expected


async def checks(h, guest=True):
    await h.session.aclose()
    h.session = AgentSession(llm=h.model, userdata=h.sd)
    await h.session.start(Agent(instructions="Execute the command.", tools=[check, activate]))
    if guest:
        h.players.reverse()
    assert (h.sd.primary_player_id != h.players[0]) is guest


async def roll(h, skill, face=20, *, error=False):
    with patch("check_resolution.dice_roll", return_value=_d20(face)):
        return await h.command(
            "check",
            {
                "roll": {
                    "kind": "skill",
                    "synergy_context": "none",
                    "skill": skill,
                    "difficulty": "hard",
                    "context_description": "Recall lore or pass unseen",
                    "hearing_only": False,
                }
            },
            error=error,
        )


async def patch_player(h, **data):
    await h.pool.execute("UPDATE players SET data=data || $2::jsonb WHERE player_id=$1", h.players[0], json.dumps(data))


async def advancement(h, conn=None):
    return await (conn or h.pool).fetch(
        "SELECT * FROM skill_advancement WHERE player_id=ANY($1) ORDER BY player_id, skill_id", h.players
    )


async def offer(h):
    await patch_player(h, divine_favor={"patron": "veythar"})
    failed = await roll(h, "history", 1)
    assert failed["outcome"] == "failure" and GIFT in failed["reroll_offer"]
    await journals(h, [{}, {}])


@asynccontextmanager
async def abort_after(inspect):
    transaction = db.transaction
    reached = []

    @asynccontextmanager
    async def injected():
        async with transaction() as conn:
            yield conn
            await inspect(conn)
            reached.append(True)
            raise ToolError("deed rollback probe")

    with patch.object(db, "transaction", injected):
        yield
    assert reached == [True]


async def check_rollback(walk, producer):
    h = walk
    await checks(h)
    h.sd.companion = None
    if producer == "gift":
        await offer(h)
    if producer != "stealth":
        await patch_player(h, conditions=[{"type": "inspired", "duration": 2, "source": "ally"}])
    before = await rows(h)
    skill_rows = await advancement(h)
    expected = {"succeeded_alone": "pending"}
    if producer != "athletics":
        expected["successful_stealth" if producer == "stealth" else "discovered_lore"] = "pending"

    async def inspect(conn):
        await journals(h, [expected, {}], conn)
        current = await rows(h, conn)
        assert current[1] == before[1]
        if producer == "stealth":
            assert current[0]["flags"]["concealed"] is True
        else:
            assert current[0]["conditions"] == []
        advanced = await advancement(h, conn)
        if producer == "gift":
            assert current[0]["patron_gifts"][GIFT] == {"spent": True, "pending": None}
            assert advanced == skill_rows
        else:
            old_count = next(
                (r["use_counter"] for r in skill_rows if r["player_id"] == h.players[0] and r["skill_id"] == producer),
                0,
            )
            assert (
                next(r["use_counter"] for r in advanced if r["player_id"] == h.players[0] and r["skill_id"] == producer)
                == old_count + 1
            )

    async def invoke(error=False):
        with patch("condition_bonus.dice_roll", return_value=_d20(1)):
            if producer == "gift":
                with patch("check_resolution.dice_roll", return_value=_d20(20)):
                    return await h.command("activate", {"id": GIFT}, error=error)
            return await roll(h, producer, error=error)

    h.sd.room.local_participant.publish_data.reset_mock()
    async with abort_after(inspect):
        result = await invoke(error=True)
    assert "deed rollback probe" in result
    assert await rows(h) == before
    assert await advancement(h) == skill_rows
    h.sd.room.local_participant.publish_data.assert_not_called()
    assert (await invoke())["outcome"] == "success"
    await journals(h, [expected, {}])
    async with h.pool.acquire() as conn:
        await inspect(conn)
