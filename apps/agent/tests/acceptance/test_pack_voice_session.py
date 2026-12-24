"""Seeded dialogue through the DM session and its real voice constructor."""

import asyncio
import json
from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest
from acceptance._livekit_client import wait_for_audio_track
from acceptance.first_episode_harness import episode, prepare_persisted_player, until
from acceptance.multiplayer_voice.test_guest_leaves import ToneTTS
from acceptance.test_creature_catalog import seed_content
from db_reset import reset_db_globals
from livekit import rtc
from pack_files import edit_plain_words, scratch_pack

import db
import prompt_world
from base_agent import _make_tts
from exploration_agent import ExplorationAgent
from voices import DEFAULT_VOICE, EMOTION_RATES, VOICES

SPEAKER = "CONTENT_AUTHORED_SPEAKER_WITH_A_TAG_LONGER_THAN_THE_OLD_REGISTRY_BOUND"


@pytest.fixture
def stub_companion_hydrate_io():
    yield


async def test_seeded_speaker_is_advertised_and_heard(
    livekit_server: dict[str, str], fresh_migrated_db: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = scratch_pack(tmp_path, monkeypatch)
    provider = "PackSpeaker"
    offset = 0.12
    voices_path = pack / "voice_registry.json"
    rows = json.loads(voices_path.read_text())
    rows.append(
        {
            **rows[0],
            "character_id": SPEAKER,
            "voice_id": SPEAKER,
            "name": "Pack Speaker",
            "inworld_voice": provider,
            "rate_offset": offset,
            "prompt_order": len(rows),
        }
    )
    voices_path.write_text(json.dumps(rows))
    npcs_path = pack / "npcs.json"
    npcs = json.loads(npcs_path.read_text())
    npcs.append(
        {
            **npcs[0],
            "id": "pack_speaker",
            "effect_shorthand": "pack_speaker",
            "name": "Pack Speaker",
            "voice_id": SPEAKER,
        }
    )
    npcs_path.write_text(json.dumps(npcs))
    edit_plain_words(pack, "pack", "speaker")

    monkeypatch.setenv("INWORLD_API_KEY", "test-key")
    monkeypatch.setenv("DATABASE_URL", fresh_migrated_db)
    await reset_db_globals()
    role_keys = {row["voice_id"] for row in json.loads((pack / "role_archetypes.json").read_text())}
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

    try:
        await seed_content.main()
        with (
            prompt_world.cleared_prompt_world(),
            patch.dict(VOICES, clear=True),
            patch.object(ExplorationAgent, "tts_node", observe_tts_input),
        ):
            assert not VOICES
            async with episode(
                livekit_server,
                tmp_path,
                prepare=partial(prepare_persisted_player, location="fixture_quay", companion="fixture_rook"),
                initial_agent="ExplorationAgent",
                tts_factory=make_tts,
                fragment_narration=True,
            ) as run:
                current = run.session.current_agent
                assert isinstance(current, ExplorationAgent)
                expected = [
                    row["character_id"]
                    for row in sorted(rows, key=lambda row: (row["prompt_order"], row["character_id"]))
                    if row["character_id"] != DEFAULT_VOICE and row["character_id"] not in role_keys
                ]
                assert SPEAKER in VOICES
                assert "FIXTURE_KITE" in expected
                roster_line = "Available characters: " + ", ".join(expected)
                for prompt in (current.instructions, current.static_prompt(run.session.userdata)):
                    assert isinstance(prompt, str)
                    assert [line for line in prompt.splitlines() if line.startswith("Available characters: ")] == [
                        roster_line
                    ]

                await until(lambda: run.session.current_speech is None)
                track = await wait_for_audio_track(run.player, identity="episode-agent")
                text = "You hear the rain coming."
                tagged = f'[{SPEAKER}, neutral]: "{text}"'
                run.model.render = lambda _: tagged
                constructs.clear()
                spoken.clear()
                fragments.clear()
                async with asyncio.timeout(10):
                    stream = rtc.AudioStream(track)
                    try:
                        speech = run.session.generate_reply(allow_interruptions=False)
                        async for event in stream:
                            if any(event.frame.data):
                                break
                        await speech.wait_for_playout()
                    finally:
                        await stream.aclose()
                rate = EMOTION_RATES["neutral"] + offset
                assert constructs == [(provider, rate, "inworld-tts-2", provider, rate)]
                assert spoken == [text]
                assert "".join(fragments) == tagged
                assert len(fragments[0]) < 58 and len("".join(fragments[:59])) >= 59
                assert "]" not in "".join(fragments[:59])
    finally:
        await db.close_all()
