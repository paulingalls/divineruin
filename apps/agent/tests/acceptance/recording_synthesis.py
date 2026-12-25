from unittest.mock import patch

from acceptance.first_episode_harness import prepare_persisted_player
from acceptance.multiplayer_voice.test_guest_leaves import ToneTTS

from base_agent import _make_tts
from exploration_agent import ExplorationAgent
from production_preflight import load_catalogs
from prompt_world import cleared_prompt_world
from voices import VOICES


def recording_synthesis():
    constructs: list[tuple[str, float, str, str, float]] = []
    spoken: list[str] = []
    fragments: list[str] = []
    tts_node = ExplorationAgent.tts_node

    class RecordingTone(ToneTTS):
        def synthesize(self, text, **kwargs):
            spoken.append(text)
            return super().synthesize(text, **kwargs)

    def make_tts(*, voice: str, speaking_rate: float) -> ToneTTS:
        actual = _make_tts(voice=voice, speaking_rate=speaking_rate)
        constructs.append((voice, speaking_rate, actual.model, actual._opts.voice, actual._opts.speaking_rate))
        return RecordingTone()

    async def observe_tts_input(agent, chunks, settings):
        async def observed():
            async for chunk in chunks:
                fragments.append(chunk)
                yield chunk

        async for frame in tts_node(agent, observed(), settings):
            yield frame

    return constructs, spoken, fragments, make_tts, observe_tts_input


async def prepare_cold_player(player_id: str, *, location: str, companion: str) -> None:
    """Create the player with the seeded catalogs, then leave the live job to load them itself."""
    with cleared_prompt_world(), patch.dict(VOICES, clear=True):
        await load_catalogs("agent")
        await prepare_persisted_player(player_id, location=location, companion=companion)
