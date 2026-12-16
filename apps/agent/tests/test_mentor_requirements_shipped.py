import json
from unittest.mock import AsyncMock

import pytest
from _mentor_requirements_fixtures import _content, _disposition, _queries, _variants
from pack_files import pack_file

import mentor_requirements as mr

# Certifies Hessa's authored Drathian variant skill gate.
pytestmark = pytest.mark.pack_acceptance

_CONTENT = pack_file("")


async def _check_real_drathian(player):
    """Run the aggregate against the live Drathian Hessa binding in npcs.json,
    which gates on Athletics: Trained."""
    npcs = json.loads((_CONTENT / "npcs.json").read_text())
    drathian = next(n for n in npcs if n["id"] == "mentor_drathian_warleader")
    queries = _queries(get_player=AsyncMock(return_value=player))
    return await mr.check_mentor_requirements(
        "p1",
        "mentor_drathian_warleader",
        "v1",
        queries_mod=queries,
        quest_queries_mod=queries,
        relationship_queries_mod=queries,
        content_mod=_content(drathian),
        variants_mod=_variants("mentor_drathian_warleader"),
        disposition_mod=_disposition("friendly"),
    )


async def test_real_drathian_binding_skill_gate():
    res = await _check_real_drathian({"gold": 1000})
    assert res.met is False
    assert len(res.unmet) == 1
    assert "skill" in res.unmet[0] and "Athletics" in res.unmet[0]


async def test_real_drathian_binding_opens_for_athletics_proficient():
    res = await _check_real_drathian({"gold": 1000, "proficiencies": ["athletics"]})
    assert (res.met, res.unmet) == (True, [])
