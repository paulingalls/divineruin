import types
from unittest.mock import AsyncMock, Mock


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
    m.get_ability_variant = Mock(return_value=types.SimpleNamespace(id="v1", mentor_id=mentor_id, ability_id="a1"))
    return m


def _disposition(value):
    m = Mock()
    m.resolve_disposition = AsyncMock(return_value=value)
    return m
