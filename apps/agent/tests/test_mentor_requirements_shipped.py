import json
import types
from unittest.mock import AsyncMock, Mock

import pytest
from pack_files import pack_file

import mentor_requirements as mr

# Certifies Hessa's authored Drathian variant skill gate.
pytestmark = pytest.mark.pack_acceptance

_CONTENT = pack_file("")


def _queries(**overrides):
    """db_queries seam with permissive defaults; override per test."""
    m = Mock()
    m.get_player = AsyncMock(return_value={"gold": 1000})
    m.get_player_quest = AsyncMock(return_value=None)
    for key, value in overrides.items():
        setattr(m, key, value)
    return m


def _content(npc):
    m = Mock()
    m.get_npc = AsyncMock(return_value=npc)
    return m


def _variants(mentor_id="mentor_x"):
    m = Mock()
    m.get_mentor_variant = Mock(return_value=types.SimpleNamespace(id="v1", mentor_id=mentor_id, ability_id="a1"))
    return m


def _disposition(value):
    m = Mock()
    m.resolve_disposition = AsyncMock(return_value=value)
    return m


async def _check_real_drathian(player):
    """Run the aggregate against the live Drathian Hessa binding in npcs.json,
    which gates on Athletics: Trained."""
    npcs = json.loads((_CONTENT / "npcs.json").read_text())
    drathian = next(n for n in npcs if n["id"] == "mentor_drathian_warleader")
    return await mr.check_mentor_requirements(
        "p1",
        "mentor_drathian_warleader",
        "v1",
        queries_mod=_queries(get_player=AsyncMock(return_value=player)),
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
