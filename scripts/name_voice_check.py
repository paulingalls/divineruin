"""Preview or measure how well the pack's names are heard."""

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NotRequired, TypedDict

import aiohttp
from content_names import needs_scores, passed, score_fingerprint, tokens
from game_pack import ROOT, game_pack_dir, pack_file

sys.path.insert(0, str(ROOT / "apps" / "agent"))

from spoken_names import build_pronunciation_formatter
from tts_prerender import (
    INWORLD_MODEL,
    INWORLD_PRICE_PER_MILLION_CHARACTERS,
    inworld_tts,
)

CARRIERS = ("{n} could help us with this.", "Tell me about {n} before we leave.")
INITIAL_VOICES = 3
TOTAL_VOICES = 6
NAMES_AT_ONCE = 8
PADDING_MS = 500
ESTIMATED_CLIP_SECONDS = 3 + 2 * PADDING_MS / 1000
# Nova-3 prerecorded English plus keyterm prompting, per minute (2026-12-23).
DEEPGRAM_PRICE_PER_MINUTE = 0.0043
KEYTERM_PRICE_PER_MINUTE = 0.0013


class NameRow(TypedDict):
    name: str
    hint: bool
    ipa: NotRequired[str]
    heard: NotRequired[list[int]]


def clips(name: str, voices: list[str], pronounce: Callable[[str], str]) -> Iterator[tuple[str, str]]:
    for voice in voices:
        for carrier in CARRIERS:
            yield voice, pronounce(carrier.format(n=name))


def estimate(rows: list[NameRow], voices: list[str], pronounce: Callable[[str], str], hints: list[str]) -> float:
    speech_price = INWORLD_PRICE_PER_MILLION_CHARACTERS / 1_000_000
    recognition_price = DEEPGRAM_PRICE_PER_MINUTE + (KEYTERM_PRICE_PER_MINUTE if hints else 0)
    clip_recognition = ESTIMATED_CLIP_SECONDS / 60 * recognition_price
    return sum(
        len(text) * speech_price + clip_recognition for row in rows for _, text in clips(row["name"], voices, pronounce)
    )


def heard_name(name: str, transcript: str) -> bool:
    expected, heard = tokens(name), tokens(transcript)
    if not expected:
        return False
    width = len(expected)
    for start in range(len(heard) - width + 1):
        if heard[start : start + width] == expected:
            return True
        split = heard[start : start + width + 1]
        if len(split) == width + 1:
            for join in range(width):
                joined = [*split[:join], split[join] + split[join + 1], *split[join + 2 :]]
                if joined == expected:
                    return True
    return False


async def cached_clip(session: aiohttp.ClientSession, cache: Path, voice: str, text: str) -> Path:
    inputs = json.dumps([INWORLD_MODEL, voice, text, PADDING_MS])
    clip = cache / f"{hashlib.sha256(inputs.encode()).hexdigest()}.wav"
    if clip.is_file():
        return clip

    mp3 = await inworld_tts(text, voice, session=session)
    # Quiet at the front prevents prerecorded recognition from dropping the first word.
    padding = f"adelay={PADDING_MS}:all=1,apad=pad_dur={PADDING_MS}ms"
    # Inworld's joined stream chunks can carry bad frame headers, so -xerror would reject good speech.
    with tempfile.TemporaryDirectory(dir=cache) as scratch:
        decoded = Path(scratch) / "clip.wav"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", "pipe:0", "-af", padding, str(decoded)],
            input=mp3,
            check=True,
        )
        decoded.replace(clip)
    return clip


async def transcribe(session: aiohttp.ClientSession, clip: Path, hints: list[str]) -> str:
    params = [("model", "nova-3"), ("language", "en"), *(("keyterm", hint) for hint in hints)]
    async with session.post(
        "https://api.deepgram.com/v1/listen",
        params=params,
        headers={"Authorization": f"Token {os.environ['DEEPGRAM_API_KEY']}", "Content-Type": "audio/wav"},
        data=clip.read_bytes(),
        raise_for_status=True,
    ) as response:
        result = await response.json()
    return result["results"]["channels"][0]["alternatives"][0]["transcript"]


async def run_batch(
    rows: list[NameRow],
    voices: list[str],
    pronounce: Callable[[str], str],
    hints: list[str],
    cache: Path,
) -> None:
    print(f"Listening clips are in {cache}", flush=True)
    slots = asyncio.Semaphore(NAMES_AT_ONCE)
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120, connect=10)) as session,
        asyncio.TaskGroup() as checks,
    ):
        for row in rows:
            checks.create_task(check_name(slots, session, row, voices, pronounce, hints, cache))


async def check_name(
    slots: asyncio.Semaphore,
    session: aiohttp.ClientSession,
    row: NameRow,
    voices: list[str],
    pronounce: Callable[[str], str],
    hints: list[str],
    cache: Path,
) -> None:
    name = row["name"]
    async with slots:
        hits = total = 0
        for group in (voices[:INITIAL_VOICES], voices[INITIAL_VOICES:]):
            for voice, text in clips(name, group, pronounce):
                clip = await cached_clip(session, cache, voice, text)
                transcript = await transcribe(session, clip, hints)
                total += 1
                if heard_name(name, transcript):
                    hits += 1
                else:
                    print(f"{name} miss in {clip} (heard {transcript!r})", flush=True)
            if hits == total:
                break
        evidence = {"name": name, "heard": [hits, total], "heard_for": score_fingerprint(dict(row))}
        status = "passes" if passed(dict(row) | evidence) else "needs another try"
        print(f"{name} {status}\n{json.dumps(evidence, ensure_ascii=False)}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--paid", action="store_true", help="synthesize and transcribe clips")
    parser.add_argument("--names", nargs="+", metavar="NAME", help="select exact listed names")
    args = parser.parse_args()
    if args.paid and os.environ.get("ALLOW_PAID_TESTS") != "1":
        parser.error("--paid needs ALLOW_PAID_TESTS=1")

    rows: list[NameRow] = json.loads(pack_file("prompt_world.json").read_text())["names"]
    if not rows:
        parser.error("pack pronunciation list is empty")
    if not needs_scores(game_pack_dir()):
        print("This pack does not require recognition scores.")

    pronounce = build_pronunciation_formatter(
        [{"name": row["name"], **({"ipa": row["ipa"]} if "ipa" in row else {})} for row in rows]
    )
    hints = [row["name"] for row in rows if row["hint"]]
    if args.names:
        by_name = {row["name"]: row for row in rows}
        unknown = [name for name in args.names if name not in by_name]
        if unknown:
            parser.error(f"unknown name(s): {', '.join(unknown)}")
        selected = [by_name[name] for name in dict.fromkeys(args.names)]
    else:
        selected = [row for row in rows if not passed(dict(row))]

    registry = json.loads(pack_file("voice_registry.json").read_text())
    voices = list(dict.fromkeys(row["inworld_voice"] for row in registry if row.get("inworld_voice")))[:TOTAL_VOICES]
    if len(voices) < TOTAL_VOICES:
        parser.error(f"name voice check needs {TOTAL_VOICES} distinct Inworld voices")

    for row in selected:
        print(row["name"])
    initial = estimate(selected, voices[:INITIAL_VOICES], pronounce, hints)
    maximum = estimate(selected, voices, pronounce, hints)
    label = "selected" if args.names else "untested"
    print(f"{len(selected)} {label}, about ${initial:.2f}")
    print(f"Uncached estimate at {ESTIMATED_CLIP_SECONDS:g}s per padded clip, six clips per name.")
    print(f"About ${maximum:.2f} if every name needs twelve clips.")

    if args.paid and selected:
        for key in ("INWORLD_API_KEY", "DEEPGRAM_API_KEY"):
            if not os.environ.get(key):
                parser.error(f"missing {key}")
        if not shutil.which("ffmpeg"):
            parser.error("--paid needs ffmpeg on PATH")
        cache = Path(tempfile.gettempdir()) / f"divineruin-name-voice-{os.getuid()}"
        cache.mkdir(mode=0o700, exist_ok=True)
        asyncio.run(run_batch(selected, voices, pronounce, hints, cache))


if __name__ == "__main__":
    main()
