import asyncio
import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sample_fixtures import make_context

from combat_init import _start_combat_impl
from participant_lifecycle import _setup_party_join
from tests.combat.test_start_combat import SAMPLE_PLAYER, _make_start_combat_mocks


def _recording_room():
    """A room stub whose .on(event) records the decorated handler by event name, so the test can
    invoke the registered participant_connected callback directly (mirrors test_party_join.py)."""
    room = MagicMock()
    handlers: dict = {}

    def _on(event, callback=None):
        if callback is not None:
            handlers[event] = callback
            return callback

        def _register(fn):
            handlers[event] = fn
            return fn

        return _register

    room.on.side_effect = _on
    return room, handlers


def _joiner_row():
    """player_2's players.data row — carries BOTH what the join trigger reads (divine_favor.patron)
    and what combat_init reads (hp / equipment / attributes), so one row drives the whole flow."""
    row = copy.deepcopy(SAMPLE_PLAYER)
    row["player_id"] = "player_2"
    row["name"] = "Bren"
    row["hp"] = {"current": 18, "max": 18}
    row["equipment"] = {
        "main_hand": {
            "id": "battleaxe_common",
            "name": "Battleaxe",
            "damage": "1d8",
            "damage_type": "slashing",
            "properties": [],
        }
    }
    row["divine_favor"] = {"patron": "kaelen", "level": 0, "max": 100}
    return row


def _join_mods(row):
    queries = MagicMock()
    queries.get_player = AsyncMock(return_value=row)
    res_mod = MagicMock()
    res_mod.read_player_resonance = AsyncMock(return_value={"current": 6, "flickering_bonus": 1, "state": "flickering"})
    conc_mod = MagicMock()
    conc_mod.read_player_concentration = AsyncMock(return_value={"spell_id": "spell_y", "elapsed_seconds": 90})
    return queries, res_mod, conc_mod


async def _drain():
    pending = asyncio.all_tasks() - {asyncio.current_task()}
    if pending:
        await asyncio.gather(*pending)


@pytest.mark.asyncio
async def test_second_player_joins_then_both_enter_combat_as_participants():
    ctx = make_context()  # SessionData for player_1, solo party
    ctx.userdata.corruption_level = 4
    row2 = _joiner_row()
    join_queries, res_mod, conc_mod = _join_mods(row2)

    room, handlers = _recording_room()
    _setup_party_join(
        room,
        ctx.userdata,
        queries=join_queries,
        resonance_mod=res_mod,
        concentration_mod=conc_mod,
    )
    with patch("session_hydration.apply_session_favor_decay", new_callable=AsyncMock, return_value=None):
        handlers["participant_connected"](SimpleNamespace(identity="player_2"))
        await _drain()

    assert ctx.userdata.party.member_ids == ["player_1", "player_2"]
    joined = ctx.userdata.party.member("player_2")
    assert joined is not None
    assert joined.resonance.current == 6
    assert joined.concentration.spell_id == "spell_y"
    assert joined.patron_id == "kaelen"  # per-member, from player_2's own row
    assert joined.corruption_level == 4  # co-located with the party's location

    mock_mutations, mock_queries, mock_content = _make_start_combat_mocks()
    mock_queries.get_players_for_update = AsyncMock(return_value={"player_2": row2})
    await _start_combat_impl(
        ctx,
        encounter_id="goblin_patrol",
        encounter_description="A goblin patrol.",
        mutations=mock_mutations,
        queries=mock_queries,
        relationship_queries=mock_queries,
        content=mock_content,
    )

    mock_mutations.save_combat_state.assert_called_once()
    state_dict = mock_mutations.save_combat_state.call_args[0][1]
    players = [p for p in state_dict["participants"] if p["type"] == "player"]
    assert {p["id"] for p in players} == {"player_1", "player_2"}
    assert next(p for p in players if p["id"] == "player_2")["name"] == "Bren"
    mock_queries.get_players_for_update.assert_awaited_once()


@pytest.fixture(autouse=True)
def isolated_patron_ability_entry():
    with (
        patch("session_hydration.hydrate_patron_ability_session", new_callable=AsyncMock),
        patch(
            "db_session_queries.get_session_init_payload",
            new_callable=AsyncMock,
            return_value={"world_state": {}},
        ),
        patch("game_events.publish_game_event", new_callable=AsyncMock),
    ):
        yield
