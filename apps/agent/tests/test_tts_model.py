from unittest.mock import patch

import aiohttp
import pytest
from livekit.plugins import inworld
from tts_http_capture import inworld_requests as inworld_requests

from base_agent import _make_tts
from tts_prerender import inworld_tts


def test_livekit_default_voice_uses_tts2_and_preserves_defaults():
    with patch.dict("os.environ", {"INWORLD_API_KEY": "test-key"}):
        expected = inworld.TTS(speaking_rate=1.0)
        actual = _make_tts(speaking_rate=1.0)

    assert actual.model == "inworld-tts-2"
    assert actual._opts.voice == expected._opts.voice
    assert actual._opts.speaking_rate == 1.0


@pytest.mark.asyncio
async def test_rest_request_uses_tts2_and_preserves_voice_rate_and_format(inworld_requests):
    """A real aiohttp server exercises the vendor NDJSON response contract without inventing it."""
    async with aiohttp.ClientSession() as session:
        audio = await inworld_tts(
            "A test line.",
            "rest-voice",
            speaking_rate=0.87,
            session=session,
        )

    ((body, authorization),) = inworld_requests
    assert audio == b"audio"
    assert authorization == "Basic test-key"
    assert body == {
        "text": "A test line.",
        "voiceId": "rest-voice",
        "modelId": "inworld-tts-2",
        "audioConfig": {
            "audioEncoding": "MP3",
            "sampleRateHertz": 44100,
            "bitrate": 128000,
            "speakingRate": 0.87,
        },
    }
