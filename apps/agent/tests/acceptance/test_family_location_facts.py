import pytest
from acceptance._encounter_registry_helpers import replace_family
from acceptance.mawling_harness import MawlingHarness

import aethos_clock
import architect_scene
import choir_scene
import db_content_queries
import db_queries
import still_scene
from tool_support import apply_time_conditions

pytestmark = pytest.mark.pack_acceptance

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
        facts = await FAMILY_FACTS[family](session, **deps)
        assert facts is not None
        return {**facts, "registered_probe": location_id}

    walk = MawlingHarness()
    try:
        await walk.prepare((5,), companion=None, location=location_id)
        replace_family(monkeypatch, family, location_facts=registered_facts)
        scene = await walk.command("enter_location", {"location_id": location_id})

        location = await db_content_queries.get_location(location_id)
        assert location is not None
        location = apply_time_conditions(location, aethos_clock.period(aethos_clock.now()))
        for key, facts in FAMILY_FACTS.items():
            expected = await facts(
                walk.sd, queries=db_queries, content=db_content_queries, location_id=location_id, location=location
            )
            if key == family:
                assert expected is not None
                expected = {**expected, "registered_probe": location_id}
            assert scene[key] == expected
    finally:
        await walk.close()
