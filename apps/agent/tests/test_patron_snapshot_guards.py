"""Patron snapshot refusal at the producer and outbound event boundaries."""

import re
from copy import deepcopy
from typing import cast
from unittest.mock import MagicMock

import pytest
from sample_fixtures import make_mock_room
from test_wire_contract import FIXTURE

import event_types as E
from game_events import publish_game_event
from patron_ability_events import snapshot

_SCHEMA = "wire/patron_snapshot.schema.json"
_VALID = {key: value for key, value in FIXTURE["events"]["patron_abilities_updated"].items() if key != "type"}
_MISSING = object()


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ((), []),
        (("player_id",), _MISSING),
        (("player_id",), 42),
        (("player_id",), " \t"),
        (("patron_revision",), _MISSING),
        (("patron_revision",), FIXTURE["malformed_patron_revision"]["patron_revision"]),
        (("patron_revision",), 1.5),
        (("patron_revision",), 2**53),
        (("divine_favor",), _MISSING),
        (("divine_favor",), []),
        (("divine_favor",), None),
        (("divine_favor", "patron"), _MISSING),
        (("divine_favor", "patron"), 1),
        (("divine_favor", "patron"), " "),
        (("divine_favor", "level"), _MISSING),
        (("divine_favor", "level"), -1),
        (("divine_favor", "level"), 0.5),
        (("divine_favor", "max"), _MISSING),
        (("divine_favor", "max"), 0),
        (("divine_favor", "max"), 1.5),
        (("abilities",), _MISSING),
        (("abilities",), {}),
        (("abilities", 0), None),
        (("abilities", 0, "id"), _MISSING),
        (("abilities", 0, "id"), 3),
        (("abilities", 0, "id"), " "),
        (("abilities", 0, "name"), _MISSING),
        (("abilities", 0, "name"), 3),
        (("abilities", 0, "name"), " "),
        (("abilities", 0, "tier"), _MISSING),
        (("abilities", 0, "tier"), FIXTURE["unknown_tier_patron_snapshot"]["abilities"][0]["tier"]),
        (("abilities", 0, "recharge"), _MISSING),
        (("abilities", 0, "status"), _MISSING),
        (("abilities", 0, "status"), "paused"),
        (("abilities", 0, "eligible"), _MISSING),
        (("abilities", 0, "eligible"), 1),
        (("abilities", 0, "available"), _MISSING),
        (("abilities", 0, "available"), 1),
        (("abilities", 0, "spent"), _MISSING),
        (("abilities", 1, "spent"), FIXTURE["malformed_patron_snapshot"]["abilities"][1]["spent"]),
        (("abilities", 0, "reason"), _MISSING),
        (("abilities", 0, "reason"), 3),
        (("abilities", 0, "reason"), " "),
        (("abilities", 0, "state"), _MISSING),
        (("abilities", 0, "state"), "paused"),
    ],
)
async def test_publish_refuses_invalid_snapshot_before_delivery(path: tuple[str | int, ...], value: object) -> None:
    packet = deepcopy(_VALID)
    diagnostic = "/" + "/".join(map(str, path))
    if not path:
        packet = value
    elif path == ("divine_favor",) and value is None:
        packet["divine_favor"] = None
        diagnostic = "/abilities"
    else:
        parent = packet
        for part in path[:-1]:
            parent = parent[part]
        if value is _MISSING:
            del parent[path[-1]]
        else:
            parent[path[-1]] = value
    room, bus = make_mock_room(), MagicMock()
    destination = [_VALID["player_id"]]
    with pytest.raises(ValueError, match=re.escape(f"{_SCHEMA}: {diagnostic}:")):
        await publish_game_event(
            room, E.PATRON_ABILITIES_UPDATED, cast(dict, packet), bus, destination_identities=destination
        )
    room.local_participant.publish_data.assert_not_awaited()
    bus.publish.assert_not_called()


async def test_publish_requires_snapshot_recipient() -> None:
    room, bus = make_mock_room(), MagicMock()
    with pytest.raises(ValueError, match="Patron snapshot must target its player"):
        await publish_game_event(room, E.PATRON_ABILITIES_UPDATED, _VALID, bus, destination_identities=["other"])
    room.local_participant.publish_data.assert_not_awaited()
    bus.publish.assert_not_called()


def test_producer_validates_patronless_snapshot() -> None:
    with pytest.raises(ValueError, match=re.escape(f"{_SCHEMA}: /player_id:")):
        snapshot("", None, 0)


def test_producer_rejects_unbound_favor_above_maximum() -> None:
    with pytest.raises(ValueError, match="level must not exceed max"):
        snapshot("player", {"divine_favor": {"patron": "none", "level": 2, "max": 1}}, 0)
