# proof-family: catalog-seeding
"""Play a row-only region edition through the running release readers."""

import os
import re
from collections import deque
from contextlib import closing
from pathlib import Path

import asyncpg
import httpx
import pytest
from _kismet_fate_fixtures import attack
from acceptance._server import start_server
from acceptance.first_episode_harness import until
from acceptance.region_edition_fixtures import EDITION, QUAY, apply_overlay, assert_release_delta, read_rows
from acceptance.release_pickup_operator import Operator
from acceptance.release_pickup_operator import operator as operator
from acceptance.release_pickup_operator import pickup_database as pickup_database
from acceptance.release_pickup_worker_peer import next_pass, worker
from acceptance.release_session_peer import ReleaseSession, release_session, tool
from acceptance.test_training_catalog_cycle import authenticated_client
from pack_files import scratch_pack

from voices import EMOTION_RATES


async def test_region_lands(
    operator: Operator, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, livekit_server: dict[str, str]
) -> None:
    rows = read_rows()
    content = scratch_pack(tmp_path, monkeypatch)
    monkeypatch.setenv("DATABASE_URL", operator.dsn)
    monkeypatch.setenv("INWORLD_API_KEY", "test-key")
    monkeypatch.setenv("MEDIA_BASE_URL", operator.media_url)
    first = await operator.apply(content, "region-base")
    logs: deque[str] = deque(maxlen=250)
    with closing(start_server(operator.dsn, log_tail=logs)) as server_context:
        server = next(server_context)
        async with (
            authenticated_client(server, "player_region_media") as client,
            worker(operator, tmp_path) as poll,
            release_session(livekit_server, tmp_path, "base", location=QUAY) as (a, old),
        ):
            await poll.receive()
            assert old["release_id"] == first
            before = await client.get("/api/media")
            assert before.status_code == 200, before.text
            assert before.json()["release_id"] == str(first)
            apply_overlay(content, rows)
            second = await operator.apply(content, "region-edition")
            assert second != first
            await assert_release_delta(operator, first, second, rows)

            requests = sum("[GET] /api/media" in line for line in logs)
            after = await client.get("/api/media")
            assert after.status_code == 200, after.text
            assert after.json()["release_id"] == str(second)
            await until(lambda: sum("[GET] /api/media" in line for line in logs) > requests)
            os.kill(int(server["pid"]), 0)
            passes = poll.log.read_text().count("Polling pass complete")
            await next_pass(poll)
            assert poll.log.read_text().count("Polling pass complete") > passes
            assert poll.child.returncode is None

            destination = rows["locations.json"][1]["id"]
            async with release_session(livekit_server, tmp_path, "edition", location=QUAY, record=True) as (b, new):
                assert (new["release_id"], new["init"]["release_id"]) == (second, str(second))
                assert new["session_id"] != old["session_id"]
                await open_way(b, rows, destination)
                manifest = {row["id"]: row for row in after.json()["media"]}
                async with httpx.AsyncClient() as media:
                    for bed in rows["audio_manifest.json"]:
                        source = manifest[bed["id"]]
                        assert source["sha256"] == bed["sha256"]
                        clip = await media.get(source["url"])
                        assert clip.status_code == 200
                        assert clip.content == (EDITION / bed["asset"]).read_bytes()
                entry = await arrival(b, rows["locations.json"][1], 10, manifest)
                refused = await a.request(
                    "live", name="move_player", arguments={"destination_id": destination}, error=True
                )
                assert "No exit" in refused
                pinned = await a.request("observe")
                assert (pinned["release_id"], pinned["location"], pinned["arrivals"]) == (first, QUAY, 0)
                await a.request("end")
                await play_region(b, operator.dsn, new["player_id"], rows, manifest, entry)


async def command(peer: ReleaseSession, name: str, **arguments: object) -> dict:
    return await peer.request("live", name=name, arguments=arguments)


async def move(peer: ReleaseSession, destination: str) -> dict:
    return await tool(peer, "move_player", destination_id=destination)


def quest_step(receipt: dict, quest: dict, index: int) -> dict:
    [step] = [update for update in receipt["quest_updates"] if update["quest_id"] == quest["id"]]
    assert step["new_stage"] == index + 1
    assert step["completed"] is (index + 1 == len(quest["stages"]))
    assert step["narrative_beat"] == quest["stages"][index]["on_complete"]["narrative_beat"]
    return step


async def open_way(peer: ReleaseSession, rows: dict, destination: str) -> None:
    [way] = [edge for edge in rows["locations.json"][0]["exits"].values() if edge["destination"] == destination]
    blocked = await command(peer, "move_player", destination_id=destination)
    assert blocked["blocked"] and blocked["message"] == way["blocked_hint"]
    position = await peer.request("observe")
    assert (position["location"], position["arrivals"]) == (QUAY, 0)
    heard = await peer.request("speak", text=blocked["message"])
    assert way["blocked_hint"] in heard["spoken"]
    assert "not yet" in way["blocked_hint"]
    quest = rows["quests.json"][0]
    start = await tool(peer, "update_quest", quest_id=quest["id"], new_stage_id=0)
    assert start["objective"] == quest["stages"][0]["objective"]
    complete = quest_step(await move(peer, "fixture_path"), quest, 0)
    assert "gate_openings" not in complete
    returned = await move(peer, QUAY)
    assert returned["gate_openings"]["lines"] == [way["open_hint"]]
    heard = await peer.request("speak", text=" ".join(returned["gate_openings"]["lines"]))
    assert way["open_hint"] in heard["spoken"]
    assert "now open" in way["open_hint"]


async def arrival(peer: ReleaseSession, place: dict, hour: int, manifest: dict) -> dict:
    period = "morning" if hour == 10 else "night"
    moved = await peer.request("arrival", destination=place["id"])
    packet = moved["packet"]
    assert (packet["new_location"], packet["time_of_day"]) == (place["id"], period)
    bed = place["ambient_sounds" if hour == 10 else "ambient_sounds_night"]
    assert packet["ambient_sounds"] == bed
    assert manifest[bed]["url"].endswith("/" + manifest[bed]["sha256"] + ".mp3")
    assert moved["result"]["location"]["id"] == place["id"]
    return moved["result"]


async def hear_people(peer: ReleaseSession, rows: dict, place: dict, receipt: dict) -> None:
    present = {npc["id"]: npc for npc in receipt["npcs"]}
    voices = {row["character_id"]: row for row in rows["voice_registry.json"]}
    roster = (await peer.request("observe"))["instructions"]
    for npc in rows["npcs.json"]:
        if place["id"] not in npc["schedule"].values():
            continue
        found = present[npc["id"]]
        assert found["name"] == npc["name"]
        tag = found.get("voice_id")
        assert tag == npc["voice_id"], found
        assert tag in next(line for line in roster.splitlines() if line.startswith("Available characters: ")).split(
            ": ", 1
        )[1].split(", ")
        detail = await tool(peer, "query_info", kind="npc", target_id=found["id"])
        assert detail["name"] == npc["name"]
        assert detail["current_location"] == {"id": place["id"], "name": place["name"]}
        [line] = npc["knowledge"]["free"]
        assert line in detail["knowledge"]
        tagged = f'[{tag}, neutral]: "{line}"'
        heard = await peer.request("speak", text=tagged)
        voice = voices[tag]
        rate = EMOTION_RATES["neutral"] + voice["rate_offset"]
        provider = voice["inworld_voice"]
        assert heard["constructs"] == [[provider, rate, "inworld-tts-2", provider, rate]]
        assert heard["spoken"] == [line]
        assert "".join(heard["fragments"]) == tagged


async def fight(peer: ReleaseSession, instructions: str, template: dict) -> dict:
    [encounter] = re.findall(r'encounter_id="([^"]+)"', instructions)
    assert encounter == template["id"], instructions
    entry = await command(peer, "enter_mode", mode="combat", encounter_id=encounter)
    assert entry["encounter_name"] == template["name"]
    [enemy] = [actor for actor in entry["participants"] if actor["type"] == "enemy"]
    [player] = [actor for actor in entry["participants"] if actor["type"] == "player"]
    assert enemy["id"] == template["enemies"][0]["id"]
    assert enemy["creature_id"] == template["enemies"][0]["creature_id"]
    assert (await peer.request("observe"))["agent"] == "CombatAgent"
    continued = False
    for _ in range(3):
        await command(peer, "declare_phase", declarations=[attack(player["id"], enemy["id"], "Spear")])
        for _ in range(4):
            result = await command(peer, "resolve_phase")
            if result.get("outcome") == "victory":
                assert continued
                assert (await peer.request("observe"))["agent"] == "ExplorationAgent"
                return result
            continued = True
            if result.get("beat") == "declaration":
                break
    pytest.fail(f"{encounter} did not settle in victory: {result}")


async def gather(peer: ReleaseSession, node: dict) -> None:
    [before] = await peer.request("nodes", current=True)
    result = await peer.request("gather", face=18)
    [after] = await peer.request("nodes", current=True)
    assert result["outcome"] == "success"
    assert result["node_revealed"] == before["id"] == after["id"] == node["id"]
    assert node["resource_type"] in result["materials"] and result["inventory_updated"]
    assert after["discovered"] and after["quantity"] == before["quantity"] - 1


async def check_scene(dsn: str, player: str, scene: dict, events: list[dict]) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        ids = [row["id"] for row in events]
        occurrences = await conn.fetch(
            "SELECT event_id FROM public.event_occurrences WHERE player_id=$1 AND event_id=ANY($2::text[])",
            player,
            ids,
        )
        assert sorted(row["event_id"] for row in occurrences) == sorted(ids)
        state = await conn.fetchrow(
            "SELECT outcome, closed FROM public.scene_state WHERE player_id=$1 AND scene_id=$2", player, scene["id"]
        )
        assert state is not None and tuple(state) == ("finished", True)
    finally:
        await conn.close()


async def play_region(peer: ReleaseSession, dsn: str, player: str, rows: dict, manifest: dict, entry: dict) -> None:
    _, lantern, tide, brass, watch, breakwater = rows["locations.json"]
    quest = rows["quests.json"][1]
    first, second, third = rows["encounter_templates.json"]
    [scene] = rows["scenes.json"]

    assert "gate_openings" not in entry
    await hear_people(peer, rows, lantern, entry)
    started = await tool(peer, "update_quest", quest_id=quest["id"], new_stage_id=0)
    assert started["objective"] == quest["stages"][0]["objective"]
    await tool(peer, "transact", item_id="spear_common", delta=0, action="equip")
    quest_step(await fight(peer, await peer.request("warm"), first), quest, 0)
    queried = await command(peer, "query_info", kind="npc", target_id=quest["giver"])
    assert queried["current_location"]["id"] == lantern["id"]

    await hear_people(peer, rows, tide, await arrival(peer, tide, 10, manifest))
    await gather(peer, rows["gathering_nodes.json"][0])
    await hear_people(peer, rows, brass, await arrival(peer, brass, 10, manifest))
    quest_step(await fight(peer, await peer.request("warm"), second), quest, 1)

    room = await arrival(peer, watch, 10, manifest)
    await hear_people(peer, rows, watch, room)
    [cue] = room["authored_events"]["cues"]
    assert cue["description"] == scene["instructions"]
    outcome = await fight(peer, cue["description"], third)
    [aftermath] = outcome["authored_events"]["cues"]
    assert aftermath["description"] == scene["aftermath"]
    room = await arrival(peer, breakwater, 10, manifest)
    await hear_people(peer, rows, breakwater, room)
    quest_step(room, quest, 2)

    assert await peer.request("hour", hour=20) == "night"
    for place in (lantern, tide, brass, watch, breakwater):
        room = await arrival(peer, place, 20, manifest)
        assert all(
            cue["description"] != scene["instructions"] for cue in room.get("authored_events", {}).get("cues", ())
        )
    await check_scene(dsn, player, scene, rows["events.json"])
