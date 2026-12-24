"""Local capture for the Inworld streaming request boundary."""

import base64
import json
from collections.abc import AsyncIterator

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

import tts_prerender


@pytest.fixture
async def inworld_requests(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[tuple[dict, str]]]:
    received: list[tuple[dict, str]] = []

    async def handler(request: web.Request) -> web.StreamResponse:
        received.append((await request.json(), request.headers["Authorization"]))
        response = web.StreamResponse()
        await response.prepare(request)
        encoded = base64.b64encode(b"audio").decode()
        await response.write(json.dumps({"result": {"audioContent": encoded}}).encode() + b"\n")
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post("/tts/v1/voice:stream", handler)
    server = TestServer(app)
    await server.start_server()
    monkeypatch.setattr(tts_prerender, "INWORLD_BASE_URL", str(server.make_url("")).rstrip("/"))
    monkeypatch.setenv("INWORLD_API_KEY", "test-key")
    try:
        yield received
    finally:
        await server.close()
