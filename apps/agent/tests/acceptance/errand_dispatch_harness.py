"""Drive errand tools and the authenticated REST endpoint."""

from typing import Any

import httpx
from _kismet_fate_fixtures import game_tools
from acceptance._server import mint_server_jwt
from sample_fixtures import make_context

from dispatch_agent import DispatchAgent

ERRAND = "companion_errand"


def authorization(player_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {mint_server_jwt(player_id=player_id)}"}


def errand_params(companion_id: str, kind: str, destination: str) -> dict[str, str]:
    return {"companion_id": companion_id, "errand_type": kind, "destination": destination}


async def dispatch_http(server: dict[str, str], player_id: str, params: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient(base_url=server["base_url"], timeout=10) as client:
        return await client.post(
            "/api/activities",
            headers=authorization(player_id),
            json={"type": ERRAND, "parameters": params},
        )


async def dispatch_voice(player_id: str, params: dict[str, str]) -> dict[str, Any]:
    session = make_context(player_id, location_id="fixture_training_yard").userdata
    call = game_tools(session, agent=DispatchAgent())
    with session._bind_authenticated_actor(player_id, 1, lambda *_: None):
        return await call("begin_activity", activity={"kind": ERRAND, **params})


async def resolve_voice(player_id: str, activity_id: str) -> dict[str, Any]:
    session = make_context(player_id, location_id="fixture_training_yard").userdata
    call = game_tools(session, agent=DispatchAgent())
    with session._bind_authenticated_actor(player_id, 1, lambda *_: None):
        return await call("resolve_activity", kind=ERRAND, id=activity_id)
