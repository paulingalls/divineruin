import json
from dataclasses import asdict

import pytest
from combat.test_choir_encounter import start_choir
from sample_fixtures import make_db_mod

import choir_scene
from combat_action_availability import available_actions

# The authored Choir encounter owns reentry and silence suppression.
pytestmark = pytest.mark.pack_acceptance


@pytest.mark.asyncio
async def test_reentry_discards_old_silence_exposure_without_extending_suppression(mock_combat_agent_factory):
    ctx, _, mutations, queries = await start_choir()
    state = ctx.userdata.combat_state
    source = state.get_participant("choir_zone")
    assert source is not None
    source.choir_silence_exposed = True
    source.choir_suppression = {"active": False, "expires_round": 3}
    retained = {
        "source_id": choir_scene.key(state.location_id),
        "location_id": state.location_id,
        "status": "dormant",
        "owner": asdict(source),
        "phase": "search",
        "round": 4,
        "party_aggressors": {},
    }
    queries.get_player.return_value = {"flags": {choir_scene.key(state.location_id): json.dumps(retained)}}
    retained = await choir_scene.load(ctx.userdata, queries=queries)
    await choir_scene.start(
        ctx.userdata, state, retained, mutations=mutations, queries=queries, db_mod=make_db_mod()[0]
    )
    restored = state.get_participant("choir_zone")
    assert restored is not None
    assert not restored.choir_silence_exposed
    assert restored.choir_suppression == {"active": False, "expires_round": 3}
    assert available_actions(restored)
