"""Render audio manifest recipes via Stable Audio 3, or print them with --dry-run."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from game_pack import pack_file

_SAMPLE_RATE = 44100


def resolve_recipes(parser: argparse.ArgumentParser, keys: list[str] | None) -> list[dict[str, Any]]:
    rows = json.loads(pack_file("audio_manifest.json").read_text())
    generations = {row["id"]: row["generation"] for row in rows}
    selected = keys or sorted(generations)
    unknown = [key for key in selected if key not in generations]
    if unknown:
        parser.error(f"unknown keys: {unknown}. Valid: {sorted(generations)}")

    recipes = []
    for key in selected:
        generation = generations[key]
        recipe = {
            "id": key,
            "prompt": generation["prompt"],
            "engine": generation["engine"],
            "duration": generation["duration"],
            "settings": generation["settings"],
            "recorded": generation["recorded"],
        }
        if "seed" in generation:
            recipe["seed"] = generation["seed"]
        recipes.append(recipe)
    return recipes


def out_path(out_dir: Path, key: str, variant: int, total_variants: int, ext: str = ".mp3") -> Path:
    name = f"{key}{ext}" if total_variants == 1 else f"{key}_v{variant}{ext}"
    return out_dir / name


def transcode_to_mp3(src_wav: Path, dst_mp3: Path, *, bitrate: str = "128k") -> None:
    """Compress a wav to mp3 via ffmpeg (torch-free, fast-lane testable).

    Strips encoder metadata (-map_metadata -1) so the output is otherwise
    deterministic for a given input; ffmpeg's mp3 bytes themselves are not
    byte-reproducible across runs, so callers that need a byte-identical
    source/bundled pair must transcode once and copy the file, not re-run this.
    Raises on any ffmpeg failure (fail loud, no silent skip).
    """
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src_wav),
            "-map_metadata",
            "-1",
            "-b:a",
            bitrate,
            str(dst_mp3),
        ],
        check=True,
        capture_output=True,
    )


# Clamped-N(0,1) noise renders measure std ~0.83; good takes at the approved
# recipe measure ~0.01-0.05 (overdriven cfg=7 takes peaked at ~0.56).
_NOISE_STD_THRESHOLD = 0.7


def assert_take_is_not_noise(audio, key: str) -> None:
    """Abort when a render matches the transient SA3 failure's noise signature.

    That failure emits the initial diffusion noise essentially un-denoised
    (docs/audio_sa3_noise_investigation.md §12) and is otherwise silent — the
    file writes fine and only audition catches it. Fail loud instead.
    """
    std = float(audio.std())
    if std > _NOISE_STD_THRESHOLD:
        raise RuntimeError(
            f"{key}: render std {std:.3f} exceeds {_NOISE_STD_THRESHOLD} — matches the SA3"
            " transient noise signature (docs/audio_sa3_noise_investigation.md §12);"
            " aborting instead of writing a garbage take"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate pack audio via Stable Audio 3.")
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="print each recipe as JSON")
    parser.add_argument("--device", choices=("auto", "mps", "cpu"), default="auto")
    parser.add_argument("--keys", nargs="*", help="manifest ids (default: every row)")
    parser.add_argument("--variants", type=int, default=1, help="takes per key (default 1)")
    parser.add_argument(
        "--format",
        choices=("wav", "mp3"),
        default="mp3",
        help="mp3 (default) transcodes+removes the rendered wav via ffmpeg; wav keeps the raw SA3 output",
    )
    return parser


def render_recipe(model: Any, recipe: dict[str, Any], args: argparse.Namespace) -> None:
    import torchaudio  # type: ignore

    key = recipe["id"]
    for variant in range(1, args.variants + 1):
        final_path = out_path(args.out_dir, key, variant, args.variants, ext=f".{args.format}")
        if final_path.exists():
            print(f"skip (exists): {final_path}")
            continue
        wav_path = final_path.with_suffix(".wav")
        settings = dict(recipe["settings"])
        if "seed" in recipe:
            settings["seed"] = recipe["seed"] + variant - 1
        audio = model.generate(prompt=recipe["prompt"], duration=recipe["duration"], **settings)
        assert_take_is_not_noise(audio, key)
        # torchaudio.save expects [channels, frames].
        if hasattr(audio, "dim") and audio.dim() == 3:
            audio = audio.squeeze(0)
        # Int16 PCM is supported by both Expo playback backends.
        torchaudio.save(
            str(wav_path),
            audio.cpu(),
            sample_rate=_SAMPLE_RATE,
            encoding="PCM_S",
            bits_per_sample=16,
        )
        print(f"wrote {wav_path}")
        if args.format == "mp3":
            transcode_to_mp3(wav_path, final_path)
            wav_path.unlink()
            print(f"transcoded -> {final_path}")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    recipes = resolve_recipes(parser, args.keys)
    if args.dry_run:
        for recipe in recipes:
            print(json.dumps(recipe))
        return 0
    if args.out_dir is None:
        parser.error("--out-dir is required for rendering")

    from stable_audio_3 import StableAudioModel  # type: ignore

    args.out_dir.mkdir(parents=True, exist_ok=True)
    device = None if args.device == "auto" else args.device
    engine_key = itemgetter("engine")
    for engine, group in groupby(sorted(recipes, key=engine_key), key=engine_key):
        print(f"loading stabilityai/{engine} (device={args.device}) ...")
        model = StableAudioModel.from_pretrained(engine.removeprefix("stable-audio-3-"), device=device)
        for recipe in group:
            render_recipe(model, recipe, args)
        del model
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
