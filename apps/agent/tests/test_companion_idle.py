from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tts_prerender import tts_session
from voices import get_voice_config


def _mock_anthropic_response(text: str) -> MagicMock:
    mock_content = MagicMock()
    mock_content.type = "text"
    mock_content.text = text
    mock_response = MagicMock()
    mock_response.content = [mock_content]
    mock_response.usage = MagicMock()
    mock_response.usage.input_tokens = 80
    mock_response.usage.output_tokens = 60
    return mock_response


def _patch_client(mock_response):
    mock_create = AsyncMock(return_value=mock_response)
    return patch("companion_idle._client.messages.create", mock_create)


class TestGenerateIdlePool:
    @pytest.mark.asyncio
    async def test_generates_correct_count(self):
        mock_pool = AsyncMock()
        mock_pool.execute = AsyncMock()

        mock_response = _mock_anthropic_response(
            "Kael drums his fingers on the table.\n"
            "A yawn escapes as the fire crackles low.\n"
            "He counts the notches on his blade handle."
        )

        with (
            patch("companion_idle.db.get_pool", AsyncMock(return_value=mock_pool)),
            _patch_client(mock_response),
            patch("companion_idle.synthesize_to_file", AsyncMock()) as synthesize,
            patch("companion_idle.tts_session", wraps=tts_session) as session,
        ):
            from companion_idle import generate_idle_pool

            result = await generate_idle_pool("companion_kael", count=3)

        voice = get_voice_config("COMPANION_KAEL")
        assert [call.args[1] for call in synthesize.await_args_list] == [voice.voice] * 3
        session.assert_called_once_with(speaking_rate=voice.speaking_rate)
        assert len(result) == 3
        for clip in result:
            assert "id" in clip
            assert "text" in clip
            assert clip["companion_id"] == "companion_kael"
