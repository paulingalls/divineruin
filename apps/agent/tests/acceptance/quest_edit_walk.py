"""Registered quest commands against a scratch reseed pack."""

import importlib
import json
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from acceptance._seed_snapshot import production_mode
from acceptance.greyvale_arc_walk_harness import ArcWalk
from acceptance.quest_decision_walk import command
from pack_files import scratch_pack

QUEST = "fixture_lamp_rounds"
QUAY = "fixture_quay"


@pytest.fixture(name="quest_walk")
def quest_walk_fixture(harness, monkeypatch):
    monkeypatch.setenv("CONTENT_CACHE_PREFIX", f"quest-edit-{uuid4().hex}:")
    arc = harness.run_sync(
        ArcWalk().start(harness, "move_player", stage=None, origin=QUAY, destination=QUAY, quest=QUEST)
    )
    room = cast(MagicMock, arc.sd.room)
    room.local_participant.publish_data.side_effect = lambda raw, **kwargs: arc.events.append(json.loads(raw))

    async def load():
        return await arc.pool.fetchval("SELECT data FROM quests WHERE id=$1", QUEST)

    original = harness.run_sync(load())

    async def cleanup():
        await arc.pool.execute("UPDATE quests SET data=$2::jsonb WHERE id=$1", QUEST, original)
        await arc.pool.execute("DELETE FROM players WHERE player_id=$1", arc.player)

    harness.stack.callback(lambda: harness.run_sync(cleanup()))
    return arc


async def step(arc, index):
    receipt = await command(arc, index)
    assert not receipt.is_error, receipt.output
    return json.loads(receipt.output)


async def reseed() -> None:
    try:
        await importlib.import_module("seed_content").main()
    except SystemExit as error:
        raise AssertionError("Quest reseed failed") from error


@pytest.fixture(name="quest_pack")
def quest_pack_fixture(tmp_path, monkeypatch):
    pack = scratch_pack(tmp_path, monkeypatch)
    production_mode(monkeypatch)
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[4] / "scripts"))
    fixtures = pack / "players.json"
    fixture_rows = json.loads(fixtures.read_text())
    for row in fixture_rows:
        row["player_id"] += "_unseeded"
    fixtures.write_text(json.dumps(fixture_rows))
    return pack / "quests.json"
