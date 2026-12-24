# Audio SFX Pipeline — Spell Cast Sound Effects (M17)

## 1. Goal & Principle

Combat already emits `PLAY_SOUND` deterministically for weapon/status effects
(`apps/agent/combat_support.py` `_publish_sounds`). Spell casts emit nothing — the
biggest audio gap in the game today, since ~half of all combat actions in a
level-appropriate party are spellcasting. M17 closes this gap: every spell cast
plays a real SFX, wired through a deterministic engine-emitted `PLAY_SOUND` (rules
engine decides *that* a sound plays; no LLM judgment call).

Per `docs/audio_design.md`'s Fifth Principle ("Audio Must Be Generatable", L42-48),
every asset must be reproducible from a written prompt — no one-off studio
recordings. This doc decides *how* spell SFX get generated and freezes the
`sound_id` keying scheme that story-002 (asset filenames) and story-003 (registry +
per-spell key assignment) both consume.

Out of scope for this doc: writing `games/divineruin/content/spells.json`, the registry, or any
code. Purely research + contract.

## 2. Service Evaluation

Evaluated four options. Figures below were pulled from the vendors' live pages on
2026-07-05 except where noted.

| | **ElevenLabs SFX V2** | **Stability Stable Audio 3.0** | **Meta AudioGen/AudioCraft** | **Stdlib procedural synth** |
|---|---|---|---|---|
| API shape | REST, text prompt → SFX; returns 4 samples per prompt | REST credit API (hosted) **or** open-weight checkpoints you run yourself | Open-source, self-hosted only (research code, no hosted API) | No API — Python `wave` module, generate locally |
| Per-asset cost | Free plan: non-commercial only. Paid: Starter $6/mo (bundles pay-as-you-go SFX credits, no per-asset licensing fee once paid) | Hosted: ~1 credit = $0.01; text-to-audio generation ≈20 credits ≈ $0.20/gen (per prior evaluation — **could not re-confirm on 2026-07-05: platform.stability.ai/pricing is JS-rendered and returned no content to WebFetch; re-check before committing spend**). Self-hosted open-weight models: $0 marginal cost, just compute | $0 (self-hosted), but no production-viable path (see below) | $0 — pure computation, no network dependency |
| Commercial licensing | Free plan explicitly "non-commercial purposes." Paid plans: "no licensing fees or royalties," usable in commercial projects; cannot resell the *tool* itself | Community License: free commercial use while org revenue < $1M/yr; Stable Audio 3.0 is explicitly covered; over $1M needs an Enterprise License. Open-weight "3.0 Small SFX" ships under the same Community License and can be self-hosted | Released **research-only** — Meta's model license does not grant a clean commercial-use path. Evaluated and rejected on licensing grounds alone | Public-domain code we write; no third-party license at all |
| Output format/quality/length | 48kHz, ≤30s, supports seamless looping; strongest quality on precise text→SFX prompts (their headline use case) | Text-to-audio general purpose (music-leaning); SFX quality is decent but the product is not SFX-specialized like ElevenLabs' | Environmental/ambient sound generation; not tuned for short punchy game SFX | Deterministic tones/noise envelopes/simple waveform synthesis — good for stingers, chimes, hums, drones; not for "organic tearing" or complex textures |
| Prose→prompt fit | Excellent — built for exactly this (short descriptive prompt in, short SFX out) | Good, but tuned more for music/ambience than punchy one-shot SFX | Poor fit for combat/spell SFX cadence | N/A — the fallback doesn't consume a prose prompt, it consumes a hand-picked synth recipe (tone/noise/envelope params) *inspired* by the prose |
| Account/key required | Yes — ElevenLabs account + API key, ~$6/mo minimum paid tier for commercial rights | Yes for hosted API; **no** for self-hosted open-weight models (local download, no key) | N/A — no supported hosted path | No |

Sources: `elevenlabs.io/pricing/api`, `elevenlabs.io/sound-effects`, `stability.ai/license` (fetched 2026-07-05). Stability's hosted per-credit pricing page did not render for automated fetch; the $0.01/credit, ~20 credits/gen figures are carried from prior team research and are flagged above as needing a manual re-check before any purchase.

## 2.5 Existing Divine Ruin Audio Pipeline (prior work — the actual recommended path)

**The project already built and ran a generation pipeline** at
`~/src/clones/stable-audio-tools/` (a clone of Stability's `stable-audio-tools`
with a custom Divine Ruin asset harness). This supersedes the theoretical
service evaluation above: we don't need to *choose* a service — we already have a
working one, keyed to the exact same `CMB-###` ids that `games/divineruin/content/spells.json`'s
`audio_cue` fields use, with spell-cast assets already generated.

**Model: Stable Audio Open 1.0** — `stabilityai/stable-audio-open-1.0`
(open-weight, ~1.2B-param latent diffusion; T5 text encoder + DiT + VAE). Runs
**locally** (MPS/CUDA/CPU auto-detect, `PYTORCH_ENABLE_MPS_FALLBACK=1` on Mac),
loading a user-supplied local `model.safetensors` + `model_config.json` — not the
Stable Audio 1.0/3.0 hosted API. `stable-audio-tools` code is **MIT**
(`LICENSE`). (This corrects §2's "Stable Audio 3.0" framing: the team's real
prior work used **Open 1.0**, self-hosted.)

**Harness** (`generate_divine_ruin.py`, ~70KB): a single `ASSETS` list of ~89
assets across 8 categories (environments/hollow/combat/dice/music/stingers/ui/
sable), each `{id, category, name, prompt, duration, variants}`. Per-category
generation presets (`PARAM_PRESETS`): all `sampler_type="dpmpp-3m-sde"`,
`sigma_min=0.03`, `sigma_max=1000`, 200 steps (music 250); **combat uses
`cfg_scale=9.0`**. Seeds are deterministic (`seed = 42 + variant + seed_offset`),
so regeneration is reproducible — squarely satisfying the "Audio Must Be
Generatable" principle. Output is 44.1kHz PCM_16 WAV, later transcoded to
192kbps MP3. `generate_oneshots.py` is a smaller sibling for ambient one-shots
(not spell-related).

**Already-generated spell-cast assets** live in
`~/src/clones/stable-audio-tools/divine_ruin_audio_v2/combat/` (the fuller v2
regen, **6 variants each**, MP3). ⚠️ **They are NOT committed to git** — untracked
local working files in the clone. Reuse = copy the files, not pull from history.
The four spell-cast prompts map 1:1 to four palette keys:

| Palette key | Source asset | Reuse |
|---|---|---|
| `spell_fire` | CMB-006 "Spell Cast, Fire" (whoosh→ignition→roar, explosive release) | **Direct** — `spell_cast_fire_v1..v6_CMB-006.mp3` |
| `spell_ice` | CMB-007 "Spell Cast, Ice" (glassy hiss→crystalline crack→brittle scatter) | **Direct** — `spell_cast_ice_v1..v6_CMB-007.mp3` |
| `spell_arcane_force` | CMB-008 "Spell Cast, Force/Arcane" (subsonic hum→concussive thump) | **Direct** — `spell_cast_force_arcane_v1..v6_CMB-008.mp3` |
| `spell_heal` | CMB-009 "Spell Cast, Healing" (warm rising choir note→chime tail) | **Direct** — `spell_cast_healing_v1..v6_CMB-009.mp3` |
| `spell_radiant` | *(no cast prompt)* — closest is CMB-017 "Status: Blessed" (cathedral-like golden chime, dur 2) | **Partial** — borrow, or generate a dedicated "radiant/holy smite" cast |
| `spell_generic` | alias CMB-008 Force/Arcane (element-neutral "pure energy discharge") | **Proxy** |
| `spell_nature` | **none exists** — no nature/growth/vine cast prompt anywhere | **Gap — generate a new prompt** |

So **4 of 7 keys have ready-made, 6-variant source audio today**; `spell_radiant`
borrows Blessed/Healing; `spell_generic` aliases Force/Arcane; **only
`spell_nature` needs a brand-new generation** (add a combat-category ASSETS entry:
cfg 9.0, ~3s, e.g. "growth/vine/rustling-earth-and-thorn cast"). See
`md/divine_ruin_missing_prompts.md` in the clone for richer per-variant prompt
text.

**Licensing (the load-bearing open item):** the harness *code* is MIT, but the
**generated audio** is governed by the model-weight license, the **Stability AI
Community License** (free commercial use while org revenue < $1M/yr; Enterprise
License required above). This is **not evidenced in the clone** — story-002 MUST
confirm the current terms on the HF model card (`huggingface.co/stabilityai/
stable-audio-open-1.0`) before shipping these assets in the product, since Divine
Ruin is a commercial product. Flag as a compliance checkpoint, not a blocker.

### 2.5.1 Quality upgrade — move the harness to Stable Audio 3.0 Small SFX

The known weakness of the prior work is quality: **Open 1.0 is a general,
music-leaning model**, so punchy game SFX come out mediocre. Stability has since
shipped an **SFX-specialized open-weight model — `stabilityai/stable-audio-3-small-sfx`**
(~433M params, up to 120s, **CPU-capable** — generates in seconds on an Apple M4,
no GPU required; open weights under the same Stability AI Community License). It
is purpose-built for sound effects, so it should materially outperform Open 1.0
on the fire/ice/arcane/heal/nature cast palette.

**Upgrading is low-effort and doable:** the existing `stable_audio_tools` library
already supports the 3.0 family via `get_pretrained_model("stabilityai/stable-audio-3-small-sfx")`
(the same entrypoint `run_gradio.py` uses), so the change is mostly (1) bump the
`stable-audio-tools` version (the clone pins 0.0.19, which predates 3.0), (2)
swap the model id / `--pretrained-name` (or the local ckpt path) from Open 1.0 to
`stable-audio-3-small-sfx`, (3) re-run `generate_divine_ruin.py` on the combat
category to regenerate the palette. A newer standalone package
(`stable_audio_3`, `StableAudioModel.from_pretrained("small-sfx")`) is the
vendor's "primary" path if the tools-library route hits a config mismatch. Either
way the `generate_divine_ruin.py` ASSETS list + `CMB-###` keying is reused
unchanged — only the model weights swap.

**Recommendation for story-002:** regenerate the 7-key palette with
`stable-audio-3-small-sfx` and A/B a couple of casts against the Open 1.0 v2
assets before committing; keep Open 1.0 assets only where the SFX model regresses.
Confirm the model-card commercial terms at the same time as the license check
above (both are the same Community License, but verify the SFX model's card
explicitly).

### 2.5.2 Beyond spell SFX — one pipeline for SFX + ambience + music + foley

M17's *scope* is spell SFX, but the game's full audio need (per
`docs/audio_design.md` Asset Inventory L528+) spans several categories, and the
prior harness already produced most of them with a single model. Two credible
"one solution for everything" strategies, with the swap-models-in-and-out axis
front and center:

**Option A — Stable Audio 3.0 family, self-hosted, one harness, swap models by id.**
`stable-audio-tools` / `stable-audio-3` load any family member by id, so the same
`generate_divine_ruin.py`-style harness swaps a purpose-built model per category:

| Game audio need (design inventory) | Stable Audio 3.0 model | Notes |
|---|---|---|
| Combat/spell SFX, foley (footsteps, impacts, one-shots) | **`stable-audio-3-small-sfx`** | SFX-specialized, CPU-capable, ≤120s |
| Environmental soundscapes / ambient loops (ENV), Hollow drones (HLW) | `stable-audio-3-medium` (or Small) | Open 1.0 already did the ENV loops; medium extends to 6-min |
| Music stems (MUS), stingers (STG) | `stable-audio-3-small` (music) / `medium` | ≤2min small, ≤6min medium |
| Voice (DM/NPC) | — **not supported** (no singing/voice) | N/A — Divine Ruin already uses Inworld TTS for voice |

Small SFX + Small + Medium are open-weight under the Community License; **Large is
API/enterprise-only, not open**. Strengths: zero marginal cost, fully
"generatable-in-repo" (weights + prompts + seeds = deterministic re-gen), one
harness, CPU-viable. Trade-off: quality ceiling below the best hosted product;
you own the model-serving/deps; a category may need a different family member
(the swap the customer asked about — supported, but it *is* a per-category model
choice, not one model for all).

**Option B — ElevenLabs, one hosted API for (almost) everything.** By 2026
ElevenLabs is a consolidated "audio layer": **ElevenMusic** (full music from
text), **Sound Effects + Ambient Audio** (SFX, soundscapes, foley — game-dev is
a named use case), plus **Voice/TTS**, all under one API, trained on licensed
data, **cleared for commercial use** (no sync/clearance fees), with a built-in
mixer. One account/key covers SFX + ambience + music + foley + voice — the widest
single-vendor coverage. Trade-off: recurring cost + account + network dependency;
assets are less "generatable-in-repo" (you re-hit a hosted API, not local
weights); it's a third-party runtime dependency for asset production.

**Read for Divine Ruin:** voice is already Inworld TTS, so Stable Audio's
no-voice gap is irrelevant to the *generatable-asset* pipeline. The "Audio Must
Be Generatable" principle (repo = SSOT, deterministic re-gen) favors **Option A
(Stable Audio 3.0, swap models per category)** as the default, with **Option B
(ElevenLabs)** as the quality/convenience upgrade for categories where the open
weights disappoint or a one-stop hosted workflow is worth the spend. Either way,
start with spell SFX (M17) via `stable-audio-3-small-sfx`; the same decision
generalizes to ENV/MUS/foley later without re-litigating the pipeline.

## 3. Recommendation

> **Decision (2026-07-05):** quality-first. The customer is provisioning an
> **ElevenLabs** account/key as the leading candidate (best-in-class quality +
> one hosted pipeline for SFX/ambient/music/foley; voice stays Inworld). The
> §3.1 bake-off still runs once the key lands — ElevenLabs vs the upgraded
> Stable Audio 3.0 vs the Open 1.0 baseline — to confirm it clears the bar before
> the full palette is generated. This bake-off + final vendor lock-in is
> **story-002** work, gated on the key. story-001 (this research doc) is complete.

**Decision rule: quality is the gate; a single pipeline is a strong tiebreaker,
not an override.** The customer's steer is explicit — standardizing on one audio
pipeline is desirable for simplicity, but the audio meeting the quality bar is the
hard requirement. Quality can't be settled from spec sheets, so **the vendor
choice is decided by a listening bake-off (§3.1), not declared here.** What this
doc fixes is the method and the candidates; the ear picks the winner.

**Leading candidate — ElevenLabs (consolidated hosted API).** Under quality-first
it moves to the front: it is the purpose-built, best-in-class commercial product
AND a single pipeline for SFX + ambient + music + foley (voice stays Inworld), all
commercial-cleared (§2.5.2 Option B). So it can satisfy *both* the quality bar and
the single-pipeline preference at once. Costs: a paid account/key and a recurring
subscription, and assets regenerate via a hosted API rather than committed weights.
For one-time asset generation the spend is modest; if it clears the bar it is the
simplest quality-first answer.

**Leading generatable/self-hosted candidate — Stable Audio 3.0 (family, one
harness).** The team's existing `generate_divine_ruin.py` harness, upgraded off
the weak Open 1.0 general model to the SFX-specialized `stable-audio-3-small-sfx`
(and `-medium` for ambience/music), keyed to the same `CMB-###` ids (§2.5.1 +
§2.5.2 Option A). Zero marginal cost, fully generatable-in-repo, CPU-viable — the
strongest fit for the "Audio Must Be Generatable" principle. It wins only if the
upgraded model actually clears the quality bar in the bake-off; the prior Open 1.0
audio did not, which is the whole reason the bake-off exists.

**Fallback (zero dependency): stdlib procedural synth** (§5(c)) — no account, no
weights, Python `wave` only. Keeps CI/`spell_nature` unblocked, but it will not
clear a real quality bar for complex textures; treat as scaffolding, not the
shipped palette. Meta AudioGen/AudioCraft is rejected outright (research-only
license).

**Bottom line:** run the §3.1 bake-off. If ElevenLabs clears the bar, it likely
wins on quality *and* single-pipeline simplicity. If the upgraded Stable Audio 3.0
also clears the bar, prefer it for the generatable principle + zero cost. The
palette (§4) and repo file layout (§6) are invariant across every path, so the
vendor choice stays swappable and is not a one-way door.

### 3.1 Quality bake-off (the deciding step for story-002)

Before committing a vendor, generate the **same** small representative prompt set
with each surviving candidate and have the customer listen and score against the
bar. Cover one prompt per audio *category* so the winner generalizes beyond spell
SFX: a spell cast (e.g. CMB-006 fire), a foley one-shot (footstep/impact), an
ambient loop (a tavern or forest ENV), and a short music/stinger. Candidates:
(1) ElevenLabs (SFX + Ambient + Music), (2) Stable Audio 3.0 `small-sfx`/`medium`
via the existing harness, (3) the retained Open 1.0 v2 assets as the "current
quality" baseline. Score each on clarity, punch, and fit-to-prompt; pick the
first pipeline that clears the bar across categories, preferring the single-vendor
+ generatable options on ties. Record the outcome + the chosen vendor back into
this doc (§3) so the keying/wiring stories build on a settled choice. Note: the
bake-off needs real generation — an ElevenLabs key and/or the Stable Audio weights
downloaded locally — so it is gated on the customer provisioning at least one.

### 3.2 SA3-medium on this Mac — spike findings (story-008)

M22 music ships via `small-music` (story-004). story-008 spiked whether the larger
`stable-audio-3-medium` model can render **non-noise** audio on this Mac, to seed a
later medium-vs-small A/B for the long-form music/ambience layers.

**Result: medium renders non-noise on the Apple GPU (MPS) at the pinned recipe.**

| Aspect | Finding |
|---|---|
| Device | **MPS** (`--device mps`) — no CPU fallback needed. `stable_audio_3` is PyTorch-based; medium loads through the same loader as `small-music`, just heavier weights (~11 GB, one-time HF download). |
| Recipe | **Pinned defaults hold** — `--steps 8 --cfg-scale 1.0`, no sweep required. |
| Non-noise proof | `assert_take_is_not_noise` (std ≤ 0.7) passed on every take. Probe `wonder` (10s) std **0.122**; `wonder`/`exploration` (30s mp3) std **0.111 / 0.110**. |
| Misfiring warning | `from_pretrained` prints "not designed to run on cpu" whenever CUDA is absent — it fires even on MPS and can be ignored (it only disables `model_half`, which is correct for non-CUDA). |
| Sample seeds | `/tmp/m22-music-medium/{wonder,exploration}.mp3` — staged for the main-agent A/B vs the shipped `small-music`. |

Enabler: story-004's `--model medium` choice + story-008's `--device {auto,mps,cpu}`
selector. The medium-vs-small A/B and any bundle swap are a follow-up (outside story-008).

## 4. Keying Scheme (FROZEN CONTRACT for stories 002/003)

`audio_cue` (free-text, director prose + generation prompt) and `sound_id` (new
machine field, story-003) are separate. `sound_id` is keyed by **effect family**
— the acoustically distinct axis — because that's what the ear actually
distinguishes; `source` (arcane/divine/primal) is an optional timbre modifier only
where the *same* effect family sounds meaningfully different by source (none of
the 87 spells currently need a source-prefixed variant — the one candidate is
healing, where divine and primal casts both collapse to the single `spell_heal`
key for MVP).

### MVP Palette (7 keys)

| `sound_id` | Effect family | Covers |
|---|---|---|
| `spell_fire` | Fire / heat / explosive burn | Fireball, flame strike, meteor swarm, produce flame, etc. |
| `spell_ice` | Cold / crystallization / shatter | Frost touch, ice storm |
| `spell_arcane_force` | Force, arcane hum→thump, lightning/electric arcs, generic "power" builds | Arcane bolt, magic missile, chain lightning, call lightning, wall of force |
| `spell_heal` | Warm rising tone + gentle chime, restorative | Heal wounds, healing touch, mass heal, regenerate, greater restoration |
| `spell_radiant` | Divine light, choral, holy-authority tones (non-healing divine effects) | Sacred flame, bless, holy aura, divine judgment |
| `spell_nature` | Organic growth/decay, wind, water, animal, earth — primal's non-elemental texture | Entangle, wild shape, thorn whip, earthquake, tsunami |
| `spell_generic` | Everything else: shimmers, whooshes, locks, silence beats, utility cantrips, out-of-family narrative effects (deity voice cues, Veil distortion) | Prestidigitation, mist step, counterspell, teleport, time stop |

This is the **frozen contract**: story-002 names asset files after these 7 keys
(one .wav/.mp3 per key, or numbered variants per key — e.g. `spell_fire_01.wav`),
and story-003 assigns each spell's `sound_id` field to one of these 7 literals.
Do not rename these keys without updating both downstream stories.

### Authoring Table — all 87 spells → palette key

**Arcane (30)**

| Spell id | audio_cue | `sound_id` |
|---|---|---|
| arcane_frost_touch | CMB-007 | spell_ice |
| arcane_bolt | CMB-008 | spell_arcane_force |
| arcane_spark | CMB-008 variant | spell_arcane_force |
| arcane_prestidigitation | Faint shimmer + soft chime | spell_generic |
| arcane_mage_light | Soft chime | spell_generic |
| arcane_shield_spell | CMB-008 (soft) | spell_arcane_force |
| arcane_detect_magic | Subtle shimmer | spell_generic |
| arcane_mage_hand | Soft hum | spell_generic |
| arcane_magic_missile | CMB-008 (triple) | spell_arcane_force |
| arcane_mist_step | Displacement whoosh | spell_generic |
| arcane_arcane_lock | Lock + magic hum | spell_generic |
| arcane_elemental_burst | CMB-006/7/8 (chosen at cast time) | spell_arcane_force *(default; engine may instead route by chosen element to spell_fire/spell_ice/spell_arcane_force — see note below)* |
| arcane_hold_person | Low thrum + lock | spell_generic |
| arcane_counterspell | Sharp crack + silence | spell_generic |
| arcane_dispel_magic | Reverse shimmer | spell_generic |
| arcane_fly | Rising wind | spell_generic |
| arcane_invisibility | Displacement hiss | spell_generic |
| arcane_fireball | CMB-006 (powerful) | spell_fire |
| arcane_lightning_bolt | CMB-008 (sustained) | spell_arcane_force |
| arcane_wall_of_force | Deep resonant hum | spell_arcane_force |
| arcane_haste | Accelerating pulse | spell_generic |
| arcane_slow | Decelerating tone | spell_generic |
| arcane_arcane_eye | Soft hum | spell_generic |
| arcane_chain_lightning | CMB-008 + arcs | spell_arcane_force |
| arcane_disintegrate | Charge then silence | spell_generic |
| arcane_teleport | Reality bending | spell_generic |
| arcane_power_word_stun | Subsonic pulse | spell_generic |
| arcane_maze | Spatial distortion | spell_generic |
| arcane_meteor_swarm | Whistle then quad detonation | spell_fire |
| arcane_time_stop | All sound ceases then heartbeat | spell_generic |

**Divine (28)**

| Spell id | audio_cue | `sound_id` |
|---|---|---|
| divine_sacred_flame | CMB-009 variant (offensive radiance) | spell_radiant |
| divine_guiding_light | Soft radiant chime | spell_radiant |
| divine_mend | Quiet crystalline tone | spell_generic |
| divine_sacred_word | Resonant spoken tone + radiant pulse | spell_radiant |
| divine_heal_wounds | CMB-009 (healing) | spell_heal |
| divine_shield_of_faith | CMB-009 variant + deflection | spell_radiant |
| divine_bless | Ascending choral tone | spell_radiant |
| divine_sanctuary | Soft bell tone | spell_generic |
| divine_detect_hollow | Low harmonic drone | spell_generic |
| divine_command | Resonant authoritative tone | spell_radiant |
| divine_turn_undead_hollow | Radiant surge + creature recoil | spell_radiant |
| divine_spiritual_weapon | Weapon SFX + radiant shimmer | spell_radiant |
| divine_dispel_corruption | Reverse Hollow audio — wrongness unwinding | spell_generic |
| divine_zone_of_truth | Subtle bell + low harmonic | spell_generic |
| divine_prayer_of_healing | Extended gentle choral tone | spell_heal |
| divine_beacon_of_hope | Warm sustained tone | spell_radiant |
| divine_mass_heal | CMB-009 (powerful, wide) | spell_heal |
| divine_divine_ward | Heavy radiant impact absorption | spell_radiant |
| divine_flame_strike | Descending fire + radiant harmonic | spell_fire |
| divine_veil_ward | Deep stabilizing harmonic | spell_generic |
| divine_revivify | Silence then heartbeat then breath | spell_generic |
| divine_commune | STG-006 (god whisper) + deity voice | spell_generic *(deity-voice asset is a separate STG- family, not a spell SFX; sound_id only covers the spell-cast beat)* |
| divine_banishment | Veil tearing (controlled) | spell_generic |
| divine_greater_restoration | Deep healing tone + radiant surge | spell_heal |
| divine_resurrection | Silence then STG-006 (Mortaen) then heartbeat | spell_generic |
| divine_holy_aura | Sustained radiant harmonic | spell_radiant |
| divine_divine_judgment | STG-006 (patron) then radiant detonation | spell_radiant |
| divine_miracle | Full STG-006 then deity audio then effect audio | spell_generic |

**Primal (29)**

| Spell id | audio_cue | `sound_id` |
|---|---|---|
| primal_thorn_whip | Whip crack + organic tearing | spell_nature |
| primal_druidcraft | Soft rustle + gentle nature whisper | spell_nature |
| primal_produce_flame | Soft ignition + crackling | spell_fire |
| primal_shillelagh | Wood resonance hum | spell_nature |
| primal_gust | Sharp wind gust | spell_nature |
| primal_healing_touch | CMB-009 variant (organic) | spell_heal |
| primal_bark_skin | Crackling organic armor | spell_nature |
| primal_entangle | Erupting vegetation | spell_nature |
| primal_speak_with_animals | Nature ambient shift | spell_nature |
| primal_goodberry | Soft organic growth chime | spell_nature |
| primal_faerie_fire | Shimmering bioluminescent hum | spell_nature |
| primal_call_lightning | Atmospheric charge then targeted strike | spell_arcane_force |
| primal_plant_growth | Deep organic growth rumble | spell_nature |
| primal_conjure_animals | Animal calls (species-appropriate) | spell_nature |
| primal_protection_from_hollow | Stabilizing hum + Hollow receding | spell_generic |
| primal_water_breathing | Water bubble + breath shift | spell_nature |
| primal_natures_grasp | Sudden root eruption | spell_nature |
| primal_wild_shape | Organic transformation | spell_nature |
| primal_wall_of_thorns | Rapid violent plant growth | spell_nature |
| primal_commune_with_nature | Deep earth resonance | spell_nature |
| primal_blight | Organic decay — drying, cracking | spell_nature |
| primal_guardian_of_nature | Organic transformation (by form) | spell_nature |
| primal_ice_storm | CMB-007 variant + hail impact | spell_ice |
| primal_earthquake | Deep seismic rumble then cracking | spell_nature |
| primal_tsunami | Building roar then crashing impact | spell_nature |
| primal_regenerate | Sustained organic healing tone | spell_heal |
| primal_animal_shapes | Cascading organic transformations | spell_nature |
| primal_feeblemind | Psychic collapse | spell_generic |
| primal_storm_of_vengeance | Building storm: wind, rain, thunder, hail, blizzard | spell_nature |

Druid and warden Bark Skin reactions raise AC. The Primal spell reaction and
the Thornveld Guardian Shield's free cast still need producers.

All 87 spells mapped (30 arcane + 28 divine + 29 primal). Only one spell,
`arcane_elemental_burst`, has a cast-time-variable element (fire/ice/lightning
chosen by the caster) — story-003 should decide whether the rules engine routes
its `sound_id` dynamically by the chosen element or ships it as a fixed
`spell_arcane_force` default; this doc defaults to the fixed key so the MVP
palette stays at 7 without a data-model change, and flags the dynamic-routing
option as a story-003 judgment call, not a blocker.

## 5. Regenerate Recipe

The shipped palette uses the local Stable Audio 3 CLI and the pack's
`audio_manifest.json`. Use [the generation guide](../scripts/audio/README.md)
to inspect a row with `--dry-run` or render a fresh take. The following examples
record the earlier harness and alternatives explored during the M17 bake-off.

### (a) Earlier Stable Audio Open 1.0 harness

The original harness keyed spell-cast prompts by `CMB-###` id:

```bash
cd ~/src/clones/stable-audio-tools
PYTORCH_ENABLE_MPS_FALLBACK=1 python generate_divine_ruin.py \
    --ckpt-path <path>/model.safetensors \
    --model-config <path>/model_config.json \
    --output-dir ./divine_ruin_audio_v2 \
    --asset-id CMB-006          # one asset; or --category combat for all
    # --seed-offset 10          # shift deterministic seeds for fresh takes
    # --list                    # dry-run the asset list, generate nothing
```

The core inference (deterministic given the seed): a
`{"prompt", "seconds_start": 0, "seconds_total": duration}` conditioning →
`generate_diffusion_cond(..., cfg_scale=9.0, steps=200, sampler_type="dpmpp-3m-sde",
seed=42+variant+seed_offset)` → peak-normalized WAV PCM_16 at 44.1kHz. To add the
missing `spell_nature` key, append a combat-category entry to the `ASSETS` list
with a growth/vine/earth prompt and run `--asset-id <new-id>`. Requires the
Open 1.0 weights + PyTorch ≥2.5 locally (MPS/CUDA/CPU); slow on CPU/MPS but $0.
For quick ad-hoc prompting, `run_gradio.py --pretrained-name
stabilityai/stable-audio-open-1.0` (needs HF terms acceptance + token).

### (b) Secondary service — ElevenLabs SFX V2 (only if Open 1.0 is disqualified)

Worked example: regenerating `spell_fire` from `arcane_fireball`'s audio_cue
("A bead of flame detonates — heat, light, the roar of air consumed") via
`CMB-006 (powerful)`.

```python
import os
import requests

API_KEY = os.environ["ELEVENLABS_API_KEY"]

response = requests.post(
    "https://api.elevenlabs.io/v1/sound-generation",
    headers={"xi-api-key": API_KEY},
    json={
        "text": (
            "A powerful fireball detonation: whoosh and crackle, ignition "
            "building to a brief roar, heat and the sound of air consumed. "
            "1-2 seconds, punchy game SFX, no reverb tail."
        ),
        "duration_seconds": 2,
    },
    timeout=30,
)
response.raise_for_status()
with open("apps/audio/sfx/spell_fire_01.mp3", "wb") as f:
    f.write(response.content)
```

(Endpoint path/params per ElevenLabs' current API reference at generation time —
confirm against their docs before wiring into a script, since SFX endpoints have
moved before.)

### (c) Fallback — stdlib procedural synth (no numpy/ffmpeg)

Worked example: a `spell_heal` stand-in — a warm rising tone with a gentle chime,
matching `CMB-009`'s description, built from pure sine synthesis via Python's
built-in `wave` and `math`/`struct` modules only.

```python
import math
import struct
import wave

SAMPLE_RATE = 44100


def _tone(freq_start, freq_end, duration_s, amplitude=0.4):
    n_samples = int(SAMPLE_RATE * duration_s)
    samples = []
    for i in range(n_samples):
        t = i / SAMPLE_RATE
        # Linear frequency ramp = "rising tone"
        freq = freq_start + (freq_end - freq_start) * (i / n_samples)
        # Simple attack/decay envelope so it doesn't click at the edges
        envelope = min(1.0, i / (SAMPLE_RATE * 0.05), (n_samples - i) / (SAMPLE_RATE * 0.2))
        value = amplitude * envelope * math.sin(2 * math.pi * freq * t)
        samples.append(value)
    return samples


def _write_wav(path, samples):
    with wave.open(path, "w") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)  # 16-bit PCM
        wav_file.setframerate(SAMPLE_RATE)
        frames = b"".join(struct.pack("<h", int(s * 32767)) for s in samples)
        wav_file.writeframes(frames)


# Rising tone (440Hz -> 880Hz over 1s) + a brief high chime tail
rising = _tone(440, 880, 1.0)
chime = _tone(1320, 1320, 0.4, amplitude=0.25)
_write_wav("/tmp/spell_heal_synth_example.wav", rising + chime)
```

Confirmed runnable (2026-07-05): produces a valid, playable mono 16-bit PCM
`.wav` with no third-party dependencies. Not committed — story-002 owns
generated assets.

**.mp3 vs .wav:** the mobile bundler (`apps/mobile/metro.config.js`) has no
`assetExts` override, so Metro/Expo's default asset extension list — which
already includes both `.mp3` and `.wav` — bundles either with zero config
changes. ElevenLabs SFX ships `.mp3`; the stdlib synth fallback naturally
produces `.wav`. Both drop straight into `apps/mobile/assets/sounds/` as-is.

## 6. Integration Notes for Stories 002/003

- **Source of truth:** generated assets land in `apps/audio/` (per the monorepo's
  reserved-for-future `apps/audio/` directory) as the SSOT, then get copied/bundled
  into `apps/mobile/assets/sounds/` for the client.
- **Bundled sound rows.** Place the MP3 under `apps/mobile/assets/sounds/` and add
  its id, kind and repo-relative path to the pack's `audio_manifest.json`.
  Add its `generation` prompt, engine, duration in seconds, settings and
  recorded flag on the same row. Imported sounds can record the source
  engine and take under `provenance.source` and reuse the recipe prompt. Null
  source settings are unknown. Record gain and any limiter under `provenance.levelling`.
  Author music's loop flag or the soundscape's ordered textures on the same row.
  Add a row to `action_sounds.json` or `combat_sounds.json` when a cue needs an alias
  for an existing file. Run `uv run --project scripts python scripts/media_rows.py refresh`
  after adding or replacing a file. When refresh reports changed bytes, verify
  that `generation` and `provenance` describe the new take. The command reads
  the file's bytes and uses local `ffprobe` for MP3 duration. If the fixture
  pack uses the same file, run refresh again with `GAME_PACK_DIR=games/fixture`.
  Run `bun scripts/generate-media-registry.ts` from
  the repository root and commit the generated modules with the rows.
- **`sound_id` is additive JSONB** (per the seeding note below) — adding it to
  `games/divineruin/content/spells.json` needs no SQL migration, only a re-seed.
- **No migration needed:** seeding is JSONB-based
  (`scripts/seed_content.py` + `scripts/migrations/032_spells.sql`), so adding the
  new `sound_id` field to `games/divineruin/content/spells.json` requires editing the JSON and
  re-seeding — no schema migration.

### Family Coverage Matrix (story-006)

Every bundled audio family is covered by a signature guard. A family with a
committed source mirror adds a byte-equality guard (only Spell SFX today).

| Family | Count | Bundled dir | Source mirror? | Signature guard | Byte-equal |
|---|---|---|---|---|---|
| Spell SFX | 7 | `apps/mobile/assets/sounds/` (root) | Yes — `apps/audio/spell_sfx/` | `test_audio_bundle_compressed.py::test_bundled_family_stems_match_pipeline_transcode_signature[.]` | `test_audio_bundle_compressed.py::test_committed_source_mirror_is_byte_equal_to_bundled` |
| Legacy SFX | 20 | `apps/mobile/assets/sounds/` (root) | No | same `[.]` case as above | — |
| Music | 8 | `apps/mobile/assets/sounds/music/` | No | `...transcode_signature[music]` | — |
| Soundscapes | 11 | `apps/mobile/assets/sounds/soundscapes/` | No | `...transcode_signature[soundscapes]` | — |
| Textures | 11 | `apps/mobile/assets/sounds/textures/` | No | `...transcode_signature[textures]` | — |

The signature guard's family/stem sets are discovered from the bundled directory
listing (not a hand-maintained key list), so a newly regenerated family or stem
auto-extends coverage. The byte-equal guard is table-driven
(`_SOURCE_MIRRORS`) — a future committed source mirror is one table entry.
