"""Replay agent packets through the mobile data channel."""

import asyncio
import json
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from acceptance.quest_decision_walk import command, decision_walk
from aethos_clock_fixture import dial_instant

import event_types as E
from attribute_increase_events import publish_snapshots

MOBILE = Path(__file__).resolve().parents[4] / "apps/mobile"


async def replay_mobile_packets(test_name: str, variable: str, packets: list[dict]) -> None:
    assert packets
    process = await asyncio.create_subprocess_exec(
        "bun",
        "test",
        "./src/__tests__/use-game-events.panel.test.ts",
        "--test-name-pattern",
        test_name,
        cwd=MOBILE,
        env={**os.environ, variable: json.dumps(packets)},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await process.communicate()
    assert process.returncode == 0, output.decode()


async def replay_quest_marker(*cases: dict) -> None:
    await replay_mobile_packets("quest marker packets", "DATA_CHANNEL_QUEST_MARKERS", list(cases))


async def enter_emris_stage(
    harness: SimpleNamespace, set_clock: Callable[[datetime], None], hour: int, minute: int, room: str
) -> None:
    arc = await decision_walk(harness)
    await publish_snapshots(arc.sd, [arc.player])
    initial = arc.events[-1]
    start = len(arc.events)
    set_clock(dial_instant(hour, day=2, minute=minute))
    receipt = await command(arc, 7, "keep_artifact")
    assert not receipt.is_error, receipt.output
    (update,) = [event for event in arc.events[start:] if event["type"] == E.QUEST_UPDATED]
    await replay_quest_marker(marker_case(arc.player, arc.quest, [initial, update], "stage_5_return", room))
    assert update["target_location_id"] == room
    assert update["members"][arc.player]["target_location_id"] == room


async def refresh_emris_marker(harness: SimpleNamespace, set_clock: Callable[[datetime], None]) -> None:
    arc = await decision_walk(harness)
    set_clock(dial_instant(10, day=2))
    receipt = await command(arc, 7, "keep_artifact")
    assert not receipt.is_error, receipt.output
    query = "SELECT * FROM player_quests WHERE player_id=$1 AND quest_id=$2"
    before = await arc.pool.fetchrow(query, arc.player, arc.quest)
    assert before is not None
    assert json.loads(before["data"]) == {
        "quest_name": "The Greyvale Anomaly",
        "status": "active",
        "stage_id": "stage_5_return",
        "completed_stages": [
            "stage_1_investigate",
            "stage_2_gather_intel",
            "stage_3_first_contact",
            "stage_4_the_ruins",
            "stage_ruins_fight",
            "stage_inner_chamber_artifact",
            "stage_artifact_choice",
        ],
        "decisions": {"artifact_choice": "keep_artifact"},
    }
    cases = []
    for hour, minute, room in [(10, 0, "accord_dockside"), (23, 30, "emris_study")]:
        set_clock(dial_instant(hour, day=2, minute=minute))
        await publish_snapshots(arc.sd, [arc.player])
        cases.append(marker_case(arc.player, arc.quest, [arc.events[-1]], "stage_5_return", room))
    assert await arc.pool.fetchrow(query, arc.player, arc.quest) == before
    await replay_quest_marker(*cases)


def marker_case(player: str, quest: str, packets: list[dict], stage: str, room: str | None) -> dict:
    return {"player": player, "quest": quest, "packets": packets, "stage": stage, "room": room}
