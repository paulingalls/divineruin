"""Exercise offline LiveKit recognizers with the selected pack's keyterms."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from livekit.agents import utils
from livekit.plugins import deepgram
from pack_files import pack_file

import session_startup
from session_data import SessionData


async def session_keyterms(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names = json.loads(pack_file("prompt_world.json").read_text())["names"]
    expected = [entry["name"] for entry in names if entry["hint"]]
    monkeypatch.setenv("DEEPGRAM_API_KEY", "offline-recognizer-test")
    monkeypatch.setattr(session_startup, "create_gameplay_llm", MagicMock(return_value=None))
    monkeypatch.setattr(session_startup, "_make_tts", MagicMock(return_value=None))
    monkeypatch.setattr(session_startup, "start_session", AsyncMock())
    lifecycle = MagicMock(aclose=AsyncMock())
    monkeypatch.setattr(session_startup, "_setup_party_join", MagicMock(return_value=lifecycle))
    room = MagicMock(remote_participants={})
    userdata = SessionData(player_id="player", location_id="road")

    async with utils.http_context.open():
        session = session_startup._make_agent_session("unused", userdata)
        owner = await session_startup.start_gameplay_session(room, session, None, userdata)
        try:
            solo = session.stt
            participant = owner.transcriber.stt
            assert isinstance(solo, deepgram.STT)
            assert isinstance(participant, deepgram.STT)
            stream = participant.stream()
            try:
                stream_terms = stream._opts.keyterm[:]
            finally:
                await stream.aclose()
            assert solo._opts.model == participant._opts.model == "nova-3"
            assert (solo._opts.keyterm, participant._opts.keyterm, stream_terms) == (expected, expected, expected)
            return list(stream_terms)
        finally:
            await owner.aclose()
            await session.aclose()
