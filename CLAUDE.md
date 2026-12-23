# CLAUDE.md — Divine Ruin: The Sundered Veil

## Project

Audio-first AI tabletop RPG. Players speak to an AI Dungeon Master via voice — no text chat, no visual map. The screen is a glanceable HUD (smartwatch-level). Full RPG: character creation, combat, companions, gods, crafting, multiplayer. DM narrates, voices NPCs, enforces rules, runs a persistent world.

## Knowledge System

**Always start at `docs/INDEX.md`.** It is the canonical catalog of every design doc, grouped by category, with line-range section maps. Use it to find the right doc and jump to the relevant section — don't read whole files.

## Architecture

```
Expo Client (TS) ◄──► Bun/TS REST API ◄──► PostgreSQL + Valkey ◄──► Python DM Agent (LiveKit)
                  ◄──────── LiveKit voice + data channels ────────►
```

Two languages, one database. Python for DM agent (LiveKit Agents SDK and its LLM/STT/TTS plugins). TypeScript/Bun for REST API and Expo client. PostgreSQL JSONB + Valkey (Redis-protocol) is the shared state layer.

## Language Rules

### TypeScript / Bun (apps/server/, apps/mobile/, packages/shared/)

Use Bun exclusively — not Node.js. `bun <file>`, `bun test`, `bun install`, `bun run <script>`, `bunx <pkg>` (never `npx`). Bun auto-loads `.env`.

**Bun-native APIs only:** `Bun.serve()` (not express), `Bun.sql` (not pg), `Bun.redis` (not ioredis), `Bun.file` (not node:fs), built-in `WebSocket` (not ws).

### Python (apps/agent/)

Python 3.11+, `pyproject.toml`. **uv** for all package management (not pip/poetry/conda): `uv sync`, `uv add`, `uv run`, `uv lock`. All async with `asyncio`. Type hints on all functions. `asyncpg` for PostgreSQL, `redis.asyncio` for Redis.

### Shared Data

No shared code between Python and TS. Shared data via PostgreSQL JSONB + Valkey.

## Development Values (Extreme Programming)

Apply XP values in all work:
- **Simplicity:** Minimum complexity for the current task. No speculative abstractions.
- **Communication:** Code should be self-evident. Tool docstrings, clear naming, no magic.
- **Feedback:** All required checks must pass. Run focused behavior checks; the full local suite runs at sprint close. Fix warnings immediately.
- **Courage:** Fix problems when you see them — pre-existing or not. Refactor fearlessly.

## Golden Rules

1. **Audio first.** Every feature must work eyes-closed. If it requires reading/tapping during a live session, redesign it.
2. **DM is the game.** Everything reaches the player through the DM's voice. Visual HUD supplements, never replaces.
3. **Deterministic mechanics.** Rules engine = pure functions, no LLM. LLM decides *when* to invoke and *how to narrate*.
4. **State in the database.** DB is source of truth, not the prompt. DM agent queries DB every turn.
5. **Cost conscious.** Cache system prompts. Gameplay voice runs on GPT-6 Luna with reasoning off; background text (narration, companion idle, god whispers) runs on Claude Haiku (`llm_config.py`). See `cost_model.md`.
6. **Latency budget: 1500ms** end-of-speech to first audio. Stream everything.
7. **Hollow breaks rules.** Intentionally violates audio mixing, spatial audio, DM voice. By design.

## DM Agent — Three Layers

1. **Voice Agent:** LiveKit `AgentSession`. Deepgram STT → GPT-6 Luna (strict tool schemas; `apps/agent/gameplay_llm.py`) → Inworld TTS. `GAMEPLAY_LLM=anthropic` is the strict-off rollback (ADR 0008).
2. **Background Process:** Async coroutine. Monitors world events, updates warm prompt layer, injects proactive events.
3. **Toolset:** `@function_tool` functions — world queries (read), dice/mechanics (deterministic), state mutation (enforced rules), client effects (UI events).

**Ventriloquism.** One agent voices all characters. Use `[CHARACTER_NAME, emotion_hint]: "dialogue"` for speech and leave narrator text untagged. The agent loads `voice_registry.json` rows from the seeded database at startup. A character's `voice_id` links to a row's `character_id`, which supplies `inworld_voice` and `rate_offset`. Unknown tags fall back to `DM_NARRATOR`.

## External Docs

- **Inworld TTS** (voice provider): doc index at https://docs.inworld.ai/llms.txt — browse available voices, voice params (`speaking_rate`, `temperature`), and multilingual support. Pick voice names from the Inworld catalog when setting a row’s `inworld_voice`.
- **LiveKit** (voice transport + agent SDK): use the `livekit-docs` MCP server (search/browse) — never rely on model memory for LiveKit APIs.

## Content Rules

Write for the ear: short sentences, concrete sensory details, sound/smell before sight. Descriptions ≤3-4 sentences. NPC speech ≤1-3 sentences. See `world_data_simulation.md` → Content Style Guide.

## Testing

**Bun:** `bun test` with `import { test, expect } from "bun:test"`
**Python:** `pytest` with `pytest-asyncio` for async tests

**Never run paid tests without explicit human approval.** Tests that call a paid provider (Anthropic, OpenAI, Deepgram — markers `real_llm`, `openai_real_llm`, `live_voice`) are skipped everywhere: the sprint full tier, CI, ad-hoc runs, even with keys in `.env`. Run one only when the human approves that specific run: `ALLOW_PAID_TESTS=1 REQUIRE_REAL_LLM=1 uv run pytest <file>`. A new test that reaches a paid provider must carry one of those markers.

Commit checks staged languages and affected projects, then Proof lint and staged `commit` selection. Story land runs staged Proof `land` selection (including `commit`) on the merged index. Every free patch's Acceptance runs staged `land` then `sprint` selection on the trial-merged tree via `bash scripts/free-acceptance.sh`. `.githooks/sprint` runs Proof `sprint` selection (including Playwright) at sprint close. Both sprint entry points export paid-approval flags empty so env files cannot restore approval. Push scans outgoing secrets without starting services. PR CI runs full static checks in `lint-and-typecheck` and `lint-python`. The scheduled fresh super tier runs `scripts/super-test.sh` (`proof run --fresh --set super`) on a dedicated clone of develop; its installer runs it nightly at 00:30, clear of the legacy super run at 02:00.

Commit runs the environment-template inventory as its own Python Proof task. The cross-language server purification and inventory-taint suites run at land with their agent inputs.

The `dependency-report` Proof task runs the all-scope dependency upgrade report check in commit, land, and super.

The land task `agent-standalone-imports` imports each top-level agent Python module in a fresh interpreter to catch import-order cycles.

Proof chooses acceptance representatives for shared agent Python sources from the weekly `scripts/proof-coverage-map.json`, which records each measured source's defined function names and executed readers. Each source can add up to 5 measured representatives per family beyond retained direct readers. Proof keys a shared source to every reaching acceptance task until the next refresh if the source is unmapped or defines a function name absent from its recorded set. An acceptance task keys every shared agent Python source it reaches until measured if its map entry is missing or its measured source digest changed. The digest includes its own test file, literal `scenarios()` feature files, and test helpers reached by at most three acceptance tasks in their preferred import closures, excluding `__init__.py` and `conftest.py`. Edits to shared helpers wait for the weekly coverage refresh. Editing an unmapped shared source such as `combat_turn_undead.py`, or adding a function to a measured shared source such as `rules_engine.py`, can invalidate about 237 acceptance tasks, nearly a full sprint acceptance run. Refresh by hand from the repository root with `ALLOW_PAID_TESTS= REQUIRE_REAL_LLM= uv run --frozen --project apps/agent python scripts/proof_coverage_refresh.py refresh`. Clear stale source or task names with `python3 scripts/proof_coverage_refresh.py prune`. Scheduled super collects coverage when the map is at least seven days old and opens a map-only PR to develop. A current map in an open refresh PR defers collection.

Rules engine must be exhaustively tested (pure functions, deterministic).

**Run lane checks through Proof.** `bunx proof run --set land` runs the fast lanes; `--set sprint` adds acceptance and Playwright; `--fresh` revalidates instead of reusing keyed proofs; `--tasks <id> ...` runs named tasks (e.g. `agent-acceptance:test_vanish`). Proof runs tasks in parallel across the machine and records results that later tiers reuse. The `test:python` and `test:acceptance:nollm` aliases delegate to pack-partitioned Proof selections. Export `ALLOW_PAID_TESTS= REQUIRE_REAL_LLM=` empty. Reserve targeted `cd apps/agent && uv run pytest tests/<path>` for the inner TDD loop.

If Proof prints `REFUSED <task>`, first read the previous red’s log using the path or host in the refusal line and fix any recurring cause. If the log shows an external cause such as machine load, run `ALLOW_PAID_TESTS= REQUIRE_REAL_LLM= bunx proof run --staged --rerun-red "<one-line reason>" --tasks <id>` on the tree Proof refused (`xp.py` land and sprint close undo their trial merge, so recreate it with `git merge --no-commit --no-ff <target>`, then `git merge --abort` after the run). Once the task is green, retry the original command to reuse its proof.

Python files use `games/fixture` by default. Declare `pack_acceptance` in module-level `pytestmark` to use `games/divineruin`. Pack selection precedes collection and isolates catalog, PostgreSQL and Valkey reads in separate processes. Bare pytest accepts homogeneous file selections and refuses mixed packs. Production defaults to `games/divineruin`. Run `python3 scripts/shipped_pack_census.py` to audit pack selection and Proof ownership.

Bun tests also default to `games/fixture`. Declare `packAcceptanceFile()` at file scope to select `games/divineruin`. Proof and package scripts run the packs in separate Bun processes and clone the selected seed for database tests. Bare `bun test` accepts homogeneous selections. Playwright and native Maestro use the shipped pack.

## Settled Decisions

Don't revisit: LiveKit, Python (agent), Bun (TS), Expo, PostgreSQL+JSONB, Valkey (Redis-protocol; `Bun.redis`/`redis.asyncio` clients + `REDIS_URL` keep their redis names), Deepgram Nova-3, Inworld TTS, GPT-6 Luna (gameplay LLM), Claude Haiku (background text), zustand, expo-router, uv.

## Don't

- Put game logic in the client — client displays server-pushed state only
- Let the LLM make mechanical decisions — LLM narrates, rules engine calculates
- Build visual-first features — no maps, no portraits, no text dialogue trees
- Ignore the cost model — flag anything that significantly increases token usage

## Dev Flow

1. Read `docs/milestones/README.md` for current phase
2. Read milestone's referenced doc sections
3. Implement against acceptance criteria
4. Tests for every change (bun test / pytest)
5. DB changes need migrations
6. New tools need docstrings (LLM reads them to decide when to call)
7. **Update milestone checkboxes in `docs/milestones/`** when work is committed

Free patches run focused card Acceptance at the affected behavior/integration boundary on the trial-merged tree. Every free card's Acceptance ends with `bash scripts/free-acceptance.sh`, proving the staged land and sprint selections. Push scans outgoing secrets; the two PR lint jobs run before merge. Direct trunk pushes are not the release workflow.

**Branches:** `develop` is the trunk. Sprints and free patches land there, each with a `changes/<branch>.md` note (`changes/README.md`), and `xp.py release stamp` versions develop after merge. `main` is what is live: it moves only by `scripts/promote-main.sh <tag>`, a fast-forward to a deployed and verified release.

## Environment Variables

See `.env.example` for the full list.

A fresh full check of a merged tree is `bunx proof run --fresh --set sprint`.
