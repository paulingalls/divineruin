"""TTS audio pre-rendering via the Inworld REST API.

Calls the Inworld TTS streaming endpoint directly instead of going through
the LiveKit plugin, so it works outside a LiveKit agent job context
(e.g. from the async_worker process or offline scripts).
"""

import argparse
import asyncio
import base64
import contextlib
import json
import logging
import os
import subprocess
import tempfile
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from functools import partial

import aiohttp

from dialogue_parser import Segment
from prompt_world import prompts
from tts_pauses import chunk_text_with_pauses
from voices import INWORLD_MARKUPS, INWORLD_MODEL, VoiceConfig, apply_markup, get_voice_config, load_voices

logger = logging.getLogger("divineruin.tts_prerender")

INWORLD_BASE_URL = os.environ.get("INWORLD_BASE_URL", "https://api.inworld.ai")
# Inworld on-demand TTS 2 list price, quoted 2026-09-19.
INWORLD_PRICE_PER_MILLION_CHARACTERS = 25
SMOKE_NEUTRAL_TEXT = "The road ahead is clear."
SMOKE_MARKED_TEXT = "The shadows gather at the old gate."

# Type alias for the TTS synthesizer function
SynthesizeFn = Callable[[str, str], Coroutine[None, None, bytes]]


async def inworld_tts(
    text: str,
    voice_id: str,
    *,
    speaking_rate: float = 1.0,
    session: aiohttp.ClientSession | None = None,
) -> bytes:
    """Call the Inworld TTS API and return raw MP3 bytes.

    Pass a shared ``session`` to reuse connections across multiple calls.
    """
    api_key = os.environ.get("INWORLD_API_KEY")
    if not api_key:
        raise RuntimeError("INWORLD_API_KEY not set")
    if not voice_id:
        raise RuntimeError("Empty voice_id for Inworld TTS")

    logger.debug("Inworld TTS request: voice=%s, rate=%.2f", voice_id, speaking_rate)

    payload = {
        "text": text,
        "voiceId": voice_id,
        "modelId": INWORLD_MODEL,
        "audioConfig": {
            "audioEncoding": "MP3",
            "sampleRateHertz": 44100,
            "bitrate": 128000,
            "speakingRate": speaking_rate,
        },
    }

    async def _do_request(s: aiohttp.ClientSession) -> bytes:
        mp3_data = bytearray()
        async with s.post(
            f"{INWORLD_BASE_URL}/tts/v1/voice:stream",
            headers={
                "Authorization": f"Basic {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=aiohttp.ClientTimeout(total=120, connect=10),
        ) as resp:
            if resp.status != 200:
                resp_text = await resp.text()
                raise RuntimeError(f"Inworld TTS failed ({resp.status}): {resp_text}")
            async for raw_line in resp.content:
                line = raw_line.strip()
                if not line:
                    continue
                data = json.loads(line)
                if error := data.get("error"):
                    raise RuntimeError(f"Inworld TTS error: {error.get('message', error)}")
                if (result := data.get("result")) and (audio := result.get("audioContent")):
                    mp3_data.extend(base64.b64decode(audio))
        if not mp3_data:
            raise RuntimeError("Inworld TTS returned no audio data")
        return bytes(mp3_data)

    if session:
        return await _do_request(session)

    async with aiohttp.ClientSession() as s:
        return await _do_request(s)


async def _synthesize_spoken_text(
    text: str,
    voice_id: str,
    *,
    speaking_rate: float = 1.0,
    session: aiohttp.ClientSession | None = None,
) -> bytes:
    return await inworld_tts(prompts().pronounce(text), voice_id, speaking_rate=speaking_rate, session=session)


def _decode_audio(raw_mp3: bytes) -> dict[str, str | int | float]:
    """Decode *raw_mp3* and return what the decoder actually found in it."""
    clean_mp3 = _reencode_mp3(raw_mp3)
    with tempfile.NamedTemporaryFile(suffix=".mp3") as audio_file:
        audio_file.write(clean_mp3)
        audio_file.flush()
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "format=duration:stream=codec_name,sample_rate,channels",
                "-of",
                "json",
                audio_file.name,
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe rejected audio: {result.stderr[-200:]}")
    try:
        metadata = json.loads(result.stdout)
        stream = metadata["streams"][0]
        duration = float(metadata["format"]["duration"])
    except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("ffprobe returned malformed audio metadata") from exc
    if duration <= 0:
        raise RuntimeError("ffprobe returned non-positive audio duration")
    return {
        "codec": stream["codec_name"],
        "duration_seconds": duration,
        "sample_rate_hertz": int(stream["sample_rate"]),
        "channels": int(stream["channels"]),
    }


def _smoke_samples() -> list[tuple[str, str, VoiceConfig]]:
    """One neutral line plus one line per DISTINCT markup tag the game can emit.

    Keyed on the tag, not the emotion: several emotions share a tag, and it is the
    tag the provider either accepts or rejects.
    """
    markups = sorted({markup for markup in INWORLD_MARKUPS.values() if markup})
    if not markups:
        raise RuntimeError("No nonempty Inworld emotion markup is configured")
    samples = [("neutral", SMOKE_NEUTRAL_TEXT, get_voice_config("DM_NARRATOR", "neutral"))]
    for markup in markups:
        emotion = next(e for e, m in INWORLD_MARKUPS.items() if m == markup)
        config = get_voice_config("DM_NARRATOR", emotion)
        samples.append((f"marked:{markup}", apply_markup(SMOKE_MARKED_TEXT, markup), config))
    return samples


async def run_tts2_smoke() -> None:
    """Synthesize the smoke corpus live and print one factual record per sample.

    Reuses one HTTP session across the corpus, as the callers whose latency these
    records stand in for do; a session per sample would charge every number a fresh
    TLS handshake that production never pays.
    """
    records = []
    async with aiohttp.ClientSession() as session:
        for label, text, config in _smoke_samples():
            started = time.perf_counter()
            audio = await inworld_tts(
                text,
                config.voice,
                speaking_rate=config.speaking_rate,
                session=session,
            )
            elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
            if not audio:
                raise RuntimeError(f"Inworld TTS returned no audio for {label} smoke sample")
            record = {
                "sample": label,
                "model": INWORLD_MODEL,
                "characters": len(text),
                "elapsed_ms": elapsed_ms,
                "audio_bytes": len(audio),
                "decoder": _decode_audio(audio),
                "estimated_usd": len(text) * INWORLD_PRICE_PER_MILLION_CHARACTERS / 1_000_000,
            }
            records.append(record)
            print(json.dumps(record, sort_keys=True))

    total_characters = sum(record["characters"] for record in records)
    total = {
        "sample": "total",
        "model": INWORLD_MODEL,
        "characters": total_characters,
        "elapsed_ms": round(sum(record["elapsed_ms"] for record in records), 3),
        "audio_bytes": sum(record["audio_bytes"] for record in records),
        "decoder": {"decoded_samples": len(records)},
        "estimated_usd": total_characters * INWORLD_PRICE_PER_MILLION_CHARACTERS / 1_000_000,
    }
    print(json.dumps(total, sort_keys=True))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke-tts2", action="store_true")
    args = parser.parse_args(argv)
    if not args.smoke_tts2:
        parser.error("--smoke-tts2 is required")
    asyncio.run(_seeded_smoke())


async def _seeded_smoke() -> None:
    from db import close_all

    try:
        await load_voices()
    finally:
        await close_all()
    await run_tts2_smoke()


@contextlib.asynccontextmanager
async def tts_session(speaking_rate: float = 1.0) -> AsyncIterator[SynthesizeFn]:
    """Yield a TTS synthesizer backed by a shared HTTP session.

    Use this when making multiple TTS calls to avoid per-call TCP/TLS overhead::

        async with tts_session(speaking_rate=0.8) as synth:
            await synthesize_to_file(text, voice, path, synthesize=synth)
    """
    async with aiohttp.ClientSession() as session:
        yield partial(_synthesize_spoken_text, session=session, speaking_rate=speaking_rate)


def _reencode_mp3(raw_mp3: bytes) -> bytes:
    """Re-encode raw MP3 bytes through ffmpeg to fix invalid frame headers.

    The Inworld streaming API returns chunks that, when concatenated, can
    produce malformed MP3 files.  A quick ffmpeg pass produces a clean file
    that strict decoders (like PyAV) can handle.
    """
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp_in:
        tmp_in.write(raw_mp3)
        tmp_in_path = tmp_in.name

    tmp_out_path = tmp_in_path.replace(".mp3", "_clean.mp3")
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                tmp_in_path,
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                tmp_out_path,
            ],
            capture_output=True,
            timeout=30,
        )
        if result.returncode != 0:
            logger.warning("ffmpeg re-encode failed, using raw bytes: %s", result.stderr[-200:])
            return raw_mp3

        with open(tmp_out_path, "rb") as f:
            return f.read()
    finally:
        for p in (tmp_in_path, tmp_out_path):
            with contextlib.suppress(OSError):
                os.unlink(p)


def _validate_output_path(output_path: str) -> None:
    if ".." in output_path:
        raise ValueError(f"Path traversal not allowed in output_path: {output_path}")


def _write_mp3(output_path: str, mp3_data: bytes) -> str:
    """Write MP3 data to disk. Returns the filename (basename only)."""
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "wb") as f:
        f.write(mp3_data)
    return os.path.basename(output_path)


async def synthesize_to_file(
    text: str,
    voice_id: str,
    output_path: str,
    *,
    speaking_rate: float = 1.0,
    synthesize: SynthesizeFn | None = None,
) -> str:
    """Synthesize text to an MP3 file.

    Returns the filename (not full path) for URL construction.
    Pass a custom ``synthesize`` callable for testing.
    """
    _validate_output_path(output_path)

    if synthesize is None:
        synthesize = partial(_synthesize_spoken_text, speaking_rate=speaking_rate)

    mp3_data = await synthesize(text, voice_id)
    mp3_data = _reencode_mp3(mp3_data)

    filename = _write_mp3(output_path, mp3_data)
    logger.info("Audio rendered: %s (%d bytes)", filename, len(mp3_data))

    return filename


def _generate_mp3_silence(seconds: float) -> bytes:
    """Generate silent MP3 audio of the specified duration using ffmpeg."""
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=44100:cl=mono",
                "-t",
                f"{seconds:.3f}",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                tmp_path,
            ],
            capture_output=True,
            timeout=10,
        )
        if result.returncode != 0:
            logger.warning("ffmpeg silence generation failed: %s", result.stderr[-200:])
            return b""
        with open(tmp_path, "rb") as f:
            return f.read()
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)


async def _synthesize_segment_bytes(
    text: str,
    voice_config: VoiceConfig,
    session: aiohttp.ClientSession,
    silence_cache: dict[float, bytes] | None = None,
) -> bytes:
    """Synthesize a text segment to MP3 bytes with pauses and emotion markup.

    Pass a shared ``silence_cache`` to avoid regenerating identical silence
    durations across multiple segments.
    """
    chunks = chunk_text_with_pauses(text)
    mp3_parts: list[bytes] = []
    if silence_cache is None:
        silence_cache = {}

    for chunk in chunks:
        if chunk.text:
            marked_up = apply_markup(chunk.text, voice_config.inworld_markup)
            audio = await _synthesize_spoken_text(
                marked_up,
                voice_config.voice,
                speaking_rate=voice_config.speaking_rate,
                session=session,
            )
            mp3_parts.append(audio)
        elif chunk.silence:
            if chunk.silence not in silence_cache:
                silence_cache[chunk.silence] = _generate_mp3_silence(chunk.silence)
            if silence_cache[chunk.silence]:
                mp3_parts.append(silence_cache[chunk.silence])

    return b"".join(mp3_parts)


async def synthesize_segments(
    segments: list[Segment],
    output_path: str,
) -> str:
    """Synthesize pre-parsed segments to an MP3 file.

    Each segment gets its own voice config (from character + emotion),
    emotion markup, and pause handling. This is the preferred path when
    segments come from structured LLM output (tool_use).

    Returns the filename (not full path) for URL construction.
    """
    _validate_output_path(output_path)

    if not segments:
        raise RuntimeError("No segments to synthesize")

    mp3_parts: list[bytes] = []
    silence_cache: dict[float, bytes] = {}
    async with aiohttp.ClientSession() as session:
        for segment in segments:
            cfg = get_voice_config(segment.character, segment.emotion)
            part = await _synthesize_segment_bytes(segment.text, cfg, session, silence_cache)
            mp3_parts.append(part)

    combined = _reencode_mp3(b"".join(mp3_parts))

    filename = _write_mp3(output_path, combined)
    logger.info(
        "Audio rendered multi-voice: %s (%d bytes, %d segments)",
        filename,
        len(combined),
        len(segments),
    )
    return filename


async def synthesize_with_pauses(
    text: str,
    voice_config: VoiceConfig,
    output_path: str,
) -> str:
    """Synthesize text to MP3 with pause/silence insertion and emotion markup.

    - Splits on pause markers (..., \u2026, \u2014, \u2013) and inserts silence
    - Inserts silence after sentence endings (.!?)
    - Inserts longer silence at paragraph breaks (\\n\\n)
    - Prepends Inworld emotion markup from voice_config

    Returns the filename (not full path) for URL construction.
    """
    _validate_output_path(output_path)

    async with aiohttp.ClientSession() as session:
        raw = await _synthesize_segment_bytes(text, voice_config, session)

    if not raw:
        raise RuntimeError("No audio produced from text chunks")

    combined = _reencode_mp3(raw)

    filename = _write_mp3(output_path, combined)
    logger.info("Audio rendered with pauses: %s (%d bytes)", filename, len(combined))
    return filename


if __name__ == "__main__":
    main()
