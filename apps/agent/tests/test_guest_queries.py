import json
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest
from sample_fixtures import make_context

from query_patron import query_patron
from query_tools import _query_abilities_impl, _query_inventory_impl, _query_npc_impl


def guest_context():
    return make_context(party_member_ids=["player_2"])


async def test_guest_inventory_describes_guest_items():
    ctx = guest_context()
    queries = MagicMock(
        get_player_inventory=AsyncMock(side_effect=lambda pid: [{"id": "sword", "name": f"{pid} sword"}])
    )
    with ctx.userdata._bind_authenticated_actor("player_2", 4, lambda *_: None):
        result = json.loads(await _query_inventory_impl(ctx, queries=queries))
    assert result["items"][0]["name"] == "player_2 sword"
    queries.get_player_inventory.assert_awaited_once_with("player_2")


async def test_guest_abilities_read_guest_class_ownership_spells_and_variant():
    ctx = guest_context()
    queries = MagicMock(get_player=AsyncMock(return_value={"class": "warrior", "level": 8}))
    persistence = MagicMock(
        get_character_abilities=AsyncMock(return_value=[{"ability_id": "warrior_cleaving_blow"}]),
        get_active_variant=AsyncMock(return_value="fixture_wide_swing"),
    )
    library = MagicMock(get_known=AsyncMock(return_value=[]))
    with ctx.userdata._bind_authenticated_actor("player_2", 4, lambda *_: None):
        result = json.loads(
            await _query_abilities_impl(ctx, queries=queries, persistence=persistence, character_spells_mod=library)
        )
    assert any(row.get("active_variant_id") == "fixture_wide_swing" for row in result["abilities"])
    queries.get_player.assert_awaited_once_with("player_2")
    persistence.get_character_abilities.assert_awaited_once_with("player_2")
    library.get_known.assert_awaited_once_with("player_2")
    assert persistence.get_active_variant.await_args.args[0] == "player_2"


async def test_guest_patron_describes_guest_standing():
    ctx = guest_context()
    from _gods_content import load_gods

    queries = MagicMock(
        get_player=AsyncMock(
            side_effect=lambda pid: {
                "class": "warrior",
                "divine_favor": {"patron": "fixture_wickwarden", "level": 24 if pid == "player_2" else 0, "max": 61},
            }
        )
    )
    with ctx.userdata._bind_authenticated_actor("player_2", 4, lambda *_: None):
        result = json.loads(await query_patron(ctx, queries=queries, gods_loader=load_gods))
    assert result["level"] == 24
    queries.get_player.assert_awaited_once_with("player_2")


async def test_guest_npc_disposition_filters_knowledge_for_guest():
    ctx = guest_context()
    queries = MagicMock(
        get_npc_disposition=AsyncMock(
            side_effect=lambda _npc, pid, **_kwargs: "unfriendly" if pid == "player_2" else "trusted"
        )
    )
    content = MagicMock(
        get_npc_move=AsyncMock(return_value=None),
        get_npc=AsyncMock(
            return_value={
                "name": "Keeper",
                "schedule": {},
                "default_disposition": "neutral",
                "knowledge": {
                    "free": ["hello"],
                    "disposition >= trusted": ["hidden"],
                },
            }
        ),
    )
    with ctx.userdata._bind_authenticated_actor("player_2", 4, lambda *_: None):
        result = json.loads(
            await _query_npc_impl(ctx, "keeper", queries=queries, relationship_queries=queries, content=content)
        )
    assert result["disposition"] == "unfriendly"
    assert result["knowledge"] == ["hello"]
    queries.get_npc_disposition.assert_awaited_once_with(
        "keeper", "player_2", conn=None, for_update=False, npc=ANY, instant=ANY
    )


@pytest.fixture(autouse=True)
def resonance_read(monkeypatch):
    monkeypatch.setattr(
        "db_mutations_resonance.read_player_resonance",
        AsyncMock(return_value={"current": 0, "state": "stable", "flickering_bonus": 0}),
    )
