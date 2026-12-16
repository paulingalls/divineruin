import json
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from check_discovery import _check_discover_impl
from check_tools import _check_skill_impl
from conditions import apply_condition
from tools._discover_fixtures import DISCOVER_PLAYER as BASE_PLAYER
from tools._discover_fixtures import _make_discover_mocks, _roll
from tools._helpers import _make_context, _make_mock_room, _skill_mocks

DISCOVER_PLAYER = {**BASE_PLAYER, "divine_favor": {"patron": "valdris", "level": 0, "max": 100}}

FIXTURE = json.loads((Path(__file__).resolve().parents[4] / "packages/shared/fixtures/event_wire.json").read_text())[
    "events"
]


@pytest.fixture(autouse=True)
def skill_transaction_seams(monkeypatch):
    from sample_fixtures import make_db_mod

    database, _ = make_db_mod()
    monkeypatch.setattr("db.transaction", database.transaction)
    monkeypatch.setattr("patron_deeds.record_deed", AsyncMock())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "die", "player", "expected"),
    [
        ("failed", 3, DISCOVER_PLAYER, ["discover_failed"]),
        (
            "no_candidate",
            3,
            {**DISCOVER_PLAYER, "flags": {"secret_door.discovered": True}},
            ["discover_no_candidate"],
        ),
        ("success", 15, DISCOVER_PLAYER, ["discover_success", "discover_reveal_cue"]),
    ],
)
async def test_live_discover_wire_matches_fixture(case, die, player, expected):
    room = _make_mock_room()
    room.isconnected.return_value = True
    ctx = _make_context(location_id="test_location", room=room)
    content, queries, mutations = _make_discover_mocks(player=player)
    with patch("check_resolution.dice_roll", return_value=_roll(die)):
        result = json.loads(
            await _check_discover_impl(
                ctx,
                "perception",
                "bookshelf",
                content=content,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
                mutations=mutations,
            )
        )
    packets = [json.loads(call.args[0]) for call in room.local_participant.publish_data.await_args_list]
    client_packets = [packet for packet in packets if packet["type"] != "hidden_revealed"]
    assert client_packets == [FIXTURE[name] for name in expected]
    if case == "no_candidate":
        packet = client_packets[0]
        assert (packet["roll"], packet["modifier"], packet["total"]) == (3, 6, 9)
        assert "success" not in packet
    if case == "success":
        assert result["outcome"] == "discovered"
        assert [packet["type"] for packet in packets] == ["dice_roll", "play_sound", "hidden_revealed"]
        mutations.set_player_flag.assert_awaited_once()
    else:
        assert result["outcome"] == "not_found"
        mutations.set_player_flag.assert_not_awaited()


@pytest.mark.asyncio
async def test_ordinary_skill_check_roll_keeps_success():
    room = _make_mock_room()
    queries, mutations = _skill_mocks()
    with patch("check_resolution.dice_roll", return_value=_roll(3)):
        await _check_skill_impl(
            _make_context(room=room), "perception", "moderate", "scanning", queries=queries, mutations=mutations
        )
    packet = json.loads(room.local_participant.publish_data.await_args_list[0].args[0])
    assert packet == FIXTURE["ordinary_skill_failure"]
    assert (packet["roll"], packet["modifier"], packet["total"]) == (3, 4, 7)
    assert packet["success"] is False


@pytest.mark.asyncio
async def test_empty_search_keeps_flat_penalty():
    conditions = apply_condition(apply_condition([], "exhausted"), "exhausted")
    player = {**DISCOVER_PLAYER, "conditions": conditions}
    empty_player = {**player, "flags": {"secret_door.discovered": True}}
    packets = []
    for candidate_player in (player, empty_player):
        content, queries, mutations = _make_discover_mocks(player=candidate_player)
        ctx = _make_context(location_id="test_location")
        ctx.userdata.event_bus = MagicMock()
        condition_writes = MagicMock(remove_player_conditions=AsyncMock())
        with patch("check_resolution.dice_roll", return_value=_roll(3)) as dice:
            await _check_discover_impl(
                ctx,
                "perception",
                "bookshelf",
                content=content,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
                mutations=mutations,
                conditions_mutations=condition_writes,
            )
        event = ctx.userdata.event_bus.publish.call_args_list[0].args[0]
        packets.append(event.payload)
        if candidate_player is empty_player:
            assert dice.call_count == 1
            condition_writes.remove_player_conditions.assert_not_awaited()
            mutations.set_player_flag.assert_not_awaited()
    assert packets[0]["total"] - packets[0]["roll"] == packets[1]["total"] - packets[1]["roll"]
    assert packets[1]["total"] - packets[1]["roll"] == 4


@pytest.mark.asyncio
async def test_empty_search_spends_inspired_and_answers_like_a_failed_roll():
    # Human 2026-09-24: an empty search must be indistinguishable from a failed one, so it
    # spends Inspired too and the DM gets the same roll-shaped response.
    inspired = {**DISCOVER_PLAYER, "conditions": apply_condition([], "inspired")}
    empty = {**inspired, "flags": {"secret_door.discovered": True}}
    packets, responses, events = [], [], []
    for player in (inspired, empty):
        content, queries, mutations = _make_discover_mocks(player=player)
        ctx = _make_context(location_id="test_location")
        ctx.userdata.event_bus = MagicMock()
        condition_writes = MagicMock(remove_player_conditions=AsyncMock())
        with (
            patch("condition_bonus.dice_roll", return_value=_roll(1)) as bonus,
            patch("check_resolution.dice_roll", return_value=_roll(3)) as dice,
        ):
            responses.append(
                json.loads(
                    await _check_discover_impl(
                        ctx,
                        "perception",
                        "bookshelf",
                        content=content,
                        queries=queries,
                        quest_queries=queries,
                        relationship_queries=queries,
                        mutations=mutations,
                        conditions_mutations=condition_writes,
                    )
                )
            )
        bonus.assert_called_once()
        dice.assert_called_once()
        assert condition_writes.remove_player_conditions.await_args.args[:2] == ("player_1", ("inspired",))
        mutations.set_player_flag.assert_not_awaited()
        packets.append(ctx.userdata.event_bus.publish.call_args_list[0].args[0].payload)
        events.append(ctx.userdata.recent_events)
    assert packets[0] == packets[1]
    assert events[0] == events[1]
    assert set(responses[0]) == set(responses[1])
    assert responses[1]["outcome"] == "not_found"
    assert responses[1]["dc"] == 13


@pytest.mark.asyncio
async def test_empty_search_uses_blinded_disadvantage():
    player = {
        **DISCOVER_PLAYER,
        "conditions": apply_condition([], "blinded"),
        "flags": {"secret_door.discovered": True},
    }
    content, queries, mutations = _make_discover_mocks(player=player)
    ctx = _make_context(location_id="test_location")
    ctx.userdata.event_bus = MagicMock()
    with patch("check_resolution.dice_roll", side_effect=[_roll(17), _roll(4)]) as dice:
        await _check_discover_impl(
            ctx,
            "perception",
            "bookshelf",
            content=content,
            queries=queries,
            quest_queries=queries,
            relationship_queries=queries,
            mutations=mutations,
        )
    assert dice.call_count == 2
    assert ctx.userdata.event_bus.publish.call_args.args[0].payload["roll"] == 4


@pytest.mark.asyncio
@pytest.mark.parametrize(("die", "context"), [(1, "natural_1"), (20, "natural_20")])
async def test_empty_search_keeps_natural_dramatic_metadata(die, context):
    player = {**DISCOVER_PLAYER, "flags": {"secret_door.discovered": True}}
    content, queries, mutations = _make_discover_mocks(player=player)
    ctx = _make_context(location_id="test_location")
    ctx.userdata.event_bus = MagicMock()
    with patch("check_resolution.dice_roll", return_value=_roll(die)):
        await _check_discover_impl(
            ctx,
            "perception",
            "bookshelf",
            content=content,
            queries=queries,
            quest_queries=queries,
            relationship_queries=queries,
            mutations=mutations,
        )
    packet = ctx.userdata.event_bus.publish.call_args.args[0].payload
    assert packet["dramatic"] is True
    assert packet["context"] == context


@pytest.mark.asyncio
@pytest.mark.parametrize("rollback", [False, True])
async def test_reveal_cue_waits_for_condition_transaction_commit(rollback):
    player = {**DISCOVER_PLAYER, "conditions": apply_condition([], "inspired")}
    content, queries, mutations = _make_discover_mocks(player=player)
    condition_writes = MagicMock(remove_player_conditions=AsyncMock())
    ctx = _make_context(location_id="test_location")
    state = {"flag_written": False, "committed": False}

    async def set_flag(*_args, **_kwargs):
        state["flag_written"] = True

    @asynccontextmanager
    async def transaction():
        yield object()
        if rollback:
            raise RuntimeError("rollback")
        state["committed"] = True

    async def cue(*_args):
        assert state == {"flag_written": True, "committed": True}

    mutations.set_player_flag.side_effect = set_flag
    db_mod = MagicMock(transaction=transaction)
    with (
        patch("condition_bonus.dice_roll", return_value=_roll(1)),
        patch("check_resolution.dice_roll", return_value=_roll(15)),
        patch("check_discovery.publish_action_sound", new_callable=AsyncMock, side_effect=cue) as sound,
    ):
        if rollback:
            with pytest.raises(RuntimeError, match="rollback"):
                await _check_discover_impl(
                    ctx,
                    "perception",
                    "bookshelf",
                    content=content,
                    queries=queries,
                    quest_queries=queries,
                    relationship_queries=queries,
                    mutations=mutations,
                    conditions_mutations=condition_writes,
                    db_mod=db_mod,
                )
            sound.assert_not_awaited()
            assert not ctx.userdata.attempted_discoveries
        else:
            await _check_discover_impl(
                ctx,
                "perception",
                "bookshelf",
                content=content,
                queries=queries,
                quest_queries=queries,
                relationship_queries=queries,
                mutations=mutations,
                conditions_mutations=condition_writes,
                db_mod=db_mod,
            )
            sound.assert_awaited_once()
            assert sound.await_args is not None
            assert sound.await_args.args[1] == "action_discover_reveal"
    condition_writes.remove_player_conditions.assert_awaited_once()
