"""Generate and serve companion idle audio clips from a pre-rendered pool."""

import asyncio
import json
import logging
import os
import uuid

import db
from activity_templates import get_companion_context
from llm_config import AUDIO_DIR, MODEL, audio_url_for, extract_llm_text
from llm_config import client as _client
from tts_prerender import synthesize_to_file, tts_session
from voices import get_voice_config
from world_schema import validate_world_row

logger = logging.getLogger("divineruin.companion_idle")


async def generate_idle_pool(companion_id: str, count: int = 5) -> list[dict]:
    """Batch generate idle chatter lines with TTS audio.

    Returns list of {id, text, audio_url} dicts.
    """
    system_msg = (
        "You write short idle chatter lines for a fantasy RPG companion character. "
        "Each line is 10-25 words. Atmospheric, in-character, present tense. "
        "Mix observations, small actions, and quiet remarks. No dialogue tags."
    )

    response = await _client.messages.create(
        model=MODEL,
        max_tokens=300,
        system=system_msg,
        messages=[
            {
                "role": "user",
                "content": (
                    f"Write exactly {count} short idle chatter lines for companion '{companion_id}'. "
                    "One line per entry, no numbering."
                ),
            }
        ],
    )

    text = extract_llm_text(response)
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    lines = lines[:count]

    logger.info(
        "Idle pool generated: %d lines, %d input tokens, %d output tokens",
        len(lines),
        response.usage.input_tokens,
        response.usage.output_tokens,
    )

    voice = get_voice_config(get_companion_context(companion_id)["voice_id"])

    # Prepare clip metadata upfront
    clips = []
    for line_text in lines:
        clip_id = f"idle_{uuid.uuid4().hex[:12]}"
        clips.append((clip_id, line_text))

    # Synthesize all clips concurrently with a shared HTTP session
    async with tts_session(speaking_rate=voice.speaking_rate) as synth:

        async def _synth_one(clip_id: str, text: str) -> str | None:
            audio_path = os.path.join(AUDIO_DIR, f"{clip_id}.mp3")
            try:
                await synthesize_to_file(text, voice.voice, audio_path, synthesize=synth)
                return audio_url_for(f"{clip_id}.mp3")
            except Exception:
                logger.warning("Failed to synthesize idle clip %s", clip_id)
                return None

        audio_urls = await asyncio.gather(*(_synth_one(cid, text) for cid, text in clips))

    results = []
    rows = []
    for (clip_id, text), url in zip(clips, audio_urls, strict=True):
        data = {
            "type": "idle_clip",
            "companion_id": companion_id,
            "text": text,
            "audio_url": url,
            "heard": False,
        }
        validate_world_row("async_activity", "async_activities", clip_id, data)
        rows.append((clip_id, "system", json.dumps(data)))
        results.append({"id": clip_id, **{key: value for key, value in data.items() if key != "type"}})

    pool = await db.get_pool()
    await pool.executemany(
        "INSERT INTO async_activities (id, player_id, data) VALUES ($1, $2, $3::jsonb)",
        rows,
    )

    return results


async def get_idle_clip(companion_id: str, player_id: str) -> dict | None:
    """Return an unheard idle clip for this companion/player combo.

    Falls back to text-only if no audio clips exist.
    """
    pool = await db.get_pool()

    # Look for an unheard clip
    row = await pool.fetchrow(
        """
        SELECT id, data FROM async_activities
        WHERE data->>'type' = 'idle_clip'
          AND data->>'companion_id' = $1
          AND (data->>'heard')::boolean = false
        ORDER BY random()
        LIMIT 1
        """,
        companion_id,
    )

    if row is None:
        return None

    clip_data = json.loads(row["data"])
    validate_world_row("async_activity", "async_activities", row["id"], clip_data)

    # Mark as heard
    await pool.execute(
        "UPDATE async_activities SET data = jsonb_set(data, '{heard}', 'true'::jsonb) WHERE id = $1",
        row["id"],
    )

    return {
        "id": row["id"],
        "text": clip_data["text"],
        "audio_url": clip_data["audio_url"],
        "companion_id": companion_id,
    }
