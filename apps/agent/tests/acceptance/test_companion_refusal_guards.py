"""Meeting writes and stale sessions share one player transaction."""

from functools import partial
from unittest.mock import patch

import pytest
from acceptance.first_episode_harness import episode, prepare_persisted_player, until

import db_mutations
import db_queries
import db_relationship_queries
import event_types as E

# Exercises the authored onboarding meeting and refusal.
pytestmark = [pytest.mark.asyncio, pytest.mark.pack_acceptance]


@pytest.fixture
def stub_companion_hydrate_io():
    yield


async def test_meeting_write_failure_rolls_back(livekit_server, reset_db_pool, tmp_path):
    async with episode(
        livekit_server, tmp_path, prepare=partial(prepare_persisted_player, beat=3), initial_agent="OnboardingAgent"
    ) as run:
        before = await db_queries.get_player(run.player_id)
        original = db_mutations.set_player_flag

        async def fail_completion(player_id, flag, value, *, conn=None):
            if flag == "onboarding_beat" and value == "complete":
                raise RuntimeError("meeting write failed")
            await original(player_id, flag, value, conn=conn)

        packets = len(run.packets(E.SESSION_INIT))
        with patch.object(db_mutations, "set_player_flag", side_effect=fail_completion):
            receipt = await run.turn("advance_onboarding_beat", companion_choice="soft")
        assert receipt.is_error
        assert await db_queries.get_player(run.player_id) == before
        assert await db_relationship_queries.get_companion_relationship(run.player_id, "companion_lira") is None
        assert run.session.current_agent.__class__.__name__ == "OnboardingAgent"
        assert len(run.packets(E.SESSION_INIT)) == packets
        result = await run.command("advance_onboarding_beat", {"companion_choice": "soft"})
        assert result["onboarding_complete"]


async def test_stale_meeting_cannot_accept_after_refusal(livekit_server, reset_db_pool, tmp_path):
    async with episode(
        livekit_server, tmp_path, prepare=partial(prepare_persisted_player, beat=3), initial_agent="OnboardingAgent"
    ) as first:
        async with episode(
            livekit_server,
            tmp_path,
            player_id=first.player_id,
            room_name=first.player_id + "-other",
            initial_agent="OnboardingAgent",
            preserve=True,
        ) as stale:
            assert stale.session.userdata.onboarding_beat == 3
            packets = len(first.packets(E.SESSION_INIT))
            await first.command("advance_onboarding_beat", {"companion_choice": "hard"})
            await until(lambda: len(first.packets(E.SESSION_INIT)) > packets)
            before = await db_queries.get_player(first.player_id)
            assert before is not None
            for choice in ("soft", "accept"):
                reason = await stale.command("advance_onboarding_beat", {"companion_choice": choice}, error=True)
                assert "companion meeting is no longer at beat 3" in reason
            after = await db_queries.get_player(first.player_id)
            assert after is not None and after["flags"] == before["flags"]
            assert await db_relationship_queries.get_companion_relationship(first.player_id, "companion_lira") is None
