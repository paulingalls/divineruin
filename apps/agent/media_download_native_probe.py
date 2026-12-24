"""Publish pinned session packets to the owned native media journey."""

import argparse
import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).parent / "tests"))

from acceptance._livekit import ensure_livekit_server
from acceptance._livekit_client import aclose_room, connect_room, mint_access_token, wait_for_peer
from acceptance.seeds import seed_player_with_pools
from aethos_clock_fixture import fixed_clock

import db
import db_content_queries
import event_types as E
from db_session_queries import get_session_init_payload
from dice import DiceResult
from dice_roll_payloads import build_narrative_dice_roll_payload
from game_events import publish_game_event
from movement_tools import apply_arrival
from native_transport.lifecycle import run_cancellable
from production_preflight import load_catalogs
from session_data import SessionData
from time_of_day_events import TimeOfDayEvents


async def run(player: str, run_id: str, ready: Path) -> None:
    assert await db.pin_content_release() is not None, "Native media requires a published release"
    await load_catalogs("agent")
    await seed_player_with_pools(await db.get_pool(), player_id=player, location_id="accord_market_square")
    server = ensure_livekit_server()
    room_name = "media-" + run_id

    def issue(identity: str, kind: Literal["agent", "standard"]) -> str:
        return mint_access_token(
            api_key=server.api_key,
            api_secret=server.api_secret,
            room_name=room_name,
            identity=identity,
            participant_kind=kind,
            ttl_s=1800,
        )

    room = await connect_room(server.ws_url, issue("media-publisher", "agent"))
    session = SessionData(player_id=player, location_id="accord_market_square", room=room)
    loop = asyncio.get_running_loop()
    lock = asyncio.Lock()
    with fixed_clock(10):
        clock = TimeOfDayEvents(session)

    async def publish(step: str) -> None:
        async with lock:
            if step == "init":
                await wait_for_peer(room, identity=player, timeout=15)
                with fixed_clock(10):
                    payload = await get_session_init_payload(player, present_member_ids=session.present_member_ids)
                await publish_game_event(room, E.SESSION_INIT, payload, destination_identities=[player])
            elif step == "silence":
                await publish_game_event(room, E.SET_MUSIC_STATE, {"music_state": "silence"}, session.event_bus)
            elif step == "night":
                with fixed_clock(21):
                    await clock.maybe_publish(session.event_bus.drain())
            elif step in ("combat", "combat-hard"):
                await publish_game_event(
                    room,
                    E.COMBAT_STARTED,
                    {
                        "combat_id": "media-probe",
                        "encounter_id": "media-probe",
                        "difficulty": "hard" if step == "combat-hard" else "easy",
                        "initiative_order": [],
                    },
                    session.event_bus,
                )
            elif step == "combat-end":
                await publish_game_event(
                    room,
                    E.COMBAT_ENDED,
                    {"combat_id": "media-probe", "outcome": "fled", "xp_total": 0},
                    session.event_bus,
                )
            elif step == "cues":
                await publish_game_event(
                    room,
                    E.DICE_ROLL,
                    build_narrative_dice_roll_payload(DiceResult(notation="1d20", rolls=[11], dropped=[], total=11)),
                    session.event_bus,
                )
                for cue in ("notification", "weapon_hit"):
                    await publish_game_event(room, E.PLAY_SOUND, {"sound_name": cue}, session.event_bus)
            else:
                await apply_arrival(session, step, await db_content_queries.get_location(step), period="morning")

    class Handler(BaseHTTPRequestHandler):
        def respond(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self.respond(
                200, {"run_id": run_id, "player_id": player, "url": server.ws_url, "token": issue(player, "standard")}
            )

        def do_POST(self) -> None:
            step = parse_qs(urlparse(self.path).query).get("step", [""])[0]
            try:
                asyncio.run_coroutine_threadsafe(publish(step), loop).result(20)
                self.respond(200, {"step": step})
            except Exception as error:
                self.respond(500, {"error": str(error)})

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    try:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        ready.write_text(json.dumps({"port": http.server_port}))
        await asyncio.Future()
    finally:
        await asyncio.to_thread(http.shutdown)
        http.server_close()
        await aclose_room(room)
        await db.close_all()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("player")
    parser.add_argument("run_id")
    parser.add_argument("ready", type=Path)
    args = parser.parse_args()
    try:
        asyncio.run(run_cancellable(lambda: run(args.player, args.run_id, args.ready)))
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    main()
