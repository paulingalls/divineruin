"""Render pack prompts via the paid ElevenLabs A/B adapter."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from generate_spell_sfx_stableaudio import out_path, resolve_recipes

_API_URL = "https://api.elevenlabs.io/v1/sound-generation"
_MODEL_ID = "eleven_text_to_sound_v2"
_OUTPUT_FORMAT = "mp3_44100_128"
_ENV_KEY = "ELEVEN_LABS_API_KEY"


def _require_api_key() -> str:
    key = os.environ.get(_ENV_KEY, "").strip()
    if not key:
        sys.exit(f"{_ENV_KEY} is not set. `source ~/.zprofile` (or export it) before running.")
    return key


def _generate_one(text: str, *, duration: float, prompt_influence: float, loop: bool, api_key: str) -> bytes:
    """POST one prompt to ElevenLabs and return the MP3 bytes. Fail-loud on any HTTP error."""
    import urllib.error
    import urllib.request

    body = json.dumps(
        {
            "text": text,
            "duration_seconds": duration,
            "prompt_influence": prompt_influence,
            "loop": loop,
            "model_id": _MODEL_ID,
        }
    ).encode()
    req = urllib.request.Request(
        f"{_API_URL}?output_format={_OUTPUT_FORMAT}",
        data=body,
        method="POST",
        headers={
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        sys.exit(f"ElevenLabs HTTP {e.code} for prompt: {text[:60]!r}...\n{detail}")


def generate(
    recipes: list[dict[str, Any]],
    out_dir: Path,
    *,
    variants: int,
    prompt_influence: float,
    loop: bool,
) -> list[Path]:
    api_key = _require_api_key()
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for recipe in recipes:
        for variant in range(1, variants + 1):
            path = out_path(out_dir, recipe["id"], variant, variants)
            if path.exists():
                print(f"skip (exists): {path}")
                continue
            audio = _generate_one(
                recipe["prompt"],
                duration=recipe["duration"],
                prompt_influence=prompt_influence,
                loop=loop,
                api_key=api_key,
            )
            path.write_bytes(audio)
            print(f"wrote {path} ({len(audio)} bytes)")
            written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare pack audio prompts with ElevenLabs (paid).")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--keys", nargs="+", required=True, help="manifest ids")
    parser.add_argument("--variants", type=int, default=1, help="takes per key (default 1)")
    parser.add_argument("--prompt-influence", type=float, default=0.5)
    parser.add_argument("--loop", action="store_true", help="request a seamless loop")
    args = parser.parse_args(argv)

    recipes = resolve_recipes(parser, args.keys)
    for recipe in recipes:
        duration = recipe["duration"]
        if not 0.5 <= duration <= 30:
            parser.error(f"{recipe['id']}: duration {duration}s is outside ElevenLabs' 0.5–30s range")

    generate(
        recipes,
        args.out_dir,
        variants=args.variants,
        prompt_influence=args.prompt_influence,
        loop=args.loop,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
