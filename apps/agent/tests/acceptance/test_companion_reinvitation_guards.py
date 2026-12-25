"""A failed invitation leaves the durable ask available for retry."""

import json
from contextlib import asynccontextmanager
from functools import partial
from unittest.mock import patch

import pytest
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.test_companion_reinvitation import HALL, move, snapshot

import aethos_clock
import db
import event_types as E

# Exercises the authored reinvitation choice and prompt.
pytestmark = [pytest.mark.asyncio, pytest.mark.pack_acceptance]


@pytest.fixture
def stub_companion_hydrate_io():
    yield


async def test_invitation_write_failure_rolls_back(livekit_server, reset_db_pool, tmp_path):
    async with episode(
        livekit_server,
        tmp_path,
        prepare=partial(prepare_persisted_player, beat=3, archetype="spy"),
        initial_agent="OnboardingAgent",
    ) as run:
        refused = await run.command("advance_onboarding_beat", {"companion_choice": "hard"})
        companion_id = refused["companion_refusal"]["companion_id"]
        pool = await db.get_pool()
        torin = "guildmaster_torin"
        day = aethos_clock.world_clock().real_day
        insert = "INSERT INTO npc_dispositions (npc_id, player_id, data, updated_at) VALUES ($1, $2, $3, $4)"
        await pool.execute(
            insert, torin, run.player_id, json.dumps({"disposition": "trusted"}), aethos_clock.now() - 14 * day
        )
        hall = await move(run, HALL)
        assert next(row["disposition"] for row in hall["npcs"] if row["id"] == torin) == "friendly"
        torin_reply = await run.command("query_info", {"kind": "npc", "target_id": torin})
        assert torin_reply["disposition"] == "friendly"
        assert torin_reply["reinvitation_action"] == hall["companion_reinvitation"]["action"]
        await run.command("select", hall["companion_reinvitation"]["action"])

        args = {"kind": "npc", "target_id": companion_id}
        hall = await run.command("enter_location", {"location_id": HALL})
        assert next(row["disposition"] for row in hall["npcs"] if row["id"] == companion_id) == "friendly"
        assert (await run.command("query_info", args))["disposition"] == "friendly"

        await pool.execute(
            insert, companion_id, run.player_id, json.dumps({"disposition": "hostile"}), aethos_clock.now() - 200 * day
        )
        hall = await run.command("enter_location", {"location_id": HALL})
        assert next(row["disposition"] for row in hall["npcs"] if row["id"] == companion_id) == "hostile"
        assert (await run.command("query_info", args))["disposition"] == "hostile"
        background = run.session.userdata.background
        assert background is not None
        await background.refresh_companion_context()
        assert "Sable (independent traveler) — hostile" in str(run.session.current_agent.instructions)
        invite = hall["companion_reinvitation"]["action"]
        before = await snapshot(run, companion_id)

        from companion_relationship_queries import hydrate_assigned_companion_state

        async def fail_after_hydration(*args, **kwargs):
            await hydrate_assigned_companion_state(*args, **kwargs)
            raise RuntimeError("invitation hydration failed")

        transaction = db.transaction

        @asynccontextmanager
        async def fail_at_commit():
            async with transaction() as conn:
                yield conn
                raise RuntimeError("invitation commit failed")

        for seam, replacement in (
            ("hydrate_assigned_companion_state", fail_after_hydration),
            ("db.transaction", fail_at_commit),
        ):
            with patch("companion_reinvitation." + seam, new=replacement):
                assert (await run.turn("select", **invite)).is_error
            assert await snapshot(run, companion_id) == before
            assert "## Companion — Sable" not in str(run.session.current_agent.instructions)
        assert (await run.command("select", invite))["joined"]
        await until(lambda: len(run.packets(E.SESSION_INIT)) > before[4])
        assert run.packets(E.SESSION_INIT)[-1]["companion"]["id"] == companion_id
