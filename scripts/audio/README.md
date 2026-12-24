# Audio generation scripts

Each `audio_manifest.json` row holds the prompt and Stable Audio 3 recipe for
its sound. Regeneration matches the sound's character. The bundled files
are the approved takes.

## Inspect a recipe

```sh
python3 scripts/audio/generate_spell_sfx_stableaudio.py --dry-run --keys spell_fire
```

Dry-run prints one JSON object per selected id and works with standard Python.
It needs no model, token, network or output directory. Omit `--keys` to select
every row. To try a different recipe, edit the row or
point `GAME_PACK_DIR` at a scratch pack with `content/audio_manifest.json`.
Keep `cfg_scale` near 1.0: at 7 the output clips and buzzes.

`duration` is the requested render length in seconds. `duration_ms` measures
the bundled file. `settings` holds the diffusion steps and classifier-free
guidance. `recorded: true` means the engine, requested duration and settings
of the shipped take were documented. An omitted seed is unknown. Where
present, the seed is used for the first take and incremented for each variant.

The spell palette, legacy effects and 47-second soundscape beds have documented
recipes (`e17008526`, `3ff1efe37`, `cae5831b1`, `2d8e081e4` and the
medium spike in [the pipeline design](../../docs/audio_sfx_pipeline.md)).
Music uses the documented medium variant (`347ac19d9`), and textures use the
documented small-sfx variant (`40673dfca`). Those two families lack a complete
settings record. The low-HP heartbeat and weapon miss were made with SA3
(`f66ae848e` and the 0.13.0 release notes), and their matching recipes choose
small-sfx. Rows with incomplete history use matching durations and settings
where needed and carry `recorded: false`. Imported soundscapes record the
original take and known settings under `provenance.source`. The manifest
records gain and any limiter under `provenance.levelling`.

## Render with Stable Audio 3

```sh
scripts/audio/setup_sfx_env.sh
scripts/audio/.venv-sa3/bin/python scripts/audio/generate_spell_sfx_stableaudio.py \
  --out-dir /tmp/takes --keys spell_fire dice_roll --variants 3
```

Accept the gated Hugging Face terms for the selected models and make a token
available in the Hugging Face cache or `HF_TOKEN`. A quote-wrapped `HF_TOKEN`
fails with a 403, so strip the quotes. The first render for each
model downloads its weights. The script loads one model at a time. Output
defaults to MP3 via `ffmpeg`. Use `--format wav` to keep the Int16 PCM render.
Files are named `<id>.mp3` or `<id>_v<N>.mp3` with multiple variants. Existing
outputs are skipped. A take with the known SA3 noise signature aborts the
render. See [the noise investigation](../../docs/audio_sa3_noise_investigation.md).

## Compare with ElevenLabs

`generate_spell_sfx.py` is a paid A/B adapter. It reads the same prompts and
durations by id, and uses ElevenLabs' own model, `--prompt-influence` and
`--loop`. It requires explicit `--keys`, an output directory and
`ELEVEN_LABS_API_KEY`. Select rows with durations from 0.5 to 30 seconds.
