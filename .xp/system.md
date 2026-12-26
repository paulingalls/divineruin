# System Context

**Product**: Divine Ruin: The Sundered Veil — an audio-first AI tabletop RPG.
Players speak to an AI Dungeon Master over voice; there is no text chat and no
map. The screen is a glanceable, smartwatch-level HUD. Full RPG: voice character
creation, phase-based combat, companions, gods, crafting, multiplayer. The DM
narrates, voices every NPC, enforces the rules, and runs a persistent world.
Setting: a god (Veythar) broke the world trying to save it, creating the Veil,
the Sundering, and the Hollow corruption. Greyvale is the MVP region.

**Stack**: Two languages, one database — no code crosses the boundary, only
PostgreSQL + Valkey. Python 3.14.7 (uv; asyncpg, redis.asyncio, all-async, typed)
runs the DM agent on LiveKit AgentSession: Deepgram STT → GPT-6 Luna → Inworld TTS,
plus an async worker. Everything else is TypeScript on Bun (never Node): Bun.serve
REST API, Expo/expo-router mobile client, Bun-SSR web. Bun-native APIs only
(Bun.serve / Bun.sql / Bun.redis / Bun.file), `bun`/`bunx`, never npx.
Tests: `bun test` (bun:test) for TS, `pytest` + `pytest-asyncio` for Python.
Commit fast tier: staged lint via `bash scripts/test-fast.sh`, then Proof lint and staged `commit` selection.
The environment-template inventory is a Python task in commit. The cross-language
server purification and inventory-taint suites and their agent inputs belong to land.
Every Bun task that needs the database stack runs at land, not commit.
Story Verify runs the card’s focused behavioral checks.
Story land runs Proof selection for the `land` set (including `commit`) on the merged index. PR CI owns full static
checks in two lint jobs. Sprint close owns deterministic acceptance and
Playwright. Free-patch Acceptance runs staged land then sprint selections via
`scripts/free-acceptance.sh`. The scheduled fresh super tier revalidates all
generated tasks on a dedicated clone of develop, including the scheduled native Maestro journeys. Push scans outgoing secrets only.

**Check ownership and cost (story-157, 2026-10-13).** Recorded PR #607 merge:
`67fe361ebe813e55d14a8892faa34728b95491b9`, tree
`e5c271ad1c1e13daba826d4a5e1e376591f74ac6`, identical to story head
`38fd2366`. CI run `38485112895` checks this merge. Local timings use the
same files and frozen graphs on macOS, cached Docker images and running
checkout-owned services. Other clone work and local land/sprint overlapped.
CI uses separate Ubuntu runners; its step timestamps have one-second precision
(`0` means below that resolution). Costs below name their measurement site.

| Owning tier | Leaf check / setup | Measured seconds | Explicit repeat and reason |
|---|---|---:|---|
| Commit | Staged env refusal, partial-stage refusal, shell `bash -n`, dispatch | Included in 0.56 overhead | Refusals inspect the index/worktree; not runtime tests |
| Commit | Index gitleaks scan | 0.039 | Land scans its merge index (0.059 s), a different input |
| Commit | Staged ESLint | 1.302 | CI full-project ESLint is clean-machine validation |
| Commit | Affected root / mobile / server / web `tsc` | 0.932 / 2.802 / 1.313 / 0.940 | CI checks every project, including deps-less and bypassed commits |
| Commit | Staged Prettier | 0.162 | CI checks all supported files on a clean machine |
| Commit | Agent Ruff check / format | 0.115 / 0.033 | CI `lint-python` (0 / 0 CI): clean-machine repeat; first run for deps-less or bypassed commits |
| Commit | Whole-agent pyright | 13.289 | CI `lint-python` (28 CI): clean-machine repeat; first run for deps-less or bypassed commits |
| Commit | Other Python Ruff check / format | 0.035 / 0.030 | No whole-repo Python lint lane; staged paths own it |
| Push | Outgoing-history gitleaks | Included in 0.10 hook | Index scans cover a different input; no services or test children |
| PR CI | Full root/mobile/server/web typechecks, ESLint, Prettier (`lint:ts`) | 40 CI | Commit's affected-project/staged checks provide early feedback |
| PR CI | e2e `tsc`, ESLint (`lint:e2e`) | 5 CI | First typecheck for e2e; commit does not install its graph |
| Story land / free-patch Acceptance | Scripts (`bun --env-file=.env test ./scripts`) | 0.570 land | Proof staged `land` selection; keyed proofs reused |
| Story land / free-patch Acceptance | Shared / design tokens | 3.647 / 0.031 land | Proof staged `land` selection; keyed proofs reused |
| Story land / free-patch Acceptance | Server bulk | 2.273 land | Proof staged `land` selection; keyed proofs reused |
| Story land / free-patch Acceptance | Server DB / location / terrain / invite-store | 0.275 / 0.245 / 1.768 / 2.384 land | Proof staged `land` selection; keyed proofs reused |
| Story land / free-patch Acceptance | Mobile / web | 26.936 / 0.954 land | Proof staged `land` selection; keyed proofs reused |
| Story land / free-patch Acceptance | Python non-acceptance (`test:python`, eight workers) | 88.571 land | Proof staged `land` selection; keyed proofs reused |
| Story land / free-patch Acceptance | Standalone agent imports (`agent-standalone-imports`, 573 modules, ten workers) | 51.60 fresh (2026-12-16) | Also in super; keyed on the imported agent closure and its Python pins, so unchanged agent trees reuse the proof. Pytest cannot own it: one process per run masks import-order cycles (#969) |
| Sprint close / free-patch Acceptance | Deterministic acceptance (Proof `agent-acceptance`) | 657.676 local | Proof `sprint` selection; keyed proofs reused |
| Sprint close / free-patch Acceptance | Playwright | 160.286 local | Proof `sprint` selection; keyed proofs reused |
| Scheduled fresh super | `scripts/super-test.sh`: `proof run --fresh --set super` | About 22 min (195 tasks, Mac Mini, 2026-11-24). Deployment smokes: server 162s, agent 421s, migrate 388s, media 285s, config 150s, about 7m 5s elapsed together (Mac Mini arm64, warm Docker cache, with non-native super tasks, `bfb1201a8`) | Generated tasks and five deployment smokes on a dedicated clone of develop with paid approvals empty. The installer runs it nightly at 00:30, clear of the legacy 02:00 run; installed on the Mac Mini. |
| Manual acceptance coverage | `proof_coverage_refresh.py refresh` | 707.39 local | 211 deterministic agent acceptance tasks on the free-patch worktree, with coverage.py. The measured cap is 5 cover additions per shared source and family. Nightly fresh super collects every run and updates one map-only PR from green receipts when at least 80% of tasks report, rounded up. Missing tasks retain fallback keys. Super retains its test exit status. Manual refresh requires all receipts. |
| Explicit approval | Paid acceptance / speech recognition | Not measured; approval empty | No automatic tier enables it |
| Setup | Root/e2e frozen Bun graphs, cached browser | 1.470 / 0.441 / 0.505 | Local setup installs both graphs; CI lint installs root/e2e |
| Setup | Agent/scripts frozen uv graphs | 0.498 / 0.020 | Local setup installs both graphs; CI lint installs agent only |
| Setup | Route generation, checkout authority and owned stack readiness | Included in fresh 14.50 total | CI generates mobile routes; separate job containers cannot share checkout ownership |
| Setup | Checkout migration / content seed | 0.472 / 0.844 | Local checkout setup migrates/seeds; acceptance databases replay migrations for isolation |
| Setup | CI lint-and-typecheck checkout/install/services/post-job | 22 CI | Separate runner input; steps in DATA |
| Setup | CI lint-python checkout/install/services/post-job | 16 CI | Separate runner input; steps in DATA |

Local tier totals on the recorded tree: representative commit 21.55 s; land
96.54 s; push 0.10 s; sprint 660.77 s. The representative commit's staged
paths, dependency graph and generated types are in story-157 DATA's
`evidence/final-commit-input.json`. Its first disposable probe omitted
`expo-env.d.ts` and failed loudly; that is not a completed tier timing.
Child costs overlap and must not be summed into parallel tier totals.

Fresh registered checkout setup: 14.50 s with cached images; warm setup: 8.67 s.
Ownership scripts, manifests, locks and generated-type inputs are unchanged
from their measured tree. Ownership checks and teardown remain in
`worktree-common.sh`. Focused acceptance before/after: 64 passed in
63.53/21.05 s including startup; Postgres starts 9/1, migration replays 9/7,
full seed calls 9/7. Each mutating case still gets an unseeded database;
seed rollback and catalog mutation tests keep their own seed. Read-only
signature parameters use the session seed.

The final recorded-tree sprint run passed: 636 acceptance cases, 47 paid skips
and 88 Playwright cases. Its JUnit results include all 64 card-focused cases
(seed_atomic 4, creature_catalog 4, catalog_encounter_cutover 56); those results
are reused, not rerun. Complete-lane startup counts before/after: Postgres 11/3,
migrations 9/7, seeds 9/7, LiveKit 1/0 (persistent reuse), checkout Compose 0/0
(already owned/running). Two Choir module session overrides retain their
mandatory-service prerequisite policy. The earlier direct-uv baseline lacked
REDIS_URL and failed twice (638.53 s, 634 passed, 47 skipped); its startup
counts are evidence, not a successful tier measurement. Sprint E2E setup
adds one Postgres and one Valkey start, then tears those resources down.
Setup child durations and the original CI measurements remain in story-157
DATA. PR CI now runs only `lint-and-typecheck` and `lint-python`; local Proof
selections own suite coverage and the scheduled super tier revalidates fresh.

Aliases `test`, `test:all`, `lint`, and workspace scripts expand to the leaf
checks above; they are dispatchers, not additional owners. Nonautomatic dev,
fix, maintenance, build and manually selected verification scripts are outside
these tiers; the complete package-script/CI-step inventory is in story DATA's
`evidence/inventory.json`. Product tests are retained; developer hook/runner
scaffolding is one-off evidence and never enters a regular test run. CI skips
documentation-only PRs. e2e type errors, deps-less commits and bypassed hooks
first receive full static validation at PR CI. The scheduled fresh super tier was authorized on 2026-11-16;
constraints 2 and 13 name its deliberate fresh revalidation alongside keyed
local proof reuse.

**Surfaces & acceptance**: five surfaces, each with a harness that drives it at
its boundary.

| Surface | What presents it | Harness |
|---|---|---|
| Browser | `apps/web` Bun-SSR React app | Playwright — `e2e/specs/web-*.e2e.ts` |
| Automation | Expo/React Native mobile app | Maestro — `apps/mobile/.maestro/` flows + `scripts/maestro-acceptance.ts` |
| HTTP/WebSocket | `apps/server` Bun.serve REST; LiveKit token + data-channel endpoints | bun:test server suites |
| Message-event | Valkey/Redis `async_worker.py` polling loop | pytest — `test_ops_async_reset_runbook.py` |
| CLI | Product: `agent.py dev`, `async_worker.py`; developer: pre-commit (Proof commit), pre-merge-commit (Proof land), pre-push, sprint (Proof sprint + Playwright), test-fast.sh, test-all.ts, free-acceptance.sh | Product pytest; developer entry points use disposable dispatch/failure scaffolding, recorded then removed (constraint 3) |

The scheduled super tier runs launch and auth-form on both platforms, splits
the other eight Android-tagged flows and swaps them each local night. Inventory
refresh and resume stay together. All journeys use the task-owned API, Metro,
Postgres, Valkey and LiveKit. The super log reports the last pass per platform
and fails the run for a pass older than 48 hours, or none within 48 hours of
the journey's first listing. Native
transport alone captures a real microphone marker through BlackHole, so it is
its own task, `native-microphone`. The other journeys run on any Mac with the
simulator. The microphone task routes only its simulator input and restores it on exit, preserving Mac
defaults. Scheduled Choir uses authenticated probe turns and verifies real
native gameplay delivery and checkpoints.

A story's ACs must be executed by the surface-driving test named in its Verify.
The `native-maestro`, `native-microphone` and `native-android` tasks belong to `super`. The iOS tasks require a logged-in macOS GUI session and the clone's simulator. The first native
task in each scheduled super run builds the dev client. The other task installs the
same cached build. Each drives its flows against its own API, Metro and provider
services. The super log
reports each flow, and the provider checkout retains JUnit and simulator
artifacts under `flake-artifacts/native-maestro-*/<task>/`. Android uses the checkout's
headless AVD and runs the flows tagged `android`.

The real-LLM acceptance lane is deliberately excluded from `test:all` (ADR 0003,
API cost). Paid `real_llm`, `openai_real_llm` and `live_voice` lanes require
separate concrete per-run human approval; push or sprint-close is not approval.
Owned deterministic LLM/STT/TTS seams may prove command transport and mechanics
without certifying paid speech-recognition accuracy.

**Layout**:
- `apps/agent` — Python DM agent: LiveKit voice agents, OpenAI strict tool calls,
  `@function_tool` toolset,
  `rules_engine.py` (pure deterministic math, zero IO, no LLM), `async_worker.py`
- `apps/server/src` — Bun/TS REST API: auth, character, activities, LiveKit
  tokens, image-gen, push, email
- `apps/mobile/src` — Expo client: HUD screens, zustand stores, LiveKit voice
- `packages/shared/src/entities` — shared TS entity types/schemas
- `content/` — JSON entity files seeded into the DB (SSOT for game content)
- `docs/` — canonical design docs; **start at `docs/INDEX.md`**, the section-mapped
  catalog. Never read a whole design doc; jump to the line range.
- `docs/milestones/` — per-phase milestone docs with AC checkboxes; `README.md`
  carries the phase status table and dependency graph
- `docs/decisions/` — ADRs. 0003 acceptance cost, 0004 tool scaling, 0007 verb/stage/resolve
- `e2e/specs` — Playwright specs; `scripts/` — `migrate.ts`, `seed_content.py`

**Conventions**:
- Engine tests use `games/fixture` through Python's `fixture_pack` selector
  or TypeScript's `fixturePackFile` helper. Shipped-pack acceptance may name
  real ids and checks row properties instead of counts or full rosters.
  `packages/shared/src/entities/god_synergy_clauses.test.ts` is a shipped-pack
  acceptance test. A test that walks every row of a pack catalog (a
  `pack_file(...)` catalog read in full) certifies authored content and keeps
  `pack_acceptance`. Fixture kit rows are copies of shipped rows, and no check
  compares the two, so the same walk on the fixture pack is blind to shipped
  drift. Each fixture-migration plan lists every such walk among its files. The
  walk's red comes from mutating a shipped row (retro #932: the no-save
  hostile-ability walk, fixer d42dbdec).
- **spell-core-pilot — public core and IO shell.** For every card, choose the
  public behavioral boundary before replacing tests. Put deterministic
  decisions behind plain-data APIs that take loaded facts and explicit rolls.
  In the spell pilot this boundary decides admission, generation, Focus,
  concentration, cast packets, ward modifiers and Hollow Echo selection.
  Check the core's import graph in Acceptance. Start the agent's Python with
  `-I`, explicitly add the agent source directory to `sys.path`, and import
  the core in that fresh process. Fail if any loaded module in `sys.modules`
  has a top-level name in `livekit`, `asyncpg`, `redis`, `valkey`, `db`,
  `game_events`, or `session_data`, or one starting with `db_`. This catches
  infrastructure reached through another module. The shell loads the catalog,
  library, target, terrain, racial and patron facts, enforces actor ownership
  and transactions, obtains rolls, invokes the existing condition, item,
  healing and patron policy owners, persists results, synchronizes member
  mirrors and publishes after commit.
  Drive extracted decisions through the public core. In Acceptance, walk the
  core tests' Python ASTs and reject any `ast.ImportFrom` whose imported name
  starts with an underscore followed by a lowercase letter. Check
  `alias.name` so dotted modules, parenthesized imports, local imports and
  renaming with `as` all receive the same check. Keep boundary checks for
  loading, ownership, rollback and publication order. Before deleting a test,
  map its behavior to a kept check and show that check
  red under the deleted test's fault. When the deleted row drove the shell,
  inject that fault at the shell's side of the core boundary: replace
  each argument the shell supplies to the core, and each plan field it applies,
  in turn with a type-valid neutral value. The kept red must come from a
  registered row, not a core row. Record the red from the product's receipt,
  state, packet or event. Keep separate policy coverage when composition leaves
  a gap. Inventory producers, consumers, imports, partials and expanded keywords
  across families. Use the existing harness, mock owned IO at the boundary and
  feed real inputs to
  pure functions. Remove uncalled seams and keep verification scaffolding out
  of regular runs (Constraints 1, 3, 10). For each added test, name the defect
  it alone catches; stop for review when one cannot be named. Track setup and
  proof runtime (Constraints 2, 13).

  Each recorded reading names the commit it was taken on. A Measure card's
  Acceptance checks the live tree's reading against thresholds (below the
  baseline, or at or under a target), never against a recorded string.
  A delta or budget gate in Acceptance compares against a
  pinned full commit hash, never a branch name, `HEAD~n` or
  `git merge-base HEAD <branch>`. Those move with HEAD, so a gate can end up
  comparing HEAD with itself.

  The pre-pilot tree `c8d480c2` read
  `spell tests=9526 code=1949 ratio=4.89 coupling=231` and
  `distance=53680 ratio=2.66 coupling=5854`. The final tree `df5ef2c3` read
  `spell tests=8714 code=2154 ratio=4.05 coupling=73` and
  `distance=52511 ratio=2.64 coupling=5637`. Both count tracked agent Python,
  with `/tests/` marking tests and fixtures. The spell scope takes basenames
  matching `_?(test_)?spells?_`, plus `spells.py` and `test_spells.py`.
  Coupling counts MagicMock and AsyncMock calls plus AST `ImportFrom`
  statements that import a private `_name`. Headline distance is test lines minus
  twice production lines, floored at zero.

  In the spell scope, tests added 391 and deleted 1,203 lines (−812),
  and production added 408 and deleted 203 (+205). Across agent Python,
  tests added 629 and deleted 1,588 (−959), and production added 492 and
  deleted 387 (+105). Distance fell by `959 + 2 × 105 = 1,169`. Sprint
  review made the cast shell the one owner of target-id syntax and removed the
  core's copy and the `tool_ids` module made for it. Extraction
  moves decisions between files, including across the spell-prefix boundary.
  The cleanup alone removed 20 net test lines and 13 net production lines,
  increasing distance by 6 from the effects-core checkpoint. Across
  `apps packages`, the full pilot added 1.28 test lines per production line.
  The cleanup alone added 41 test lines and 8 production lines (5.13×).
  The lead accepted it: those lines retarget existing rows from a patch of
  our own pure function to real state, and test existing dart resolution.

  The three extraction cards removed 85 test definitions, including one
  rename, and added 20. Their replacement maps account for behavior and
  parameter rows. A fake racial catalog assertion was dropped. The Vaelti
  advantage decision has a core red, while authored content supplies no
  advantage lookup value to exercise the shell branch. The extraction
  checkpoint added 594 test and fixture lines across 85 removed definitions,
  or 7.0 lines per definition in aggregate, including wiring and added
  coverage. The archived core and boundary fault logs account for 106
  failed runs across 83 mapped definitions, about 1.28 runs per definition
  before separate rechecks. Shared tests and faults make this a group cost.
  The timed core-only batches account for 93.94 pytest seconds, about 1.13
  seconds per mapped definition. Boundary runs, provider lifecycle, baseline
  runs and rechecks have separate timings in the story evidence. Some
  historical timings are unavailable and no person-time was measured.

  Before rolling out to another family, establish its baseline, public
  boundary, real producers, consumers and lifecycle exits. Use a focused
  boundary Acceptance and preserve the deletion-to-kept-red map. See
  `zhael-core` for the Zhael rollout. Patron needs loaded
  content and entitlements alongside durable gift and choice effects.
  Multiplayer needs acting-member ownership, departure and restored state.
  Craft needs recipe, inventory and resource transitions with transaction
  receipts. Combat needs resolution phases, recipients, held and reaction
  routes, and working-state and database mirrors. Apply the one-producer,
  cross-language and Fate mirror rules where they reach those behaviors.
- **zhael-core — deterministic decisions and lifecycle boundaries.** Use the
  public, plain-data cores for the deterministic rules and drive lifecycle
  behavior through the registered tools and shared party harness.

  | Core | Decisions | Shell responsibilities |
  |---|---|---|
  | `kismet_fate_core` | Candidate eligibility rules, offer and actor admission, accepted-choice rules, legacy and current use-state validation, availability and reroll spend decision | `kismet_fate` loads patron content and entitlements, authenticates actors, locks and persists spends, obtains rolls, runs callbacks, settles held offers and publishes events. |
  | `kismet_foretold_core` | Skill and difficulty validation, admission from entitlement and NPC facts, disposition-bound DC and next-check effect | `kismet_foretold_words` and `social_tools` load player, NPC and disposition facts, insert and compare-and-clear the ledger binding, settle immediate and Fate-held checks, and own transactions and publication. |
  | `kismet_unravel_core` | Opening and checkpoint admission, untouched-opening and pocket comparisons, player and inventory restore plan and resonance calculation | `kismet_unravel_fate` locks and reads rows, adapts party and departure state, uses the existing oath and spend policy, applies the plan, captures checkpoints, synchronizes working-state mirrors and publishes after commit. |

  Shell coverage proves the ordering of IO, authenticated ownership and
  integration with existing policy owners. Attack, save, authenticated guest
  skill and death-save receipt coverage uses shared setup and party lifecycle.
  Keep distinct reds for continuation, rollback, exclusion, reload, departure
  and restore at the boundary that owns each outcome. Reuse the shared harness
  and map every deleted check to a kept receipt, state or event red. Zhael tests
  script dice through the `rolls` fixture. Four direct-random patches remain until
  their producers migrate. In `_kismet_fate_exclusions.py` they patch
  `combat_maneuver.random`, `combat_reaction_contest.random` and
  `experimentation.random`. In `test_kismet_marshal_rally_guards.py` the target is
  `combat_reaction_contest.random.randint`. See the migration inventory in
  [ADR 0009](../docs/decisions/0009-roll-source.md#direct-random-cutover-candidates).

  | Reading | Commit | Zhael tests / code | Zhael ratio / coupling | Agent tests / code | Headline distance / ratio / coupling |
  |---|---|---:|---:|---:|---:|
  | Before | `3d5b8b6523db53198201d3785732eb44a9a744f9` | 6799 / 672 | 10.12 / 46 | 215867 / 81678 | 52511 / 2.64 / 5637 |
  | After | `a52ad34530728398a19b7049ac74a31cd16a4ae7` | 6816 / 915 | 7.45 / 41 | 217632 / 82713 | 52206 / 2.63 / 5638 |

  Count physical lines in tracked agent Python, with `/tests/` marking
  tests and fixtures and basename pattern `_?(test_)?zhael` defining the family.
  Use the spell-core-pilot coupling and headline distance measures. The three
  core modules brought a net increase of 243 family code lines. That larger
  denominator lowered the ratio despite 17 additional family test lines.
  Family coupling fell by 5 and the family ratio remains above 2×. Headline
  distance fell by 305 and headline coupling rose by 1 across an interval
  that also includes merges from develop.
- New tests script rolls through the `rolls` fixture and never patch a module's dice or random name.
  For example, `with rolls({20: [1, 19], 8: 4}): ...` scripts two d20 faces
  and repeats 4 on every d8 draw. Consume every queued face within the scope.
  For direct-random migrations and explicit `rng=` precedence, see
  [ADR 0009](../docs/decisions/0009-roll-source.md).
- **One producer, no hand-built copies** (human 2026-11-28, lessons L15 and
  #848). When a card makes one production path the only producer of a state
  (departure, a mid-fight join, a reaction twin), its plan searches the tests
  for code that builds that state by hand (`party.members =`, participant
  copies, faked entitlements). Each hit moves to the production path, or is
  deleted together with the branch it alone guards. A bug's red is reproduced
  through a production producer before the bug is filed: #840 was filed, fixed
  and closed on a deep-copied joiner that no real join produces.
- Python agents live in `apps/agent`; content seeding uses the separate `scripts`
  uv project. Other services use Bun/TS. State crosses languages through the DB
  and Valkey, never shared code.
- **Deterministic mechanics.** The rules engine is pure functions. The LLM decides
  *when* to invoke and *how to narrate* — never the math.
- **DB is the source of truth, not the prompt.** The agent re-queries every turn.
- **Audio first.** Every feature must work eyes-closed. Client displays
  server-pushed state only — no game logic, no maps, portraits, or text dialogue
  trees. (The Hollow intentionally violates the audio rules — wrongness by design.)
- Agent tools follow ADR 0007: a small fixed verb vocabulary with typed nouns as
  parameters. Consequences are tool-less Resolves; audio rides the location Stage.
  New content must not add tools — the strict-20-per-agent ceiling is ADR 0004.
  Adding, removing, or renaming a verb means grepping importers **and** the
  verb→agent registry assertions in the acceptance VERB_PRESENCE tables; those
  are not import-linked and only go red in the slow acceptance lane.
- New tools need docstrings — the LLM reads them to decide when to call.
- Third-party sources live under `apps/agent/.venv` and `node_modules`; open them
  BY PATH. Never search from `/` — scope every search to the repo and exclude the
  dependency trees. (sprint-046: a reviewer ran a whole-filesystem walk to find a
  file whose path it had already been given.)
- Ventriloquism: `[CHARACTER_NAME, emotion_hint]: "dialogue"`; untagged is the
  narrator. `CHARACTER_NAME` must be a `character_id` row in the pack's
  `voice_registry.json`, which the agent loads from the seeded database at startup
  and which supplies `inworld_voice` and `rate_offset`. An unregistered tag silently
  falls back to `DM_NARRATOR`. An NPC's `voice_id` must equal a registry row's
  `character_id`; content check enforces it.
- Client sound ids are content-registered aliases: `content/combat_sounds.json`
  and `content/action_sounds.json` map an id to a bundled stem, loaded by Python
  and `sound-registry.ts`. A card adding an id or a new publish site names
  `tests/acceptance/test_m22_audio_completeness_capstone.py` in Verify.
- When a card changes a state transition or names a hazard in one (a binding
  split into two roles, a round or phase advance), its plan lists every
  consumer of that transition on each settlement route (immediate and
  Fate-held). For each consumer on each route, it names a case that crosses
  the transition; for a binding split, the fixture gives the property under
  test to only one role. A hazard named for one consumer is a prompt to
  inventory its siblings (aelora-bases guardian-intercept review-1 F1;
  paladin-oaths state-lifecycle F1: wrap-listed death saves scored after the
  deadline lapse; #824).
- Plan review traces each value or transition a card stores, and
  writes the trace as a table in the plan (lessons #836, L37; human 2026-11-28).
  For each stored value, list every writer, reader and clearer as file:line,
  found by grepping the value's key repo-wide, on every route. Recheck the table
  against any writer or clearer that an earlier card or a lead fix in the same
  sprint added. Where a writer changes a player's state, including a write
  triggered by another actor's call, the table names the DM-facing response that
  tells that player, and each such route gets one case that checks what the DM
  is told (merchant-purse consignment expiry F1; shop-stock state-lifecycle F1;
  traveling-merchant state-lifecycle F1, a category copied from a spread pool).
  When a card moves a value's owner to a content row or table, the writers
  include session start and reconnect hydration, and one case resumes at a
  non-default row (content-contract state-lifecycle F1: resumed sessions ran at
  corruption 0 while the DM was told 2; #901).
  When a card moves a fact into a content field, the table also lists every other
  catalog or column that states or constrains the same fact (for errand frames,
  `errand_templates.blocked_companions`). It names the content-check reference in
  `scripts/content_agent_catalogs.py` that ties them, and that reference has a
  committed `test_seed_atomic.py` red. A `pack_acceptance` walk does not count,
  because it runs on the shipped pack alone (lesson #939, L75: loot
  `stolen_from` shipped with no validator in fence; errand-frame coverage lived
  only in a shipped walk in escalating-guidance).
  When a card adds a schema that refuses stored-row state at read or publish
  time, the writer column also lists every test site that writes that table.
  Find them by grepping every write to the table under `apps/agent/tests`:
  `INSERT INTO <table>`, `UPDATE <table>`, `data = data ||` and `jsonb_set` on
  it. A search for the event constant or the shared helpers is not enough. The
  card's Acceptance names each acceptance file's task the grep finds (lessons
  #982 and #984, L141 and L35; session-init: test_m44_death_system_capstone's own
  `INSERT INTO players` seeded a partial row that no other inventory found, and
  only the sprint hook caught it).
  For each path that takes the value's owner off the clock that
  would clear it, the plan names one case. These paths include settlement exits
  (hesitation, miss, concealment, a fallen target, a second reactor), departure,
  absence from the settling party, a refresh by another producer, and a
  checkpoint restore. A lead-written exit list names only the exits the lead
  already knows about (lesson #813; dead-reactions state-lifecycle F1 and F2;
  spell-conditions state-lifecycle F1 and the off-site rest ruling;
  hostile-conditions review-1 F1).
- Combat state that mirrors a DB row, such as the Quick Fingers pocket
  mirroring inventory, must rewind together with that row under
  `kismet_unravel_fate`, or Unravel Fate must refuse the rewind. A card adding
  or moving such a mirror names in Verify a case in
  `apps/agent/tests/test_kismet_unravel_fate_guards.py` that changes both stores
  within the rewound round. Sprint quick-fingers shipped the pocket mirror
  without such a case and silently duplicated items across a rewind
  (fixed in 419ab22d).
- After editing a milestone checklist, run `python3 scripts/doc_index.py --write`
  to regenerate the README and REMAINING counts and the documentation index.
  The commit hook's Proof selection validates all three files.
- A card's `Files` is a slate-time estimate. Land never compares it with the
  diff: "unreviewed" in a merge body means commits after the last review, not
  files missing from `Files`. Don't extend `Files` in plan review or ask for it
  at close. Extend it only when the sprint fixer must pick that card's
  Acceptance (it runs each card whose `Files` it touched).
- pytest collects only `test_*.py`. A pin module named otherwise (e.g.
  `creature_spec_pins_*.py`) may hold DATA a collected test imports, never test
  functions: sprint-062 story-130's pins ran only through its Verify, so no tier
  would have caught a later card breaking them.
- A sprint-header rule that a LATER card's walk enforces binds the card that
  AUTHORS the data too: name the check in that card's AC. Sprint-062: story-132
  authored three Hollow troops with one shared `vulnerable_to`; the header's
  pairwise-distinct rule surfaced only at story-133's plan review, after sign-off.
- DB changes ship as migrations; `content/*.json` changes require a reseed, or
  strict loaders fail server startup.
- Content is written for the ear: short sentences, sound and smell before sight.
  Descriptions ≤3-4 sentences, NPC speech ≤1-3.
- Python files target ~300 lines, 500 hard cap; split by single responsibility.
- Run `ruff format` on changed Python before committing — pre-commit checks
  formatting (not `--fix`) and blocks.
- A story hands back a COMMIT that passed the commit hook, or a handback that
  names the failing hook and quotes its output. "Typechecks passed" with no
  commit is the false green constraint 1 forbids (sprint-046 story-010: pyright
  had 7 errors the report called green).
- Latency budget: 1500ms end-of-speech to first audio. Stream everything.
  Cost: cache system prompts; flag anything that raises token usage (`cost_model.md`).
- Branching: trunk is `main`. It is NOT PR-protected — queried 2026-09-04:
  `branches/main/protection` 404s ("Branch not protected"), and the one active ruleset
  (`safety`, `~DEFAULT_BRANCH`) carries only `deletion` and `non_fast_forward`. No rule
  requires a PR or a status check, so a fast-forward push to main would go through.
  (`branches/main` still reports `protected: true` — that flag means "some ruleset
  applies", not "PR-gated"; don't read it as a wall.) The branch discipline below is a
  CONVENTION the xp release model enforces, not one the host enforces; don't cite
  "protected" as the reason for it. Work lands as first-parent merges of
  `paulingalls/sprint-*` / `story-*` / `free-*` branches. `.githooks/pre-push`
  scans outgoing secrets for every ref without starting services. Story land
  runs Proof selection for the `land` set on the merged index. PR CI owns full static checks in two lint jobs;
  `.githooks/sprint` runs Proof `sprint` selection (including Playwright) at sprint close on the
  trial-merged integration tree. Free patches run the outgoing secret scan
  plus focused card Acceptance at the affected behavior/integration
  boundary on the trial-merged tree. Every free card's Acceptance ends with
  `bash scripts/free-acceptance.sh` (staged Proof `land` then `sprint`
  selections), followed by the two PR lint jobs before merge. Direct
  trunk pushes are not the release workflow. Do not repeat an identical broad
  suite on an unchanged tree during review without a concrete uncovered behavior. On a gate
  failure, read repo-root `flake-artifacts/` before calling anything a flake.

**A falsifier is a path into a moving tree, and nothing re-checks it until it
fires.** So it must run BEHAVIOUR — a test FILE or DIRECTORY, or a call — never
a grep of the fix site's text, and never a `-k` filter. A `-k` that matches
nothing exits 5, read as RED over healthy code: `3aea2529` at sprint-048's close,
and `1ffd99cf` at sprint-049's after story-030 renamed a test class. A text grep
reds the moment a correct fix moves the code: `b8b869ae` went red when story-029
put the payload in a builder. When a change MOVES or RENAMES a test file or
class, grep `work.md` for the old name and re-resolve every record pointing at it.

**Constraint case law** — the incident each `.xp/constraints.md` item was
written against. The rule is the wall; this is why it is where it is. Cite the
item number, not this section.

- **4 — file cap.** Two reviewers spent a round arguing about `content/*.json`
  before the human ruled authored data exempt (2026-09-04).
- **6 — fail fast, fail loud (tolerance).** Sprint-048's narration normalizer
  coerced the shapes I had seen and let its `else` absorb every shape I had not,
  so an errand "resolved" in silence.
- **retired 5 — falsifiers (rule removed in 0ca3f345; see "A falsifier is a path
  into a moving tree" above).** Four red at the sprint-052 close: three
  grepped a name the fix had put elsewhere or in camelCase, one debt's polarity
  was inverted.
- **7 — name the producer.** Twice in sprint-045 we shipped a gate keyed on a
  token nothing produced: a reaction `window` the DM had to guess among 9.
- **8 — a cross-language AC names both sides.** Sprint-051 lost three land
  rounds to pins outside a card's directories. The acceptance clause is
  sprint-053's: a combat declaration or band card whose only lane is
  `test:all` ships untested against the harness.
  Rewritten 2026-11-28 (human) from "mirrored in Python and TypeScript" to
  one owner per rule: 29 same-named modules had been written twice, and
  `action_contracts` changed on both sides in 14 of 14 commits.
- **9 — replacing a literal means an inventory.** Sprint-046 story-008 excluded
  four `companion_kael` sites without grepping; the reviewer found sixteen more
  on the session path.
- **10 — someone else's contract.** Sprint-047: a schema walk went green while
  the live API refused three agents, and a `MagicMock` invented every attribute
  production read (again in sprint-051). Sprint-048 added the PARSING side — we
  read the model's narration `segments` assuming dicts, and it sent a bare
  string. ADR 0004's strict ceilings are the gameplay agents' toolsets;
  narration's one tool was accepted strict the day we finally asked (sprint-050).
- **11 — code claims.** Sprint-048: four lead assertions taken from a
  DESCRIPTION were wrong, one stating `reactions_available`'s polarity backwards
  from its name. Sprint-053: five CARD claims were, including a `Verify:` naming
  a test file that does not exist — pytest exits 4 and nothing reds.
- **12 — a failure that recurs is a defect.** The training midpoint judge red in
  sprints 48, 49 and 50, about 40% of pushes, each run shrugged off alone; the
  cause was the DM paraphrasing the resolved state away, one prompt line.
- **retired 12 — absence and floors (rule removed in 0ca3f345; the nearest
  current item is 3).** SPRINT 54 CAUGHT SEVEN
  VACUOUS GUARDS WITH THIS RULE, five of them inside cards written to fix a
  vacuous guard: 062's
  `half_on_success` check (deletable on either side, all 16 Python and 95 TS
  tests green, because every fixture row carrying the flag also carried damage);
  067's parity pin (mage and warrior of eighteen archetypes); 055's declarability
  pin (2 ability rows of 145); 081's parity walks (green with
  `content/spells.json` DELETED); 084's walk (the declare gate short-circuits and
  ACCEPTS what it cannot resolve, so for 11 spell-backed rows it ABSTAINED and
  the walk scored abstention as agreement); 088's armor gate (deletable — the one
  test reaching it with 0 damage equips no armor, so `_find_equipped` returns
  None and hides it); and 086, where tightening the ownership test DRAINED the
  neighbouring `p.type == "player"` check — deleting it left all 7127 Python
  tests green, though it redded at base. A floor must also be REACHABLE: a card
  refresh caught me writing one (`shorter than content/archetype_abilities.json`)
  that `query_info` can never meet, since it emits only the caller's
  class-and-level rows.
- **retired 12, earlier.** Sprint-053's review:
  story-078's producer tripwire walked `archetype_abilities.json` only, so
  `content/spells.json` was walked by nothing; story-058's tripwire stayed green over an EMPTY corpus
  (`parents[4]` -> `parents[3]`); story-080's repo-wide line cap was vacuous
  against its own relocation, because `os.walk` over a missing directory yields
  nothing.
- **3 — guard fault injection (amended 2026-10-10).** Sprint 67's slate asked for
  a committed test of the land hook and of the Luna probe script; both would
  have run on every push.
  Human: tests of tests are fine while building them, not in the regular runs.
  Three meta-tests in the line-cap and strict-budget files were deleted (869e5222).
- **3 — guard fault injection (per condition, human 2026-11-19).** In sprint
  patron-passage, Veilstep's guards went green twice with half of them deleted:
  `ally_continuation or held_actions` (story review; only the first operand had a case) and
  `beat == "resolution" and queued` (sprint review; every case ran at the
  resolution beat). Each time the executor's fault injection had removed the
  guard whole, so one red seemed to cover all of it. A guard with several
  conditions is fault-injected once PER CONDITION: drop each operand on its own,
  and each drop needs its own red.
- **3 — guard fault injection (product-output red, human 2026-11-26).** In sprint
  hollow-finish, story-architect-strongest-picks' rider probe
  (`evidence/baseline-rider.log`) checked that held electives resolved by reading
  `r["resolved"]` from the same harness report it was meant to validate. A plain
  weapon swing counted as a landed technique, so with the rider code deleted the
  probe stayed green. That false green underpinned the Architect's tuned HP, and
  it survived executor and story review. The sprint review's test-vacuity angle
  caught it, and `aefe14ec` now counts techniques from the attack receipt. A
  fault injection's red must come from the product's own output: a receipt, a
  row, a packet or an event. A count or report the test or harness builds for
  itself does not qualify.
- **3 — guard fault injection (shared rule, 2026-12-09).** In roll-source and in
  content-contract, plan review called a guard's red handback-only evidence. In
  content-contract the guards were NPC alias admission and the world-clock
  operands. Both guards shipped with no committed red until story review (#900).
  A rule that a checker or build gate shares with a runtime loader or startup
  admission is a product guard. Each silent operand needs a committed red at the
  runtime boundary. A sprint ruling about the gate's own reds does not cover it.
- **3 — guard fault injection (own diagnostic, 2026-12-15).** In
  one-owner-activities, `test_craft_blessing_guards`' REST null-tier row
  asserted only a 500. A later `async_activity` schema produced the same 500, so
  migration 091's JSON-null arm lost its red, and only the sprint test-vacuity
  angle caught it (#919, L138). A refusal guard's committed red asserts the
  guard's own diagnostic, its message or SQLSTATE. A bare status, an absent row
  or an exception class that another layer can also produce does not count.
  This is a rule for writing the test, not a new review duty.
- **2 — tests cost what code costs (ratio, human 2026-11-20).** In sprints
  patron-last-stand and wildmothers-wrath, Dawn's Embrace's and Wildmother's
  Wrath's new tests ran about 3x their new production lines, and each story reviewer asked the lead
  how to count. Those tests drove the existing shared damage path through the
  registered tools: lock and rollback, receipts, falls and boss protections.
  The basis is lines added (human 2026-11-28, superseding 2026-11-20's
  "existing code a new boundary test runs through"): `git diff --numstat
  <base>..HEAD -- apps packages`, test and fixture lines against the rest.
  Reviewers still cut duplicates under Constraint 1. Sprint encounter-facts (notes `c8f59dee`,
  `5043e1fb`) still ran over after that count: the death-save heal test was 169
  lines against about 50, and Focus renewal was 442 against about 95. The lead
  accepted both, on three conditions: each case is the only red for a distinct
  fault injection or covers an AC; the harness is shared; and duplicates are
  still cut. An AC case is not waivable, but citing an AC exempts no test that
  fails those conditions.
- **13 — wall clock is a quality budget.** Same day: story land gained the fast lane (~45 s) while
  acceptance stayed at sprint close, because land wall clock bounds the sprint.
  Human: efficient tests, harness and tiering keep wall clock down without
  lowering the bar.

**Story review drops each operand** (lessons #812, #776; human 2026-11-26). The
plugin's reviewer (1.17.1+) builds the operand inventory from the range diff.
Locally, operands also include the predicates inside SQL strings the
diff adds or changes (WHERE terms, ON CONFLICT keys, IS NOT DISTINCT FROM
terms) as well as Python and TypeScript conditions (fence retro, #869; human
2026-11-28). The plan review's and the handback's operand lists are inputs, not
the inventory. For
each operand of a new product guard that Constraint 3 fault-injects in the story
range, the story reviewer drops
that operand alone on a scratch copy and runs the card's Acceptance tasks. A
silent or corrupting operand with no committed red, reached through state real
setup can build, is a finding; a loud operand's red belongs in the handback
(Constraint 3). An executor's or lead's claim that
the operand is unreachable does not settle it: dead-reactions sprint test-vacuity
F1 was such a claim, and a committed fixture disproved it. The same applies on
the test side (lesson #864): when a handback or review credits a test parameter
or setup step with an AC clause, the reviewer makes that setup a no-op on a
scratch copy and reruns the case. If it stays green, the clause is uncovered,
and that is a finding (spell-core-pilot; traveling-merchant test-vacuity F1, the
offline-owner row). Restore the sources afterwards and leave `git status` clean.

When a card's guard certifies a claim stated in words ("cannot grow", "loads no
infrastructure", "imports nothing private"), the plan names at least one
sequence of ordinary edits that violates the claim, such as deleting an existing
violation and then adding a new one, or spelling the same violation differently.
Plan review runs the sequence on a scratch copy of the pre-change tree through
the guard's committed tier and records the result, whether it passes and exposes
the gap or fails under an existing guard. The executor records the red against
the new guard in the handback. Story review reruns the sequence. Restore the
sources after each run. Operand dropping covers conditions present in the diff
and misses a comparison that was never written. In lesson #876, the
spell-core-pilot import walk and the zhael-core regex were narrower than their
rules, and the roll-source dice-patch ratchet let a new patch through after a
deletion kept the count within the ceiling. The architect-rolls card already
used this practice by naming a premature or extra draw that the old patch
absorbed.
When the claim names kinds of terms (companions, regions, subtitles, gods), the
plan lists every kind the claim and the card title name, each mapped to its pack
source. The ordinary-edit sequence adds one real authored term from each kind
that the guard's input set lacks. A spelling variant of a term the guard
already covers does not count (lesson #914: the prompt census passed companion,
region and subtitle names after story review ran only spelling variants).

**Handback contract** — what a story owes before it is handed back. Sprint 54
lost review rounds to both halves of this, five times.

- A negative control's red must come from applying the
  real effect at the excluded site and seeing the asserted outcome change.
  Injecting a field or marker, or forcing a roll that saturates the outcome,
  does not count (sprint orenthel-and-nythera-edges F1/F2, fixed in b71e05f0
  and 0d54d2db).
- RUN THE CARD'S `Verify:` AND SAY YOU RAN IT. story-085 was handed back with a
  RED Verify (6 of 7 cases failing) and a tests-only diff — the production fix
  was never written, and nothing in the handback said so. A red Verify is the one
  state a story cannot be handed over in.
- RUN EVERY FOCUSED VERIFY THE CARD NAMES. Acceptance-related cards name a
  relevant acceptance test in Verify. Whole real-LLM acceptance runs at the
  comprehensive release gate.
- VERIFY THE AFFECTED CONSUMERS, NOT THE WHOLE REGRESSION SUITE. When a shape,
  field or event order changes, inventory its consumers and name focused checks
  in the card. Story tier is static; broad regression runs only in the full tier
  once at sprint close (human 2026-10-01). After a repair rerun affected checks;
  repeat mutations only when their guard or proof changed.
- RUN `bunx proof run --set land` IN THE WORKTREE BEFORE HANDBACK, after the
  last commit, and quote its summary line. It is the selection story land runs,
  keyed to what the diff can break, so land reuses its proofs. Sprints
  first-episode and bill-and-edges each lost a land to a red only this
  selection caught (a console-mode `ctx.job` of None; a test fake rejecting a
  new keyword).
- `Acceptance:` IS ONE SHELL COMMAND, run from the repository root: no prose,
  no commentary, no bare `bunx playwright` (e2e goes through
  `bash scripts/test-focused-e2e.sh <spec>`). A reviewer that wants to explain
  a check writes it into Context or AC. Sprint bill-and-edges lost a start and
  a land to an Acceptance line a slate review had turned into prose.
- Native XP CLI jobs do not wake the lead on completion. Keep the active turn,
  save each terminal session and log path, and poll handoff state, log age and
  child liveness about every 45 seconds. Inspect a stopped job's actual cause
  before choosing amend, direct review or resume; a stale marker alone is not
  evidence that the current job stopped.
- TESTS BUILD ON THE HARNESS, AND EACH EARNS ITS PLACE (human 2026-11-28,
  sprint reaction-spells; 2x line stop replaced by Constraint 2 per human
  2026-11-28). New tests use the existing harness helpers; a new driver or
  helper needs two cases that use it. A loud operand's red goes in the
  handback, never a committed row, whatever a lead ruling says. An executor
  that cannot name the defect an added test alone catches stops and reports
  before handback; it never compresses tests to fit.
  Spell-shield-of-faith reached 3.51x through a 215-line bespoke driver, and
  departed-member-leaves-fight packed rows into a string DSL; each cost a
  cleanup card.
- IF A COMMAND WILL NOT RUN, SAY WHICH AND WHY in the handback. A phantom red
  from the wrong command is worse than a missing run: story-087's handback
  claimed "infrastructure contamination" from 3 failures that `bun run
  test:server` excludes by design — the tree was green and the command was wrong.

**Checkout-owned local infrastructure**: `scripts/worktree-common.sh` is the one
authority used by bootstrap, Bun and Python test startup, and teardown. It hashes
the physical common Git directory for clone identity and the checkout Git
directory for checkout identity. Linked project names and default port offsets
include clone identity; the primary naming convention remains unchanged. A
validated `WT_PORT_OFFSET` may resolve a local collision, but never establishes
Docker ownership. `.env` is a request: its project and URL endpoints must match
the checkout before any reachability probe or Compose operation. Existing port
keys, when present, must agree; older primary files may derive absent port keys
from their coupled URLs without being rewritten. The Bun and Python adapters
also submit their actual runtime `DATABASE_URL` and `REDIS_URL` to this shared
authority. Port inspection errors and readiness ownership refusals fail
immediately. Compose resources carry clone and checkout labels. Resource
ownership permits metadata inspection and intentional teardown; connection
authority separately requires exactly one running checkout-owned service to
publish the selected loopback endpoint. A stopped owned volume is not proof of
the process listening on its former port. Missing, mixed, foreign, unreadable,
or legacy labels fail closed without adoption or deletion during checkout teardown.
Back up and migrate or remove legacy data manually. Sweep discovers Compose
projects and acceptance-labeled containers through this clone's exact label.
It reads every member of each discovered project to check for mixed ownership.
It deletes only consistently labeled stale checkouts from this clone.
If a resource's label read fails, sweep skips it only when a successful fresh
enumeration of its resource kind, scoped to the project or clone, no longer
lists it. Sweep also skips a
Compose project whose resources all vanished. Missing, mixed or malformed
required ownership and unreadable labels on a present resource abort before
deletion. An empty combined owned inventory or failed enumeration also refuses.
An unavailable registered worktree blocks sweep, including
locked worktrees on unmounted volumes. Remove or prune only registrations known
to be abandoned before sweeping their resources.
The sprint hook invokes only Proof. Its E2E provider owns seeded Postgres and
Valkey; each E2E task clones the template and runs in the single E2E port lane.
Acceptance uses its separate provider concurrently at the default job limit.
The E2E runner preserves failed logs and test-results under flake-artifacts.
The sprint hook exports `ALLOW_PAID_TESTS=` and `REQUIRE_REAL_LLM=` empty in
all children; env files cannot restore approval. The hook unsets caller `DATABASE_URL` and `REDIS_URL`; providers supply endpoints.

**Dependency-changing landings**: before a land command that pushes automatically,
stage installs from the reviewed manifests/locks and refresh the integration
checkout's changed installed graphs; retain the old graph until push succeeds.
After merge, these commands install the committed graph:
`bun install --frozen-lockfile`, `bun install --cwd e2e --frozen-lockfile`,
`uv sync --project apps/agent --frozen`, `uv sync --project scripts --frozen`.
If land merges and then push fails, inspect HEAD and the close record before
retrying: the story worktree may already be removed. Never reformat with stale
tools to satisfy an upgraded lock.
Two clones ship to one origin (sprint-062): a land takes its base from the LOCAL
trunk branch but merges `origin/<trunk>`, so after the other clone releases run
`git fetch origin main:main` before landing, or land lists every file the other
release touched as unreviewed. After merging main into a sprint branch, run the
frozen installs above before pushing: the python lane's workspace-report test
reds on "installed package is missing". A story worktree cut before a
worktree-validator change tears down with its old scripts and fails; run
`bun run worktree:teardown --sweep` from the primary checkout afterwards.

Manual Python lanes use Proof via `bun run test:python` and `bun run test:acceptance:nollm`.
Unmarked Python files select `games/fixture`. Module-level `pytestmark` with
`pack_acceptance` selects `games/divineruin`, the
production default. Each process selects its pack before collection, with
separate seeded databases and Valkey storage. Mixed direct pytest selections
refuse and point to Proof. `python3 scripts/shipped_pack_census.py` audits pack selection and Proof ownership, and
reports paid test files separately.
Each Python acceptance test module, including paid modules, declares its family
on line one with `# proof-family: <name>`. Proof and the census share a static
reader. Measurement digests omit only that line. The two TypeScript E2E
families are assigned by the path patterns in `scripts/proof-families.json`.
