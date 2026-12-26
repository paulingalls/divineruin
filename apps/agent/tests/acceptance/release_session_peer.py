"""Drive independent DM jobs through the first-episode acceptance harness."""

import asyncio
import json
import logging
import os
import signal
import sys
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

AGENT = Path(__file__).resolve().parents[2]


class ReleaseSession:
    def __init__(self, child: asyncio.subprocess.Process, log: Path) -> None:
        self.child = child
        self.log = log
        self.expected_exit = 0

    async def kill(self) -> None:
        self.child.kill()
        assert await asyncio.wait_for(self.child.wait(), 10) == -signal.SIGKILL
        self.expected_exit = -signal.SIGKILL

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
    record: bool = False,
    heartbeat: float | None = None,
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
            json.dumps(
                {
                    "location": location,
                    "preserve": preserve,
                    "player_id": player_id,
                    "record": record,
                    "heartbeat": heartbeat,
                }
            ),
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
        assert child.returncode == peer.expected_exit, log.read_text()


async def serve(
    server: dict[str, str],
    folder: Path,
    *,
    location: str,
    preserve: bool,
    player_id: str | None,
    record: bool,
    heartbeat: float | None,
) -> None:
    from _kismet_fate_fixtures import game_tools
    from acceptance.first_episode_harness import Episode, episode, prepare_persisted_player, until
    from acceptance.recording_synthesis import recording_synthesis
    from acceptance.test_leave_summary import join_end, send
    from aethos_clock_fixture import dial_instant

    import aethos_clock
    import db
    import db_mutations
    import event_types as events
    from check_tools import check
    from db_content_queries import get_gathering_nodes_at_location
    from dice import scripted_rolls
    from exploration_agent import ExplorationAgent
    from hollowed_hallucinations import HallucinationSelections
    from merchant_agent import MerchantAgent
    from production_preflight import load_catalogs
    from speech_delivery import deliver_speech
    from warm_layer import gather_warm_layer

    protocol = sys.stdout
    sys.stdout = sys.stderr

    def reply(payload: Any) -> None:
        print(json.dumps(payload), file=protocol, flush=True)

    async def prepare(player_id: str) -> None:
        await load_catalogs("agent")
        await prepare_persisted_player(player_id, location=location, companion="fixture_rook")
        await db_mutations.add_inventory_item(player_id, "spear_common", 1, tainted=False)

    hour = day = 10
    controls = ExitStack()
    if heartbeat is not None:
        controls.enter_context(patch("session_lifetime.HEARTBEAT_SECONDS", heartbeat))
    controls.enter_context(patch("aethos_clock.now", side_effect=lambda: dial_instant(hour, day=day)))
    tts = None
    recording = recording_synthesis() if record else None
    if recording is not None:
        *_, tts, observe = recording
        controls.enter_context(patch.object(ExplorationAgent, "tts_node", observe))
        controls.enter_context(scripted_rolls({20: 8, 4: 4, 6: 6, 8: 8, 10: 10, 12: 12}))

    async def speak(run: Episode, text: str) -> dict:
        assert recording is not None
        constructs, spoken, fragments, *_ = recording
        await until(lambda: run.session.current_speech is None)
        constructs.clear()
        spoken.clear()
        fragments.clear()
        cue = f"Record this reply {uuid4().hex}"
        run.model.render = lambda chat: text if any(cue in (msg.text_content or "") for msg in chat.messages()) else ""
        run.model.fragment_narration = True
        try:
            assert await deliver_speech(
                run.session,
                cue,
                logging.getLogger(__name__),
                "Recorded reply",
                tool_choice="none",
                require_playout=True,
            )
            return {"constructs": constructs, "spoken": spoken, "fragments": fragments}
        finally:
            run.model.render = None
            run.model.fragment_narration = False

    try:
        async with episode(
            server,
            folder,
            prepare=prepare if player_id is None else None,
            player_id=player_id,
            preserve=preserve,
            initial_agent="ExplorationAgent",
            tts_factory=tts,
        ) as run:
            await until(lambda: bool(run.packets(events.SESSION_INIT)))
            sd = run.session.userdata

            async def stored_release() -> int | None:
                pool = await db.get_pool()
                return await pool.fetchval(
                    "SELECT content_release_start_id FROM sessions WHERE session_id=$1", sd.session_id
                )

            registered = game_tools(sd, *run.session.current_agent.tools)
            trade = game_tools(sd, agent=MerchantAgent())
            reply(
                {
                    "player_id": run.player_id,
                    "session_id": sd.session_id,
                    "release_id": await stored_release(),
                    "init": run.packets(events.SESSION_INIT)[-1],
                }
            )
            while line := await asyncio.to_thread(sys.stdin.readline):
                action, args = json.loads(line)
                if action == "tool":
                    reply(await registered(args["name"], **args["arguments"]))
                elif action == "live":
                    in_combat = sd.in_combat
                    initializations = len(run.packets(events.SESSION_INIT))
                    result = await run.command(args["name"], args["arguments"], error=args.get("error", False))
                    if in_combat and not sd.in_combat:
                        await until(
                            lambda initializations=initializations: (
                                len(run.packets(events.SESSION_INIT)) > initializations
                            )
                        )
                    reply(result)
                elif action == "arrival":
                    prior = len(run.packets(events.LOCATION_CHANGED))
                    result = await registered("move_player", destination_id=args["destination"])
                    await until(lambda prior=prior: len(run.packets(events.LOCATION_CHANGED)) > prior)
                    reply({"result": result, "packet": run.packets(events.LOCATION_CHANGED)[-1]})
                elif action == "observe":
                    reply(
                        {
                            "release_id": await stored_release(),
                            "location": sd.location_id,
                            "arrivals": len(run.packets(events.LOCATION_CHANGED)),
                            "agent": type(run.session.current_agent).__name__,
                            "instructions": run.session.current_agent.instructions,
                        }
                    )
                elif action == "speak":
                    reply(await speak(run, args["text"]))
                elif action == "hour":
                    hour = args["hour"]
                    reply(aethos_clock.period(aethos_clock.now()))
                elif action == "trade":
                    reply(await trade(args["name"], **args["arguments"]))
                elif action == "warm":
                    warm = await gather_warm_layer(
                        sd, sd.primary_player_id, run.session.current_agent, HallucinationSelections()
                    )
                    assert warm is not None
                    reply(warm.text)
                elif action == "day":
                    day = args["day"]
                    reply(day)
                elif action == "nodes":
                    reply(await get_gathering_nodes_at_location(sd.location_id if args.get("current") else location))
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
                        reply(await stored_release())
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
        controls.close()
        await db.close_all()


if __name__ == "__main__":
    sys.path[:0] = [str(AGENT), str(AGENT / "tests")]
    from _paid_tests import finish_paid_calls, install_paid_call_guard

    install_paid_call_guard()
    asyncio.run(serve(json.loads(sys.argv[1]), Path(sys.argv[2]), **json.loads(sys.argv[3])))
    assert not finish_paid_calls()
