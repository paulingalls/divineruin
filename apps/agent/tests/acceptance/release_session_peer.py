"""Drive independent DM jobs through the first-episode acceptance harness."""

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch

AGENT = Path(__file__).resolve().parents[2]


class ReleaseSession:
    def __init__(self, child: asyncio.subprocess.Process, log: Path) -> None:
        self.child = child
        self.log = log

    async def receive(self) -> Any:
        assert self.child.stdout is not None
        try:
            response = await asyncio.wait_for(self.child.stdout.readline(), 45)
        except TimeoutError as error:
            raise AssertionError(self.log.read_text()) from error
        assert response, self.log.read_text()
        return json.loads(response)

    async def request(self, action: str, **arguments: Any) -> Any:
        assert self.child.stdin is not None
        self.child.stdin.write(json.dumps([action, arguments]).encode() + b"\n")
        await self.child.stdin.drain()
        return await self.receive()


async def tool(peer: ReleaseSession, name: str, **arguments: object) -> dict:
    return await peer.request("tool", name=name, arguments=arguments)


@asynccontextmanager
async def release_session(
    server: dict[str, str],
    tmp_path: Path,
    label: str,
    *,
    location: str,
    preserve: bool = False,
    player_id: str | None = None,
) -> AsyncIterator[tuple[ReleaseSession, dict]]:
    log = tmp_path / f"session-{label}.log"
    folder = tmp_path / f"session-{label}"
    folder.mkdir()
    with log.open("wb") as stderr:
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            str(Path(__file__).resolve()),
            json.dumps(server),
            str(folder),
            json.dumps({"location": location, "preserve": preserve, "player_id": player_id}),
            env={**os.environ, "AGENT_ENV": "development"},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=stderr,
        )
    peer = ReleaseSession(child, log)
    try:
        yield peer, await peer.receive()
    finally:
        assert child.stdin is not None
        child.stdin.close()
        try:
            await asyncio.wait_for(child.wait(), 20)
        except TimeoutError:
            child.kill()
            await child.wait()
        assert child.returncode == 0, log.read_text()


async def serve(server: dict[str, str], folder: Path, *, location: str, preserve: bool, player_id: str | None) -> None:
    from _kismet_fate_fixtures import game_tools
    from acceptance.first_episode_harness import episode, prepare_persisted_player, until
    from acceptance.test_leave_summary import join_end, send
    from aethos_clock_fixture import dial_instant

    import aethos_clock
    import db
    import db_mutations
    import event_types as events
    from check_tools import check
    from db_content_queries import get_gathering_nodes_at_location
    from dice import scripted_rolls
    from merchant_agent import MerchantAgent
    from production_preflight import load_catalogs
    from warm_prompts import build_warm_layer

    protocol = sys.stdout
    sys.stdout = sys.stderr

    def reply(payload: Any) -> None:
        print(json.dumps(payload), file=protocol, flush=True)

    async def prepare(player_id: str) -> None:
        await load_catalogs("agent")
        await prepare_persisted_player(player_id, location=location, companion="fixture_rook")
        await db_mutations.add_inventory_item(player_id, "spear_common", 1, tainted=False)

    day = 10
    clock = patch("aethos_clock.now", side_effect=lambda: dial_instant(10, day=day))
    clock.start()
    try:
        async with episode(
            server,
            folder,
            prepare=prepare if player_id is None else None,
            player_id=player_id,
            preserve=preserve,
            initial_agent="ExplorationAgent",
        ) as run:
            await until(lambda: bool(run.packets(events.SESSION_INIT)))
            sd = run.session.userdata
            registered = game_tools(sd, *run.session.current_agent.tools)
            trade = game_tools(sd, agent=MerchantAgent())
            reply(
                {
                    "player_id": run.player_id,
                    "session_id": sd.session_id,
                    "release_id": sd.versions.content_release_id,
                    "init": run.packets(events.SESSION_INIT)[-1],
                }
            )
            while line := await asyncio.to_thread(sys.stdin.readline):
                action, args = json.loads(line)
                if action == "tool":
                    reply(await registered(args["name"], **args["arguments"]))
                elif action == "trade":
                    reply(await trade(args["name"], **args["arguments"]))
                elif action == "warm":
                    reply(
                        await build_warm_layer(sd.location_id, run.player_id, aethos_clock.period(aethos_clock.now()))
                    )
                elif action == "day":
                    day = args["day"]
                    reply(day)
                elif action == "nodes":
                    reply(await get_gathering_nodes_at_location(location))
                elif action == "keys":
                    reply(
                        [
                            db.content_cache_key(key)
                            for key in ("locations:all", f"location:{location}", "npc:fixture_guide")
                        ]
                    )
                elif action == "gather":
                    with scripted_rolls({20: args["face"]}):
                        reply(await game_tools(sd, check)("check", roll={"kind": "gather", "category": "any"}))
                elif action in ("reconnect", "reconnect-init"):
                    previous = len(run.packets(events.SESSION_INIT))
                    await run.reconnect()
                    await until(lambda: run.instructed("The player reconnected after a brief drop."))
                    if action == "reconnect-init":
                        await until(lambda previous=previous: len(run.packets(events.SESSION_INIT)) > previous)
                        reply(run.packets(events.SESSION_INIT)[-1])
                    else:
                        reply(sd.versions.content_release_id)
                elif action == "authored-cues":
                    reply([text for _, text in run.speeches if text.startswith("Speak this cue once.")])
                elif action == "guest":
                    _, packets = await run.connect_member(args["player_id"])
                    await until(
                        lambda packets=packets: any(packet["type"] == events.SESSION_INIT for packet, _ in packets)
                    )
                    reply(next(packet for packet, _ in packets if packet["type"] == events.SESSION_INIT))
                elif action == "end":
                    await send(run.player)
                    await until(lambda: sd.session_end_task is not None)
                    await join_end(sd)
                    reply(run.packets(events.SESSION_END))
                    return
                else:
                    raise ValueError(f"Unknown session test action: {action}")
    finally:
        clock.stop()
        await db.close_all()


if __name__ == "__main__":
    sys.path[:0] = [str(AGENT), str(AGENT / "tests")]
    from _paid_tests import finish_paid_calls, install_paid_call_guard

    install_paid_call_guard()
    asyncio.run(serve(json.loads(sys.argv[1]), Path(sys.argv[2]), **json.loads(sys.argv[3])))
    assert not finish_paid_calls()
