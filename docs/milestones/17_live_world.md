# Phase 17 — Live World: Content Releases and Operations

**Status: ADOPTED (human 2026-11-29).** Measured as "Live world" in `.xp/milestones.md`, which also holds the order of work.

**Goal (human 2026-11-29):** "figure out how to run and manage the game world, before more of the content and the game engine get coupled … run this for months, with new content appearing as players gradually open up new areas of the world … tools to help manage game play and game balancing, as well as tools to create and test new content."

**What this phase is.** Phases 1–10 and 14 build the engine. Phase 11 makes the world tick. Phase 12 gives it a story spine. Phase 15 fills it with authored data. None of them says how content reaches a running game, how an operator sees and steers a live world, or how an author hears and tests content before players do. This phase is that missing layer. It adds no gameplay.

**Source audit:** 2026-11-29 at `f34a7edb` (v0.101.2). Counts below were measured then.

---

## Audit: where we are

### Built and solid

- **Engine.** Combat, magic, patrons, crafting, NPCs and bestiary are deep. Phases 2, 4, 5, 6, 8 and 10 are complete.
- **Voice loop.** Deepgram → GPT-6 Luna → Inworld, ventriloquism, party multiplayer (host plus invited guests in one room).
- **Generic story core.** The quest state machine, scene graph, rewards and encounter selection by region, terrain and level carry no content ids. One `ExplorationAgent` serves every region. World content has about 130 literal sites in engine code, most in the starting-area cluster and display tables.
- **Proof harness.** 311 acceptance files drive real tools against real Postgres, Valkey and LiveKit with a scripted model. Seeded balance fights cover 6 of 21 encounter templates.
- **Deploy path.** Three container images, `scripts/deploy-up.sh`, production config validation, allowlist sign-in, a 60-minute session cap and rate limits.
- **Content on hand.** 28 locations (22 of them in Sunward Coast and Greyvale), 19 NPCs, 4 quests, 13 scenes, 37 creatures, 21 encounter templates, 11 soundscapes and 8 music tracks. That is the Greyvale arc: First Share sessions 1–3.

### Planned and already homed

| Need | Home | State |
|---|---|---|
| World clock, tick worker, drift, cascades, god heartbeat | Phase 11 | 0/46 |
| Event scope and `world_id`, zone bands, campaign director, delves, god agendas, Season 1 content, beat rehearsal | Phase 12 | 0/34 |
| Authored coverage: events, quests, NPCs, regions, undead, Sessions 4–5 | Phase 15 | 0/11 |
| First deployed build and friend playtest | Phase 13 | 32/36 |
| Combat core free of content imports | "Engine stands apart from content" | distance 134 |
| One owner per rule across Python and TypeScript | Phase 16 | distance 60 |

### Found by the audit and homed nowhere

1. **Content ships as code.** `content/*.json` is baked into three images. Twelve readers load it from disk. The server loads 12 catalogs and the agent 18 once per process. There is no content version, hash or release record. Adding one NPC means an image build and a restart that cuts live sessions.
2. **The app binary holds the world's sound.** Every soundscape, music track and location image is a Metro `require()`. A new region's ambience needs a store release. Two ambience ids in content (`forge_hammering`, `training_hall_practice`) have no asset and play silence today. No script records how the 11 loops were made.
3. **Voice configuration lives in the pack.** The agent loads the seeded `voice_registry` and validates the voice links at startup.
4. **Scripted moments are Python.** `games/divineruin/content/events.json` is seeded and never read. There is no trigger evaluator. The opening hour and the lost-scout scene are about 816 lines of code. `scene_tools.py:109-116` calls four boss and scene modules on every `enter_location`.
5. **Unlocking is nearly absent.** Exit `requires` accepts a flag or an item and 1 of 54 exits uses it. Location conditions other than `time_night` are dead data. In-session time of day is the constant `"evening"`.
6. **There is no world to run.** No `world_id`, season record or global story stage. State is per-player except merchant shelves, gathering nodes and location wards. The event bus is in-process, so nothing crosses sessions.
7. **Live content cannot be changed safely.** Seeding is upsert-only and never deletes. A production reseed refreshes the authored `gods` catalog. M11.6 will create a separate table for god runtime state.
8. **Validation has holes.** Schemas live in Python parsers, TypeScript parsers and about 35 test files. `location.region`, ambience ids, scene ids and NPC schedules are unchecked. Tests pin the corpus (`LOCATION_COUNT = 28`), so each addition breaks them.
9. **An operator is blind.** Token counts and latency are log lines. No cost figure exists anywhere. Transcripts are files inside a container, lost on redeploy and named without a player id. Deaths carry no encounter. Combat rows are deleted. Of "what happened in X's session", "what did it cost", "which fights kill players" and "where do players stall", only the first is partly answerable.
10. **An operator has no hands.** The only tool is `bun run allow`. No admin role, kill switch, ban, token revocation (JWTs last 30 days), broadcast, state edit, spend cap or daily cap. No staging stack, no backup script, no restore drill.
11. **Balance and content tools are test-shaped.** No command takes an encounter id and reports win rates. No generic quest walker, economy or levelling simulator, simulated player or DM-quality score. No way to *hear* a location before it ships.
12. **Mechanics are written per entity.** About 8,900 of 82,800 agent lines sit in modules named for a boss, god, ability or scene. All 87 spell ids and 145 ability ids appear in engine code.

---

## Stance: two kinds of content

Item 12 cannot be removed, and should not be. A boss that silences the DM's voice is new engine behavior. So the line is drawn deliberately:

- **World content** is data only: regions, locations, NPCs, voices, quests, scenes, events, lore, soundscapes, music, encounters built from existing creature kits, merchants, gathering nodes, delve templates, campaign beats, god agendas. It ships as a **content release** to a running game. No engine change, no image build, no app release. This is 95% of what a season adds.
- **Mechanics kits** are code: a new boss behavior, spell effect, patron gift or archetype ability. They ship as an **engine release** behind a registry the core never imports, which is the existing "Engine stands apart from content" milestone. A kit lands dark; a later content release places it in the world.

The test of the line is M17.4: a whole new region goes live with a zero-line code diff.

---

## Decisions (human 2026-11-29)

1. **Two kinds of content.** World content is data only. New mechanics stay code and ship as engine releases behind a registry.
2. **One shared world for Season 1.** The whole cohort lives in one world. This replaces Phase 12 D-F's "one world per player in Phase 1". The world tick must run before the season opens, so shared things such as gathering nodes refill.
3. **Object storage, with core sounds bundled.** Soundscapes, music and location art move to DigitalOcean Spaces and are cached on the device. Dice, UI and core combat hits stay in the app. Creating the billed bucket still needs the human's go at that time.
4. **Command line first.** Operator tools are audited commands. A web console waits for a second operator.
5. **M12.7 keeps rehearsal, calendar and volume math.** Its telemetry and tuning-without-deploy criteria moved to M17.5 and M17.6.
6. **Season 1 is 8 weeks, levels 1–5.** It starts in the two existing regions. One new region opens mid-season as the first world beat. Which region is chosen when zone bands are set (M12.2).
7. **One game folder, same repo.** Everything that makes this game Divine Ruin lives under `games/divineruin/`, read through one configured path. A separate repo is a later file move. Nothing else is built for a second game now.

---

## Milestones

Each Measure is a proposal for `.xp/milestones.md`.

### Milestone 17.1 — Content contract

**Goal:** One declared shape per content kind and one command that proves a content tree is whole.

- [x] Every content kind has one schema under `schema/` that Python and TypeScript both validate against (shared with Phase 16 M16.2).
  Ruling 7 applies the shared schema wherever a language reads the rows. The checker and Python readers validate creatures and loot tables. TypeScript has no creature or loot row reader. Mobile validates the same sound catalogs it bundles using Ajv at build verification.
  `uv run --frozen --project scripts python scripts/content_check.py` validates every JSON file in the pack and reports 0 errors and 0 unbound catalogs. Names without recognition evidence fail the shipped pack check and produce notices in fixture packs.
- [x] `content check` validates every cross-reference: location → region, exit → location with a return exit, NPC → location, schedule and voice, quest → giver, scene and item, encounter → creature, ambience and sound ids → audio manifest. It names every broken reference in one run. A missing day or night soundscape names the location and field.
- [x] `content check` runs at commit in under ten seconds and at release build. Proof task `content-check` runs the same checker as `deploy/migrate.Dockerfile`. The local CLI finished in 0.15 seconds, and the migrate image build reported zero errors.
- [x] No non-test code reads the game pack's `content/*.json` from disk at runtime. The migrate and agent deployment smokes inspect both runtime image payloads and exercise seeded startup. Mobile’s two bundled sound imports remain in M17.3.
- [x] No test pins the corpus by count or id list. Tests that need content use fixture packs.
  The six retained paid tests select the fixture pack. The pack census checks file selections against generated Proof ownership.
  Companion errand coverage walks the authored capabilities. A registered fixture scout errand uses the frame loaded from Kite's seeded row and restricts the narration tool to the narrator's voice.
- [x] Regions, gathering DCs, location corruption, culture starts, NPC aliases and map positions are content rows. `content check` verifies their references. The gathering, creation and Greyvale acceptance tasks drive changed rows through registered tools, and Greyvale feeds the resulting map packets to the mobile handler.
- [x] The game is one pack directory (`games/divineruin/`: content rows, audio manifest, prompts, voices, and later its mechanics kits). The engine finds it through one configured path, and `content check` and the release build take that path as their only input.
  The authored rows, prompt strings and audio manifest live under the pack’s `content/` directory. The pronunciation list supplies the hints for solo and party recognition. Optional IPA in that list applies to live and prerendered synthesis. The seeded voice and worker tests verify that transcripts and stored narration keep the written names. The checker rejects unlisted words in spoken labels and unused list entries. The deployment smoke selects an alternate `GAME_PACK_DIR`, seeds its rows and verifies its title after agent and worker preflight. The session walk verifies the authored text across DM modes, and the Greyvale walk verifies quest-option knowledge in live and resumed prompts. The engine contracts live in top-level `schema/`.

**Measure:** direct disk readers plus unvalidated reference kinds plus closed world lists in code.
The corpus-copy census measures 6 production modules on `c4f46bc84703e2d43a25d5d866ae34eeebe50e23` and 0 after the row cutover. Creation reads seeded archetype kits, race traits and culture affinities. Delivery reads the authored spell or ability voice class.
The first-share offers, default race and calling patrons come from the seeded creation offer. A scratch pack seeds new archetypes whose level, costs and clocks drive the registered Veil Ward tool.

### Milestone 17.2 — Content releases

**Goal:** Content reaches a running world as a versioned, reviewable, reversible release.

- [x] A release is a built artifact with a version and a content hash, recorded in a `content_releases` table with who applied it and when.
- [x] `content plan <release>` prints a diff against the target world: entities added, changed and retired, and which live player state each change touches. It writes nothing.
- [x] Applying a release needs no image build and no process restart. The server pins catalogs and content queries for each authenticated request. The worker pins each polling pass. DM sessions keep their starting release.
  DM sessions keep their starting catalog snapshot across a reconnect. Gathering quantity and discovery, merchant stock and purse, and player inventory stay shared. Inventory can resolve gear introduced by a newer release. Applying content may restamp shared character sheets. The DM stamps host and guest projections with the session release on hydration.
- [x] Retiring an entity is explicit. Players holding or standing in a retired entity are handled by a stated rule, never silently.
  Items, spells, recipes, quests, NPCs, locations and events must have a stored retirement mark before a release can omit them. Players keep using what they already hold. A character in a retired location starts the next session at its authored successor and hears where they moved.
  Removal waits for DM sessions with older snapshots in which the row was active or absent. Other kinds have no retirement mark, so when a player can hold the kind (materials, cultures, archetypes, gods and the like), removal waits until no live DM session's release contains the row. Kinds no player holds, such as voices, sounds and regions, do not wait. All catalog kinds must be free of live player holdings and foreign-key cascades into player rows before they can be removed. Remembered map rows, NPC dispositions, completed quests and unreported consignment returns are history. Removing an NPC clears its merchant shelf and any NPC state the new release no longer authors.
  The seed locks the holding tables through deletion and refuses the whole release if any removal is blocked. The read-only plan reports retired, removed and refused rows with the affected players and the same removal reasons as the seed.
- [x] Quest progress is keyed by stage id. Editing a live quest cannot shift a player in progress.
  When an edit puts an unplayed stage behind a player, the author must mark it `when_passed: "play"` or `"skip"`. Play stages follow the player's current stage in authored order, ahead of the rest of their path. Skip leaves the stage out of that player's path.
  The current mark governs at the next read, including when an author changes a skipped stage to play during a detour. During a detour, a stage counts as passed until it lies beyond the stage the player left. A stage moved ahead is played in normal order. New players follow authored order.
  A reseed refuses unanswered edits and removal of an active player's current stage or the stage they left for a detour, with a count for each affected stage. For a quest retained in the release, removing a decision or option that a player chose is also refused, including on completed quests. An unmarked stage already behind a late joiner does not block a reseed.
- [x] Applying a release never overwrites world state (`npc_state`, merchant shelves, node quantities, and the runtime `god_agent_state` table that M11.6 creates).
  Production seeds initialize missing NPC state rows, preserve existing NPC rows and gathering-node quantity and discovery, and apply authored edits to other node fields.
  Reseeding prunes shelf entries removed from the active stock pool and preserves retained quantities and the merchant purse. Local fixture seeds reset NPC and gathering-node state.
  The seeder writes authored god data to `gods`. M11.6 will create the runtime `god_agent_state` table outside the seeder's tables.
- [x] Every session record carries the content version and code version it ran on.
  The session ledger records the pinned content release and agent code version at registration, then records the content release in effect at the session's end.
  Earlier summary rows retain their original stamps.
- [x] The previous release can be re-applied as a rollback, exercised against a world with live player state.

**Measure:** unchecked boxes in this milestone.

### Milestone 17.3 — Sound and voice are content

**Goal:** A new place sounds like itself without an app release. For this game, this is the content pipeline.

- [x] An audio manifest in content maps every soundscape, music, texture and SFX id to a file and hash. `content check` fails on an id with no asset. The two silent ids are fixed.
- [ ] The app fetches soundscapes, music and location art from object storage, caches them on device and prefetches a region's set on approach. A place never goes silent while a file downloads: a bundled bed plays until the real one arrives. Production Spaces rollout verification remains open.
- [x] Latency-critical sounds (dice, UI, core combat hits) stay bundled. The iOS export checks shipped files and digests, including textures, alias targets and fallback beds.
- [x] An NPC's voice is a content row. Adding a voiced NPC touches no code and no env var.
- [x] Every location has day and night ambience that resolves, and the session's time of day comes from the world clock (M11.1), so night is audible.
- [x] Soundscape and music generation is a script with the prompt stored beside the asset id, so any loop can be regenerated or matched.
- [x] Manifest rows express the Hollow's stage 4 mixing violations through speech ducking, timed gaps and pitch drift. The speech gain cap and both Hollow rows are checked. Stage 2 displacement and stage 5 reactive presence require a spatial or reactive audio engine beyond the mixer.

**Measure:** content sound ids with no asset, plus code sites edited to add one soundscape. Reads 0 + 0.

### Milestone 17.4 — A region lands as data

**Goal:** Prove the stance. A fixture region goes live on a running stack with a zero-line code diff.

- [x] A fixture pack (5 locations, 6 voiced NPCs, 2 quests, 3 encounters from existing creature kits, a soundscape set, a gathering node, one scripted scene) applies to a running stack and is playable through the acceptance harness.
  `test_region_lands.py` applies both releases with one deployed migrate image. Applying the edition leaves the original HTTP process, worker and DM session running. A new session plays the region.
- [x] A generic trigger evaluator runs `events` content. The opening hour, the lost-scout scene and the wounded rider are scene and event data; their Python modules are deleted.
  The authored opening, rider and scout are exercised in `test_opening_scene.py`, `test_first_episode_settlement.py` and `test_lost_scout.py`.
- [x] `enter_location` calls no module named for a boss or scene. Kits register for the locations they own. Evidence comes from the registered room receipts, Still move and travel, and first-episode exploration in `test_family_location_facts.py`, `test_scene_play.py`, `test_still_paradise_trap.py`, and `test_first_episode.py`.
- [x] Gating grammar covers what a season needs: exits and locations can require a world flag, a campaign beat, a level band, a quest stage or a reputation tier. Quest starts use the same requirements and scheduled giver presence. Evidence comes from the registered movement, quest and offer receipts in `test_world_gates.py`, `test_quest_gates.py`, and `test_quest_gates_shipped.py`.
- [x] A locked region is audible, not a menu: the DM has authored telegraph lines for "not yet" and for "now open". Registered movement and travel receipts, a later scene, and concurrent scene descriptions exercise both lines in `test_world_gates.py`.
- [x] World-effect grammar can unlock a location, offer a quest, move an NPC and set a world flag. Registered quest completion and travel receipts, shared state, concurrent completion, rollback, and refreshed NPC reads and quest markers are covered in `test_world_effects.py` and `test_npc_moves.py`.

**Measure:** code files changed to land the fixture region. Target 0.

### Milestone 17.5 — Play ledger

**Goal:** Everything an operator or a balancer needs to know is a row.

- [ ] A `sessions` table records start, end, end reason, duration, party, world, content version, code version and cost.
  Session and member rows now cover registration, handoff and terminal paths, including lost-process recovery. Duration is derived from the stored timestamps. The session timeline and ending counts are queryable. World and cost reporting remain open.
- [x] A gameplay event log records tool calls, quest stage changes, location moves, combat outcomes by encounter id with rounds and HP remaining, deaths with encounter and location, XP, and every currency faucet and sink.
  `play_events` records gold, XP, quest stage changes, location moves and deaths. Tool events store the acting player, elapsed time and outcome. Fight starts and ends pair by combat ID, and `fight_members` stores each fighter’s exit facts. Historical merchant purchases retain their original silver amounts.
- [ ] Cost is recorded per session across gameplay LLM, background LLM, STT, TTS, LiveKit minutes and image generation, in dollars from one rate table.
- [x] Per-turn latency is stored. The share of turns over the 1500 ms budget is one query.
  The latency report counts measured spoken replies strictly above 1500 ms and shows unmeasured replies and interruptions separately.
- [ ] Transcripts are durable, keyed by session and player, with a stated retention period and a delete-on-request path.
  Retention is 90 days (human 2026-12-26). [M18.1](18_player_data.md#milestone-181--every-place-is-known-and-expires) and [M18.3](18_player_data.md#milestone-183--delete-me) hold the detail.
- [ ] Committed queries answer: what happened in this session, what did this player cost this week, which encounters kill at which level, where do players stall, how fast do players level, where is gold made and spent.
  Nine reports are available below. Weekly player cost remains open.
- [ ] Silence and confusion are recorded (idle check-ins, guidance escalations, "repeat that"), since in a voice game that is where content fails.

**Measure:** operator questions from a fixed list of ten with no committed query. One remains unanswered.

### Operator questions

Run `bun run play:query` to list the reports. Pass a report name and its
parameter, if listed, to print a tab-separated table.

| Name | Parameter | Question | SQL |
| --- | --- | --- | --- |
| session | session_id | What happened in this session? | scripts/play_queries/session.sql |
| encounters | | Which encounters kill at which level? | scripts/play_queries/encounters.sql |
| stalls | | Where do players stall? | scripts/play_queries/stalls.sql |
| leveling | | How fast do players level? | scripts/play_queries/leveling.sql |
| gold | | Where is gold made and spent? | scripts/play_queries/gold.sql |
| latency | | What share of replies missed 1500 ms? | scripts/play_queries/latency.sql |
| endings | | How do sessions end? | scripts/play_queries/endings.sql |
| tools | | Which tools are refused or raise? | scripts/play_queries/tools.sql |
| locations | | Which locations do players enter most often? | scripts/play_queries/locations.sql |
| cost | | What did this player cost this week? | Unanswered until the cost sprint |

### Milestone 17.6 — Operator's hands

**Goal:** One person can run a live world from a terminal, and every action leaves a trail.

- [ ] An operator role exists. Every operator action is written to an audit log with actor, target and reason.
- [ ] Player tools: look up, read a session back (transcript and events interleaved), grant or remove an item, move, set or reset a quest stage, heal, and unstick a combat.
- [ ] Access tools: suspend a player, revoke live tokens at once, end a live session with a spoken closing line.
- [ ] World tools: set a world flag, fire or hold a campaign beat, inject a world event, broadcast an announcement that reaches live sessions through the DM's voice and offline players through catch-up.
- [ ] Kill switches without deploy: sign-ins off, new sessions off, background LLM off, god heartbeats off.
- [ ] Spend guards: a per-player daily and weekly cap on session minutes and a world-wide daily dollar stop. A capped player hears why from the DM.
- [ ] Tuning values (drift rates, gate thresholds, respawn cadences, XP rates, governor caps) change without deploy and each change is audited.
- [ ] Season lifecycle: open a world, assign a cohort, close a season, and state what carries over.
- [ ] Runbooks exist for incident, content release, rollback, stuck tick and cost spike.

**Measure:** unchecked boxes in this milestone.

### Milestone 17.7 — Safe ground

**Goal:** Changes are rehearsed against a copy of the real world, and the real world can be restored.

- [ ] A staging stack runs from the same compose file. One command refreshes it from a production snapshot with accounts scrubbed.
- [ ] Every migration and content release is applied to staging first. Production apply refuses a release with no staging stamp.
- [ ] Backups cover Postgres, media and transcripts. A restore drill has been run and timed.
- [ ] A deploy drains the agent: live sessions finish or are handed a spoken "the world pauses" line. None is cut mid-sentence.
- [ ] Agent, worker and world-loop worker expose health. An alert fires on tick lag, error rate, latency over budget and the spend stop.
- [ ] Images are built and pushed by CI. Deploy and rollback are each one command.

**Measure:** unchecked boxes in this milestone.

### Milestone 17.8 — Content workbench

**Goal:** An author can hear, walk and balance new content before any player meets it, without a paid call by default.

- [ ] **Audition.** One command plays a location as a player would meet it: day and night ambience, the DM's description, each NPC's voice on a sample line, the exit telegraphs. Rendered speech is cached; a fresh render is a paid call that asks first.
- [ ] **Fight report.** `content fight <encounter>` runs every archetype across the encounter's level band over a chosen number of seeds with generic policies, and prints win rate, rounds, HP left and downed count. All 21 templates run. Today 6 do, each with a hand-written test.
- [ ] `content check` fails an encounter whose fight report falls outside its band's target window, unless the content states an exception.
- [ ] **Quest walker.** A generic walker reads any quest and proves every stage is reachable and completable from data, replacing per-quest walk harnesses.
- [ ] **Pace simulator.** A model of a player's season (sessions per week, spine against repeatables) reports level over time, gold against the inflation targets, and hours of content per band against the Phase 12 volume math.
- [ ] **Draft generator.** Tier 2 entities are drafted from a region palette and the lore into a release candidate that must pass `content check` and a human read. Nothing generated ships unread.
- [ ] **DM rehearsal** (paid, per-run approval). A simulated player plays a quest in text mode and the transcript is scored against the playtest rubric: ear-first prose, sentence length, plot fidelity, no invented mechanics.
- [ ] One authoring guide walks a new region from blank to released using only these tools.

**Measure:** encounter templates with no fight report plus quests with no generic walk. Reads 15 + 4 today.

---

## Sequence

The order follows one rule: build the pipe before pouring content through it, and build eyes before inviting players.

| Stage | Outcome | Work | Why now |
|---|---|---|---|
| **0 — Finish First Share** | Friends play sessions 1–3 on a deployed build | Phase 13's last 4 boxes; Phase 16 M16.1 | Real play is the cheapest feedback. Do not wait for this phase. |
| **A — Content is a release** | A fixture region lands as data on a running stack | M17.1, M17.2, M17.3, M17.4; the combat registry from "Engine stands apart"; M11.1 clock | Every content entity authored before this adds to the coupling the human wants stopped. |
| **B — The world runs and is seen** | A staging world ticks for a week unattended and every session is a row | M11.2–M11.5 with M12.1 (`world_id`, event scope); M17.5; M17.7 | A tick nobody can observe cannot be tuned. Shared state needs respawn before a shared season. |
| **C — The world is steered** | An operator fires a beat, opens a region and balances a fight from a terminal | M12.2 bands; M12.3 director; M17.6; M17.8; M12.4 delves | The director and the operator tools are two halves of one job. |
| **D — Season 1** | A cohort plays for months as regions open | M12.5 agendas; M11.6 gods; M12.6 and Phase 15 authoring through the workbench; M12.7 rehearsal; a two-week soak on staging | Authoring is last because by then it is cheap, testable and reversible. |

**Deliberately later:** Phase 14.4 (raids, guilds, matchmaking), Phase 14.5 (PvP, monetization), the rest of Phase 9 beyond what the pace simulator shows Season 1 needs, and the remaining unwired spells above Season 1's level band.

**Cost flags (Golden Rule 5):** object storage is new fixed spend. Prefetching audio uses player bandwidth. The god heartbeat keeps its Phase 11 governor. DM rehearsal and fresh audition renders are paid and ask per run. The play ledger adds rows per turn, not tokens.
