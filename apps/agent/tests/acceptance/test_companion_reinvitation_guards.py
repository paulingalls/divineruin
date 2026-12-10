"""A failed invitation leaves the durable ask available for retry."""

from contextlib import asynccontextmanager
from functools import partial
from unittest.mock import patch

import pytest
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.test_companion_reinvitation import HALL, move, snapshot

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
        hall = await move(run, HALL)
        await run.command("select", hall["companion_reinvitation"]["action"])
        hall = await run.command("enter_location", {"location_id": HALL})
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
