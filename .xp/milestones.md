# Milestones

A user-facing goal is measured where users are.

Each Measure is one shell line run from the repository root. It prints the
remaining distance in one line: a cheap read over records or files, never a test
run.

**Order of work (human 2026-11-29).**

Plan and reasons: `docs/milestones/17_live_world.md`. A stage's outcome is what
says it is done. Work inside a stage can run in parallel.

Any time, never blocked by the stages: First share (do now; real play is the
cheapest feedback), One owner per rule M16.1, Engine stands apart from content,
Testable design, SessionData split by actor, Narrated-only mechanics, Archetype
synergies, Core residuals, Test helpers stand apart from the pack, Prompt caching
on every LLM path, Each LLM use runs on a model chosen by eval, Every provider call is costed,
Catalog admission from one registry, Packs load only the families they register, Session init samples derive from one base,
Names are easy to say and hear.

- **Stage A. Content is a release.** Outcome: a fixture region goes live on a
  running stack with no code change. Live world M17.1 (with One owner M16.2),
  M17.2, M17.3, M17.4; World loop M11.1 (clock); the Phase 12 D-F event scope
  shape; the registration seam from Engine stands apart.
- **Stage B. The world runs and is seen.** Outcome: a staging world ticks for a
  week unattended and every session is a row. World loop M11.2–M11.5 with Story
  machinery M12.1; Live world M17.5 and M17.7. M17.7 needs First share deployed.
- **Stage C. The world is steered.** Outcome: an operator fires a beat, opens a
  region and balances a fight from a terminal. Story machinery M12.2, M12.3,
  M12.4; Live world M17.6 and M17.8; the Economy prices the pace simulator needs.
- **Stage D. Season 1.** Outcome: one shared world, 8 weeks, levels 1–5, a new
  region opening mid-season. Story machinery M12.5–M12.7; World loop M11.6;
  Content coverage, authored through the workbench.

Hold until Stage A is done: Content coverage authoring, new soundscapes, music
and NPC voices, and Tier 2 location generation (Gameplay systems). If playtesters
finish session 3 first, author Sessions 4–5 the old way and accept the rework.

Later, after Season 1 opens: Multiplayer and social, Platform, Selling and
Economy beyond what Stage C needs, Audio and HUD music stems, and spells above
level 5.

## Live world

Goal: "figure out how to run and manage the game world, before more of the content and the game engine get coupled … run this for months, with new content appearing as players gradually open up new areas of the world … tools to help manage game play and game balancing, as well as tools to create and test new content" (human 2026-11-29). Content reaches a running world as a versioned release, an operator can see and steer the world, and an author can hear and test content before players do: every box in `docs/milestones/17_live_world.md`.
Measure: python3 -c 'import re; print("distance=%d" % len(re.findall(r"^- \[ \] ",open("docs/milestones/17_live_world.md").read(),re.M)))'
Candidates: M17.1 content contract first (one schema per kind, `content check`, the `games/divineruin/` pack folder), then M17.2 releases, M17.3 sound and voice from object storage, M17.4 a fixture region as data. Decisions and the per-milestone Measures are in the phase doc. Creating the billed Spaces bucket needs the human's go.

## Player data

Goal: "we should keep the transcripts for 90. we will need to build GDPR compliant data request and delete functionality" (human 2026-12-26). A player can get a copy of their data and delete it from the app, and data past its period is deleted: every box in `docs/milestones/18_player_data.md`.
Measure: python3 -c 'import re; print("distance=%d" % len(re.findall(r"^- \[ \] ",open("docs/milestones/18_player_data.md").read(),re.M)))'
Candidates: transcripts stored by speaker with the 90-day deletion (shared with Live world M17.5); the inventory and its check; deletion, including the host cascade that removes guests' records; export; policy, provider records and minimum age. Finish before the game opens to the public.

## Archetype synergies and the Unbound Path (Phase 8 M8.3)
Goal: Layer 4 archetype synergy bonuses work, and the Unbound Path is a mechanically complete alternative to a patron: `docs/milestones/08_patrons.md` Milestone 8.3 ACs.
Measure: python3 -c 'import re,json; from scripts.game_pack import pack_file; s=open("docs/milestones/08_patrons.md").read(); b=re.search(r"^### Milestone 8.3 .*?(?=^### |\Z)",s,re.M|re.S).group(0); p=sum(c["status"]=="pending" for g in json.load(pack_file("gods.json").open()) for r in (g["layer_4_synergy_matrix"] or {}).values() for c in r["clauses"]); print("distance=%d" % (len(re.findall(r"^- \[ \] ",b,re.M))+p))'
Candidates: see the phase doc; depends on M8.1 and M8.2. (a) A combat-roll seam (sprint combat-roll-synergies covers crit range, crit riders, the Extra Attack damage, Veythar cantrips and Mortaen's undead and Sacred Flame clauses) for the remaining attack, damage, AC, initiative, death saves, Inspire die, Shadow Veil duration and fact-dependent combat clauses. Spell-heal landing (sprint heal-synergies covers Orenthel cleric/paladin, Mortaen cleric/paladin, Thyra and Nythera cleric) leaves the Orenthel mage clause pending (no mage reaches a heal), Sprint encounter-facts built the encounter-fact ledger (`encounter_facts.py`: ally downers, misses, attacked, death-save successes, deaths) and used it for Mortaen warrior/druid/warden, Zhael warrior/guardian/cleric and Kaelen paladin. Sprint fallen-ally-synergies shipped Mortaen guardian (+1 AC while any other ally is at 0 HP, encounter-wide, human 2026-11-24), Mortaen marshal (death saves) and Kaelen bard (d6 Inspire on attacks), all read from live state with no ledger key. Sprint syrath-deeper-shadow shipped Syrath rogue/spy/whisper Deeper Shadow (two-round Shadow Veil; +1d6 on the first strike from the veil, spy/whisper wording per human 2026-11-24) and Zhael oracle's second Fate's Thread per long rest. Combat now resolves Direct Strike, Coordinated Assault, Sacrifice Play, Reposition and Field Medic Order through `combat_orders.resolve_order`. Sprint zhael-orders-and-omens shipped their patron integration. Zhael marshal Moment to Rally means any ally-targeted order, Interceding Order only when its +2 applies, grants +1 on the ally's next save of any kind, death saves included. It is once per encounter per marshal, clears at combat end, and is consumed through `encounter_facts.consume_rally` at every ally save settlement (human 2026-11-24). That sprint also shipped Zhael bard/diplomat Foretold Words (`check(mode="foretell_social")`, once per NPC per session, binding the next social check's DC; human 2026-11-24). Sprint orenthel-and-nythera-edges (#763) shipped Orenthel guardian Sheltering Light (5 ft), warrior Dawnward Strike (Hollow and undead) and Nythera mage Saltwind Casting; the human kept those over this clone's encounter-wide versions (2026-11-25). Sprint wounded-and-weary (2026-11-25) shipped Orenthel druid/beastcaller Cleansing Touch, Nythera skirmisher/rogue Unmoored Step (one own move at normal allowance provokes nothing, human 2026-11-25), Veythar cleric Arcana (derived live), Song of Rest as a real short-rest heal, and Orenthel bard's Song of Rest +1d6 and `orenthel_inspire_heal`. Sprint wild-shape (2026-11-26) made Wild Shape a real combat mechanic and shipped Thyra druid, beastcaller and warden's +5 temporary HP on taking a form. Pending clauses that depend on base mechanics include Marshal Rally temporary HP (Orenthel marshal). Sprint aelora-bases (#788) settled the crafting and protective-reaction clauses. The Zhael paladin clause depends on the approved oath system's execution. Turn Undead/Hollow now resolves saves in combat, including the Valdris DC bonus. (b) A circumstance producer feeding check resolution for the 30 numeric circumstance-check clauses (commerce, hidden information, burial, evidence, repair, shelter and related conditions). See sprint archetype-synergies DATA `synergy-review.md`, retained-pending clause inventory; these categories do not exhaust its 103 pending clauses. Keep clauses pending until their production prerequisites exist.

## First share: friends play the story on TestFlight
Goal: "I think we need to really focus on the story to get people started" (human 2026-11-15): a friend on TestFlight plays a complete first episode and two more sessions without the DM improvising the plot: every box in `docs/milestones/13_first_share.md`. This checkout's line is Session 1; the divineruin2 clone adds Session 2, Session 3 and deployment sections to the same file.
Measure: python3 -c 'import re; print("distance=%d" % len(re.findall(r"^- \[ \] ",open("docs/milestones/13_first_share.md").read(),re.M)))'
Hosting (human 2026-11-16): a new DigitalOcean project `divineruin`, kept apart from the human's other projects; one s-2vcpu-4gb droplet runs server, agent and worker from `deploy/compose.yml`; DO managed Postgres and managed Valkey; media on Spaces (replaces the local media volume, so the object-storage adapter in `docs/ideas/object-storage-migration.md` becomes a card); about $60/mo before usage-billed providers. Images go to GHCR (`ghcr.io/paulingalls/divineruin-*`, human 2026-11-16), not legacy's `cordelia-beta` DOCR: DO allows one registry per account, and sharing it would couple the estates through legacy's Terraform state and a registry-wide pull credential that reaches legacy's BIPA-bearing images. Branch protection: answered by the develop milestone (met; `.xp/milestones-met.md`). Spend still needs the human's go before any billed resource is created.
Candidates: a carry choice for the fragment with a consequence in session 2 (needs a consumer on the Greyvale side first); re-choosing race and patron in a later session at Temple Row; an in-session patron whisper instead of the catch-up one; cut market beat 2 if a played session runs past 30 minutes; the human plays the build end to end and files what breaks.

## Core residuals

Goal: Close the remaining foundational documentation and voice character-creation criteria.
Measure: python3 -c 'import re; print("distance=%d" % (sum(len(re.findall(r"^- \[ \] ",open("docs/milestones/"+f).read(),re.M)) for f in ("00_doc_updates.md","01_core_systems.md"))))'
Candidates: Phase 0 Knowledge System listing and Phase 1 standard-array assignment by voice. The Phase 2 REST and mentor discovery, Phase 6 companion profiles, Phase 7 creature schema and Phase 10 terrain counts are reconciled in their phase docs.

## Economy

Goal: Finish prices, currency, rewards, reputation and the rest of the Phase 9 economy outside M9.6.
Measure: python3 -c 'import re; s=open("docs/milestones/09_economy.md").read(); b=re.search(r"^### Milestone 9\.6 .*?(?=^### |\Z)",s,re.M|re.S).group(0); print("distance=%d" % (len(re.findall(r"^- \[ \] ",s.replace(b,"",1),re.M))))'
Candidates: M9.1–M9.5 and M9.7–M9.10. Sequence pricing and loot with Phases 4–7 and supply/demand with the Phase 11 tick. M9.6 is measured under Selling.

## Selling

Goal: Let players sell goods and crafted items for engine-determined proceeds, with merchant inventory and a fence.
Measure: python3 -c 'import re; s=open("docs/milestones/09_economy.md").read(); b=re.search(r"^### Milestone 9\.6 .*?(?=^### |\Z)",s,re.M|re.S).group(0); print("distance=%d" % (len(re.findall(r"^- \[ \] ",b,re.M))))'
Candidates: M9.6 merchant pools, restock, buyback, priced sales, crafting sell decisions and the Aelora fence. Inputs include M9.2 pricing, M9.5 reputation and Phase 6 merchant roles.

## World loop

Goal: Run the persistent world clock, ticks, simulation, routing and god heartbeat.
Measure: python3 -c 'import re; print("distance=%d" % (len(re.findall(r"^- \[ \] (?!\[P12\] )",open("docs/milestones/11_world_loop.md").read(),re.M))))'
Candidates: M11.1–M11.6 and blocking decisions D-B (restock layer), D-C (worker placement), D-D (catch-up) and D-E (heartbeat budget). Phase 9 supplies economy inputs and Phase 8 supplies patrons. Decisions 133 and 135 set the shared epoch and 48-hour day. The Python `aethos_clock.py` owns day and period derivation. Criteria beginning with [P12] count under Story machinery and Season 1.

## Story machinery and Season 1

Goal: Run the scoped story engine and make Season 1 playable through it.
Measure: python3 -c 'import re; print("distance=%d" % (len(re.findall(r"^- \[ \] ",open("docs/milestones/12_story_content.md").read(),re.M))+len(re.findall(r"^- \[ \] \[P12\] ",open("docs/milestones/11_world_loop.md").read(),re.M))))'
Candidates: M12.1–M12.7, Phase 11 criteria beginning with [P12] and blocking decisions D-F (event scope), D-G (zone bands), D-H (drift clamp), D-I (campaign gates), D-J (god knowledge), D-K (god action tiers) and D-L (repeatable XP). A single boundary test can close the paired criteria for scoped occurrences (11:161 / 12:71), drift clamp (11:162 / 12:92) and delve respawn/contract board (11:164 / 12:138–139).

## Testable design

Goal: "hopefully soon we can figure out better ways to get coverage without so many assertions … we may need to rethink our test strategy a bit and maybe even our code design to make it easier to test" (human 2026-11-28). The design follows Robert C. Martin (human: "take some advice from Uncle Bob"). Tests are coupled to behavior, not to structure: each kept test earns its place (Constraint 2: "remove the code it covers and it goes red where the others stay green"), and no behavior loses its red. Line counts are not a target; Constraint 2 forbids compressing tests to save lines.
Measure: python3 -c 'import subprocess,re,ast; fs=[f for f in subprocess.run(["git","ls-files","apps/agent"],capture_output=True,text=True).stdout.split() if f.endswith(".py")]; own={f.split("/")[2].removesuffix(".py") for f in fs if "/tests/" not in f}; T=[f for f in fs if "/tests/" in f]; ns=[x for f in T for x in ast.walk(ast.parse(open(f,errors="ignore").read()))]; nm=lambda x: getattr(x.func,"attr",getattr(x.func,"id","")); m=sum(1 for x in ns if isinstance(x,ast.Call) and nm(x) in ("MagicMock","AsyncMock")); p=sum(1 for x in ns if isinstance(x,ast.Call) and nm(x)=="patch" and x.args and isinstance(x.args[0],ast.Constant) and isinstance(x.args[0].value,str) and x.args[0].value.split(".")[0] in own); i=sum(1 for x in ns if isinstance(x,ast.ImportFrom) and any(re.match(r"_[a-z]",a.name) for a in x.names)); print("distance=%d mocks=%d own_patches=%d private_imports=%d" % (m+p+i,m,p,i))'
The headline is `distance`, the count of test-to-structure couplings in agent tests, all found by AST at any depth: `MagicMock(`/`AsyncMock(` calls, `patch("<module>…")` calls whose literal target starts with one of our own agent modules (Test Contra-variance: a test that names a module path breaks when a refactor moves the code), and `ImportFrom` statements that import a private `_name` (the Test Boundary). It reads 0 when no test is coupled to our structure. The ratio and test-line headline (`distance = max(tl-2*cl,0)`) were retired on 2026-11-28 when xp-plugin 1.18.0 dropped the 2x rule from Constraint 2 (PR #877, 08e70fa7). That headline rewarded the line compression the new Constraint 2 forbids. Its last reading was `distance=52004 ratio=2.63 coupling=5622` at 41615b23. Reading at adoption (develop 08e70fa7, 2026-11-28): distance=8075 mocks=4612 own_patches=2455 private_imports=1008. Limits: `patch.object`, `monkeypatch.setattr` and non-literal targets are not counted.
Principles (Uncle Bob):
- **Humble Object** (Clean Architecture ch. 23): LiveKit tools, DB transactions and event publishing become thin shells with no decisions. Decisions move to a pure core that takes and returns plain data.
- **The Dependency Rule:** the mechanics core imports no LiveKit, asyncpg or Valkey. Shells depend on the core, never the reverse.
- **Test Contra-variance** (2017) and **the Test Boundary** (Clean Architecture ch. 28): tests drive the core's public API, so a refactor that keeps behavior keeps tests green. No private imports, and no mocks of our own modules. Mock only at the shell boundary, or not at all.
- **SRP by actor:** one module per reason to change.
- TDD stays red-green-refactor. Unit tests at the core API are the permanent tests, and each tool gets one wiring acceptance test. Delete the mock-heavy unit tests this replaces (Constraint 1).
Rule: lowering the distance by deleting a test is allowed only if every behavior it covered still has a red elsewhere. A mutation that turns the deleted test red must turn a kept test red too (Constraint 2's bar).
**Candidates.** The spellcasting pilot baseline at `c8d480c2` was
`spell tests=9526 code=1949 ratio=4.89 coupling=231` and
`distance=53680 ratio=2.66 coupling=5854`. The final reading at `df5ef2c3` was
`spell tests=8714 code=2154 ratio=4.05 coupling=73` and
`distance=52511 ratio=2.64 coupling=5637`. Coupling is counted by AST at both
commits. Between those same commits, the regex coupling count went from 213
to 55 for spells and from 5222 to 5009 overall. The headline remains above 2.0×.
The extraction cards added 594 test and fixture lines across 85 removed
definitions, including one rename, for 7.0 lines per definition in aggregate.
The archived fault logs account for 106 failed runs across 83 mapped
definitions before rechecks. The timed core batches took 93.94 pytest
seconds. See the spell-core-pilot rule in .xp/system.md.

Zhael completed the held-choice, continuation and Fate restore rollout.
At `3d5b8b6523db53198201d3785732eb44a9a744f9`, the family read
`zhael tests=6799 code=672 ratio=10.12 coupling=46` and the headline read
`distance=52511 ratio=2.64 coupling=5637`. At
`a52ad34530728398a19b7049ac74a31cd16a4ae7`, the family read
`zhael tests=6816 code=915 ratio=7.45 coupling=41` and the headline read
`distance=52206 ratio=2.63 coupling=5638`. Family code grew by 243 lines
and tests grew by 17, lowering the ratio to 7.45×, still above the 2× goal.
The headline interval includes merges from develop. See the `zhael-core`
rule in [.xp/system.md](system.md).

**Cross-family roll source.** The shell supplies one roll source and
deterministic decisions take explicit rolls. Tests supply a deterministic
source in place of module-path dice patches. Trace attack, save, skill and
death-save producers through original, reroll and flip selection, held
continuations and checkpoint reload. Inventory the live producers and
consumers and map each replaced test to a kept red on a receipt, state or
event before changing the interface.

At `a52ad34530728398a19b7049ac74a31cd16a4ae7`, the agent tests contain
1,203 literal patch calls across 19 dice targets in 272 files.
`check_resolution.dice_roll` accounts for 672 calls across 222 files,
including 76 calls in 18 Zhael-family files. The next largest targets are
`check_resolution_attack.dice_roll` (256), `dice.roll` (122),
`condition_bonus.dice_roll` (35), `combat_resolution.dice_roll` (32) and
`combat_enemy_action.dice_roll` (30). The AST inventory counts calls to
`patch` or an attribute named `patch` whose first positional argument is
a string literal ending in `.dice_roll` or `dice.roll`. Dynamic targets such
as the one passed by `roll_faces` are outside that count.

Migrate the remaining families by patch count to the `rolls` fixture. Use
[ADR 0009's direct-random inventory](../docs/decisions/0009-roll-source.md#direct-random-cutover-candidates)
to migrate those producers and retire explicit `rng=` parameters as their
callers move. The reading at `0b2d19c9faeb4cb76df1c49c26cc49b73da8fc71` was
53 production functions declaring an `rng` parameter across tracked
`apps/agent/**/*.py` outside `/tests/`, counting positional-only, positional
and keyword-only parameters.

Ratchet baseline `dice_patches=1342` at `72e4eb390081d057428ea7aced7b61a11f8170d0`.
Latest reading `dice_patches=1202` at `0b2d19c9faeb4cb76df1c49c26cc49b73da8fc71`,
including the four Zhael direct-random literals. The 1,203 reading above uses
a narrower predicate.

The ratchet parses Python files under `apps/agent/tests`, including helpers.
It counts calls whose terminal callable name is `patch` and whose first
positional argument is a string literal matching
`(^|\.)(dice(_roll)?|roll|random|randint|roll_\w+|_roll_\w+)$`, containing
`.random.`, or starting with `dice.`. Computed targets, callables renamed
away from `patch`, `patch.object`, `monkeypatch.setattr` and dynamically
constructed or helper-supplied target strings are outside the scan.
The commit check requires the count to match `scripts/dice-patch-ceiling.txt`.
When the count falls, lower the ceiling in the same commit.
Sprint-tip Acceptance also checks that the count is below the baseline.

Candidates for separate rollouts, with original prefix estimates:

- Patron (10,929/2,830). Hydrated facts and durable gift and choice effects.
- Multiplayer (3,653/381). Acting-member ownership, departure and restore.
- Craft (2,523/605). Recipe, inventory and resource transitions and receipts.
- Combat (39,921/20,726). Phases, recipients, held and reaction routes, and state mirrors.

Each needs a fresh baseline, public test boundary, producer and lifecycle
inventory, existing harness, focused Acceptance and a deletion-to-kept-red
map before rollout.

## Narrated-only mechanics

Goal: Settle the missing base mechanics in the engine and certify the remaining spoken combat behaviors.
Measure: python3 -c 'import re; s=open("docs/milestones/14_engine_completeness.md").read(); b=re.search(r"^### Milestone 14\.1 .*?(?=^### |\Z)",s,re.M|re.S).group(0); print("distance=%d" % (len(re.findall(r"^- \[ \] ",b,re.M))))'
Candidates: M14.1 reactions, the 71 unwired spells in `docs/milestones/03_spell_ledger.md` (Wild Shape shipped in sprint wild-shape, 2026-11-26), Rally, oaths, crafting, companion effects, world-risk integration and voice certification. Inputs include M9.1, Phase 11 and M15.1. Patron synergy clauses stay in M8.3.

## Gameplay systems

Goal: Deliver the remaining async, companion, guidance, creation, exploration and player resonance systems.
Measure: python3 -c 'import re; s=open("docs/milestones/14_engine_completeness.md").read(); b=re.search(r"^### Milestone 14\.2 .*?(?=^### |\Z)",s,re.M|re.S).group(0); print("distance=%d" % (len(re.findall(r"^- \[ \] ",b,re.M))))'
Candidates: M14.2 mini-quests, check-ins, quest hints, companion refusal, culture placement, Tier 2 locations, cross-session travel, bard performance and affect. Phase 11 supplies world state and M15.1 supplies authored inputs.

## Audio and HUD

Goal: Deliver designed audio navigation, spatial sound, adaptive music and glanceable HUD support.
Measure: python3 -c 'import re; s=open("docs/milestones/14_engine_completeness.md").read(); b=re.search(r"^### Milestone 14\.3 .*?(?=^### |\Z)",s,re.M|re.S).group(0); print("distance=%d" % (len(re.findall(r"^- \[ \] ",b,re.M))))'
Candidates: M14.3 audio compass, spatial DSP, music stems, navigation fallback and faction standing. Uses existing audio playback, location state and reputation.

## Multiplayer and social

Goal: Deliver the designed party, discovery, private voice and guild experiences.
Measure: python3 -c 'import re; s=open("docs/milestones/14_engine_completeness.md").read(); b=re.search(r"^### Milestone 14\.4 .*?(?=^### |\Z)",s,re.M|re.S).group(0); print("distance=%d" % (len(re.findall(r"^- \[ \] ",b,re.M))))'
Candidates: M14.4 group companion behavior, raids, encounter merge/fork, matchmaking, private audio, guilds and independent NPC agents. Depends on existing voice transport and the cost model.

## Platform

Goal: Enforce the designed consent, moderation and entitlements for player-facing operation.
Measure: python3 -c 'import re; s=open("docs/milestones/14_engine_completeness.md").read(); b=re.search(r"^### Milestone 14\.5 .*?(?=^### |\Z)",s,re.M|re.S).group(0); print("distance=%d" % (len(re.findall(r"^- \[ \] ",b,re.M))))'
Candidates: M14.5 structured PvP, moderation layers and Session Tone, and monetization. Uses the session, voice and discovery surfaces.

## Content coverage

Goal: Fill the remaining authored world, encounters and MVP story content.
Measure: python3 -c 'import re; print("distance=%d" % (len(re.findall(r"^- \[ \] ",open("docs/milestones/15_content_coverage.md").read(),re.M))))'
Candidates: M15.1 events, quests and hints, NPCs, locations, creature homes, gathering, undead, starter openings, prices and Sessions 4–5. Depends on the corresponding Phase 9, 11, 12 and 14 systems. Inventory role pools stay under Selling.

## Engine stands apart from content

Goal: "separating the game system from the content itself, since eventually we are going to have to add a LOT of content to make the game world come alive, and it doesn't seem to make sense that to do so we need to change the game engine itself" (human 2026-11-28). The first step is that the combat core stops depending on content. Named encounters, gods, races and abilities register their action kinds and effects with the core, and the core never imports them. Adding an encounter or ability then changes content and its own module, not `combat_*.py`.
Measure: python3 scripts/engine_content_measure.py
`distance` is `imports + family_literals + family_identifiers` in `apps/agent/combat_*.py` and `apps/agent/creature_*.py` (the creature loader joined 2026-12-14, human: "Yes, widen the measure"), as read by `scripts/engine_content_measure.py` on the shipped pack. `imports` counts import statements of agent modules named for content. `family_literals` counts string constants that either equal a term only registered family owners use (an owner creature id, or an action `kind` that appears only on rows carrying `encounter_family` in `creatures.json`), or are identifiers led by a registered family key from `encounter_families.json` (`choir_aura`). `family_identifiers` counts attribute, name, keyword, parameter and definition names led by a registered family key (`state.choir_encounter`, `actor.still_dormant`), except uses of a content module the file imports, which `imports` already counts. Widened 2026-12-13 (human: "Yes, widen the measure. Let's do this right") after the encounter-registry sprint's review found family knowledge kept as literals that the import count could not see (retro of v0.114.0). The classification lives in `scripts/encounter_import_guard.py` (`content_modules`, `family_vocabulary`), which the land-tier guard shares. A module is named for content if its first `_`-token is a god id (`content/gods.json`), a race id (`content/racial_resonance_bonuses.json`), the second token of a `hollow_*` encounter template id (`content/encounter_templates.json`), or one of `wild`, `lost`, `first`, `mentor`. `modules` is the number of distinct content modules imported. `packet_lines_added_6w` (lines added to `combat_packet*.py` in 42 days) is reported, not scored. Limits: `patron_*`, `oath_*` and per-spell modules (`spell_invisibility`) are not counted, and a content module named with a new prefix escapes until its token joins a content file or the literal set. The registered keys in `ability_modules.json` also count as literals and identifiers when the full key matches contiguous underscore-delimited tokens anywhere in the spelling. A measured filename containing a registered ability key contributes one identifier row at line 0. Unregistered families (Lost Scout, Thyra, gods) contribute through imports. Constant string expressions (`+` of constants, f-strings with only constant parts, `"".join` of constants) are folded before matching, and their parts are still visited, so a term inside a longer constant counts too (sprint architect-geometry). Prose inside long strings (the combat prompt) is not counted. A family kind that a non-family creature also uses (`attack`) is not counted. Reading at creation (develop 08e70fa7, 2026-11-28): distance=134 modules=27 packet_lines_added_6w=824. Reading after the widening (develop 5a494322, v0.114.0, 2026-12-13): distance=125 imports=61 modules=13 family_literals=32 family_identifiers=32 packet_lines_added_6w=851. The import-only reading at the same commit was 61. Reading after encounter-state (develop e9d682dc, v0.115.0, 2026-12-14): distance=70 imports=59 family_literals=11. Reading after architect-geometry (sprint branch 159a068f, 2026-12-14): distance=41 imports=41 modules=10 family_literals=0 family_identifiers=0; every remaining import is a family not yet registered. Reading after widening to `creature_*.py` (develop a1d2764d, 2026-12-14): distance=63 imports=42 modules=11 family_literals=16 family_identifiers=5; the 22 added are the loader's per-family branches in `creature_combat.py`, `creature_combat_effects.py` and `creature_schema.py`.
Candidates: an action-kind registry that `_resolve_action_packet` (`combat_packet.py:95`, 401 lines, 23 keyword-only params) dispatches through instead of branching on choir, still, thyra_bramble_wall, riftbreaker and wild_shape (lines 13-46 and 148-199). Move the architect, choir and still families (18 of the 27 modules) behind it first. 39d3dad8 extracted encounter action kinds once, and the branches came back, so the registry needs the core's import list held at zero for content. Source: the xp-plugin v1.18.0 design audit (2026-11-28; one ability touched 20 combat files in cad50c78). Later steps take the same separation to check resolution, conditions and the prompt layer. Done in sprint architect-geometry: the Architect geometry roles, `reaction_windows.py`'s `summon_constructs`, and #941 (the pack row is the only owner of family membership). Next: register the remaining families (Wild Shape, Thyra, Zhael, mentor variants, Aelora, Lost Scout, first episode, Veythar, Draethar); move each family's load-time creature rules (deferred-effect exemptions in `creature_combat_effects.py`, the `named` role in `creature_combat._translate`, the Entomb duration exemption in `creature_schema._legality`) into a per-family data hook the creature loader reads without spelling a family key (architect-geometry design review, older shape; the Measure counts them since 2026-12-14); `movement_tools.py` names `still_charm`/`still_scene` for the party-departure lock; a registered departure role should take it (outside `combat_*.py`, so the Measure does not count it).

## Test helpers stand apart from the pack

Goal: no test module imports from a `test_*` module that runs on the other game pack. Setup shared by fixture-pack and shipped-pack tests lives in pack-neutral `_*_fixtures.py` helper modules (human 2026-12-12, accepting the fixture-units retro proposal). Today a fixture-pack test module doubles as a helper library for shipped-pack tests, so an edit to it can red a shipped test in another process, and nothing in the edited file warns of it. Sightings: the gathering mock red at land (30a108d4), the prompt renderer red at the sprint tier (0201a1f0), fixture-units design F2–F4 (15 helpers copied verbatim across five twin pairs), and fixture-combat L151.
Measure: python3 scripts/pack_test_import_guard.py --measure
`distance` counts `from <module> import` statements in `apps/agent/tests/**/*.py` whose module resolves to a `test_*` file in the other pack. The Measure uses `scripts/pack_selection.file_pack`, the selector used by Proof and the land guard. `files` (importing files) is reported, not scored. Limits: relative imports and `import x` forms are not counted, and an edge inside one pack is not counted. Reading at creation (sprint-fixture-close 585a0291, 2026-12-12): distance=458 files=192.
Candidates: move the helpers that both packs import out of their `test_*` modules into `_*_fixtures.py` modules, starting with the most-imported modules. Fold the `*_shipped.py` twins' copied helpers into those modules (fixture-units design F4). Land rejects new edges and requires removed edges to be deleted from the inventory in the same commit. Review inventory changes as deletions only.

## Prompt caching on every LLM path

Goal: "we really want to leverage that as much as we can" (human 2026-12-12, on prompt caching). Every LLM call path reuses a cached prompt prefix, and that reuse is measured against the provider's own usage numbers, not a model of them (Constraint 10). `docs/cost_model.md` prices the session on the system prompt being cached at 0.1× input. At creation, no live path is verified. Gameplay runs on GPT-6 Luna (`gameplay_llm.py`) with only provider-automatic caching and no `prompt_cache_key`. The five Claude Haiku background paths set no `cache_control`. The one probe, `test_combat_cache_prefix.py`, measured only the Anthropic rollback, and it was always skipped (deleted in sprint fixture-close).
Measure: python3 -c 'import glob,re; P=["gameplay_luna","narration","companion_idle","god_whisper_generator","session_summary","world_news"]; ok=lambda p: any(re.search(r"^(cached_share: (0\.[5-9]\d*|1(\.0+)?)|uncacheable: \S)",open(f).read(),re.M) for f in glob.glob("docs/research/prompt_cache/"+p+".md")); m=[p for p in P if not ok(p)]; print("distance=%d missing=%s" % (len(m),",".join(m)))'
`distance` counts LLM paths with no record at `docs/research/prompt_cache/<path>.md`. A record counts when it carries `cached_share: <0.5 or more>`, the share of prompt tokens the provider reported as cache reads across a repeated-session human-approved paid run. It also counts when it carries `uncacheable: <reason>`, for example a prompt below the provider's minimum cacheable length. Paths: gameplay_luna, narration, companion_idle, god_whisper_generator, session_summary, world_news. A new LLM path joins the list. Reading at creation (sprint-fixture-close 9a29ff02, 2026-12-12): distance=6.
Candidates: first a paid measurement harness that runs a multi-turn gameplay session and each background generator twice, and reads `prompt_cached_tokens`/`cache_creation_tokens` from the provider usage (`token_tracker.py` already collects them per request). Then the fixes it points at: a stable Luna prefix (static instructions first, per-turn state last) with `prompt_cache_key` per session; `cache_control` on the Haiku system blocks that clear the minimum length; and a fast-lane guard that the cached prefix is byte-stable across turns, which `test_warm_layer_during_combat.py` already does for combat. Each paid run needs its own human approval.

## Each LLM use runs on a model chosen by eval

Goal: "We don't actually have a production setup yet, and we should probably do some evals to pick the best model and effort for each use. We should create a milestone for that." (human 2026-12-13). Each LLM use runs on the model and reasoning effort that a recorded eval chose, and the paid acceptance tests drive that same choice. At creation, nothing has been chosen by eval. `llm_config.py` and `gameplay_llm.py` name GPT-6 Luna for gameplay voice and Claude Haiku for background text. The training, errand and combat-reaction paid tests drive Haiku with a comment calling it the production model; only `test_gather_continuation.py` drives Luna.
Measure: python3 -c 'import glob,re; P=["gameplay_voice","narration","companion_idle","god_whisper_generator","session_summary","world_news"]; ok=lambda p: any(re.search(r"^chosen: \S+ effort=\S+$",open(f).read(),re.M) for f in glob.glob("docs/research/model_eval/"+p+".md")); m=[p for p in P if not ok(p)]; print("distance=%d missing=%s" % (len(m),",".join(m)))'
`distance` counts LLM uses with no eval record at `docs/research/model_eval/<use>.md` carrying a line `chosen: <model id> effort=<level>`. The record also names the candidates, the scenarios, the scores, the cost per session and the latency. Uses: gameplay_voice, narration, companion_idle, god_whisper_generator, session_summary, world_news. A new LLM use joins the list. Reading at creation (sprint-fixture-close 2c88597e, 2026-12-13): distance=6.
Candidates: first an eval harness over recorded gameplay scenarios (tool selection, refusal narration such as #937, latency to first audio, cost), runnable per candidate model and effort, with each paid run approved by the human. Then point each use and its paid acceptance tests at the chosen model through one owner (Constraint 8), so a test cannot drift from production. This interacts with "Prompt caching on every LLM path": a model change moves the caching provider.

## Every provider call is costed, and a play session has a price

Goal: "We should track the cost of these runs, and the calls in general. We will want to understand how expensive a play session is." (human 2026-12-13). Every paid provider call (LLM, STT, TTS) records its usage and USD cost against its session, and a session's total cost can be read from the database. Approved paid test runs report what they spent. At creation nothing records USD. `token_tracker.py` keeps per-request token counts in memory and logs them, `docs/cost_model.md` estimates a session on paper, and one multiplayer test computes `stt_cost_usd` for itself. Paid runs 1–5 of sprint fixture-close have no recorded cost.
Measure: python3 -c 'import subprocess; P=["gameplay_llm","narration","companion_idle","god_whisper_generator","session_summary","world_news","deepgram_stt","inworld_tts"]; src=subprocess.run(["git","grep","-h","cost_ledger.record(","--","apps/agent/*.py",":!apps/agent/tests"],capture_output=True,text=True).stdout; m=[p for p in P if chr(34)+p+chr(34) not in src]; print("distance=%d missing=%s" % (len(m),",".join(m)))'
`distance` counts provider call paths whose non-test agent code has no `cost_ledger.record("<path>", ...)` call. Paths: gameplay_llm, narration, companion_idle, god_whisper_generator, session_summary, world_news, deepgram_stt, inworld_tts. A new provider path joins the list. Reading at creation (sprint-fixture-close 16b806f9, 2026-12-13): distance=8.
Candidates: first one owner for prices and the ledger (Constraint 8). One price table per provider and model, with its source and date. One `cost_ledger.record` that writes usage and USD per call, keyed by session and player, into a table that a server or report reads. Start with the gameplay LLM, using the usage `token_tracker.py` already collects, then STT seconds and TTS characters. A paid-run report plugin can print the run's total from the same ledger. Then a session cost readout checked against `cost_model.md`. Relates to "Prompt caching on every LLM path" (cache reads change the price) and "Each LLM use runs on a model chosen by eval" (cost per session is an eval score).

## SessionData split by actor

Goal: `SessionData` (`apps/agent/session_data.py`) stops being one object every subsystem writes. It splits by who changes each field: creation, combat locks, multiplayer ownership, HUD caches, metrics and timers, and agent handoff. Source: the xp-plugin v1.18.0 design audit (2026-11-28). `player_id` raising during another player's turn traces to the sprint-057 retro's guest-write bug and about 7 follow-up commits.
Measure: python3 -c 'import ast,subprocess; c=[n for n in ast.parse(open("apps/agent/session_data.py").read()).body if isinstance(n,ast.ClassDef) and n.name=="SessionData"][0]; f=sum(isinstance(x,ast.AnnAssign) for x in c.body); add=sum(int(l.split()[0]) for l in subprocess.run(["git","log","--since=42.days","--numstat","--format=","--","apps/agent/session_data*.py"],capture_output=True,text=True).stdout.splitlines() if l.split() and l.split()[0].isdigit()); print("distance=%d fields=%d lines_added_6w=%d" % (max(f-6,0),f,add))'
`distance` is the number of annotated fields on `SessionData` beyond the six actor parts. `lines_added_6w` (lines added to `session_data*.py` in 42 days) is reported, not scored. Reading at creation (develop 08e70fa7, 2026-11-28): distance=46 fields=52 lines_added_6w=27.
Candidates: start with the multiplayer owner/acting-player fields and the four `pre_*_agent_type` handoff slots. SessionData has 180 source and 301 test importers, so each part moves behind accessors in a story of its own.

## One owner per rule across languages

Goal: the duplication between Python and TypeScript ends (human 2026-11-28: "i thought we were trying to limit that in general"). Constraint 8 now says each rule, price, schema or kind list has one owner; the other side reads the owner's result from the database or validates against the one schema file. The duplicated pairs are listed in `docs/milestones/16_one_owner_per_rule.md`.
Measure: python3 -c 'import re; print("distance=%d" % len(re.findall(r"^- \[ \] ",open("docs/milestones/16_one_owner_per_rule.md").read(),re.M)))'
`distance` is the number of unchecked pairs: 18 game rules computed twice, 27 content loaders, 7 enum lists and 9 wire contracts. The inventory came from a read-only sweep at 5a15cd1b (names, shared literals, content parsers, payloads, co-change). A pair found later is added as a box. Reading at creation (2026-11-28): distance=61.
Candidates: M16.1 first, because a drifted rule gives a player a different result through REST than through voice. Image asset id (#879) has already drifted, then sale pricing, repair quote, the slot model and effective max HP. Several TS twins have no production caller (creature_tiers, inventory_pools, traveling_merchant, the creature validators) and only need deleting. M16.2 shares the schema step of "Engine stands apart from content": the content schema files under `content/schema/` are where new content kinds get declared.

## Session init samples derive from one base

Goal: every full session_init payload written by hand in tests, fixtures and dev tools derives from one wire base, so a field the session_init schema adds is edited in one place (human 2026-12-21, accepting lesson #993 as the next milestone). Hand-built copies redded e2e:chromium on 12-20 (the quest condition kind) and native session-gestures on 12-21 (a fixture addressed to `player_1`).
Measure: python3 -c 'import json,os; ev=json.load(open("packages/shared/fixtures/event_wire.json"))["events"]; e=sum(isinstance(v,dict) and v.get("type")=="session_init" for v in ev.values()); n=os.path.exists("apps/agent/tests/native_transport/session_init_fixture.json"); t="type: \"session_init\"" in open("e2e/fixtures/session.ts").read(); d="type:\x27session_init\x27" in open("apps/server/src/debug-page.ts").read(); print("distance=%d wire=%d native=%d e2e=%d debug=%d" % (abs(e-1)+n+t+d,e,n,t,d))'
`distance` counts the hand-written full session_init payloads beyond one base: each extra session_init event in event_wire.json (or a missing base), the native transport JSON fixture, e2e's literal and the debug page's literals. Blind spot: a new hand-written copy at an unnamed site is not counted; slate and story reviews look for one. Reading at creation (develop a82be683b, v0.124.6, 2026-12-21): distance=6 wire=4 native=1 e2e=1 debug=1.
Candidates: sprint session-init-base (wire base and deltas, native fixture, e2e and debug page).

## Catalog admission from one registry

Goal: content check, the seed gate, startup preflight and the test catalog fixtures build catalog admission, voice-reference inputs included, from one registry (human 2026-12-15, accepting lesson #913; pairs with xp-plugin 1.23.0's high cohesion, loose coupling and one owner per rule). Today each composes admission by hand. In game-pack, the content checker missed the row-parser legality that seeding enforced. In pack-contract, `admit_voices` inputs were hand-built at four sites (design F4, fixer dba3ec44).
Measure: python3 -c 'import subprocess; F=["scripts/seed_catalogs.py","scripts/content_agent_catalogs.py","scripts/world_content_references.py","apps/agent/production_preflight.py","apps/agent/tests/catalog_fixtures.py"]; o=subprocess.run(["git","log","--no-merges","--since=30.days","--format=%x00%H","--name-only","--"]+F,capture_output=True,text=True).stdout; c=[b for b in o.split(chr(0))[1:] if len([l for l in b.splitlines()[1:] if l.strip()])>1]; print("distance=%d" % len(c))'
`distance` counts commits in the last 30 days, on the checked-out branch, that change two or more of the five admission files together. A catalog added or renamed through one registry touches one of them. Reading at creation (develop fba812360, 2026-12-15): distance=16. The lesson's own reading was 12 since 2026-11-01. Target: 0 over the 30 days after the registry lands.
Candidates: one admission registry that `seed_catalogs.PYTHON_CATALOGS`, `content_agent_catalogs`, `world_content_references`, `production_preflight.CATALOGS` and `tests/catalog_fixtures.py` all read; then fold the voice-reference inputs into it.

## Packs load only the families they register

Goal: a game pack loads no code for an encounter family its `encounter_families.json` does not register (human 2026-12-15, accepting the lead's finding from story-creature-family-translate plan review). The fixture pack registers the Architect and Choir but not Still. At the initial reading its runtime loaded `still_charm`, `still_encounter` and `still_illusions` through direct engine imports in discovery, resurrection, cleanse, movement, the patron gateway, scene tools, the background process and condition sources. Those edges fell outside the Engine Measure's `combat_*`/`creature_*` scope.
Measure: python3 -c 'import ast,json,sys; sys.path.insert(0,"scripts"); from encounter_import_guard import AGENT, content_modules; R=lambda p: set(json.load(open(p+"/content/encounter_families.json"))); s=R("games/divineruin")-R("games/fixture"); c=content_modules(); fam=lambda n: n.split("_")[0] in s; nm=lambda x,a: ((a.name if isinstance(x,ast.Import) else x.module) or "").split(".")[0]; e=sorted({(p.stem,nm(x,a)) for p in AGENT.glob("*.py") if p.stem not in c and not fam(p.stem) for x in ast.walk(ast.parse(p.read_text())) if isinstance(x,(ast.Import,ast.ImportFrom)) and getattr(x,"level",0)==0 for a in (x.names if isinstance(x,ast.Import) else [x]) if fam(nm(x,a))}); assert s and c, "measure inputs missing"; print("distance=%d importers=%d" % (len(e),len({a for a,_ in e})))'
`distance` counts import edges from non-content agent modules (outside `encounter_import_guard.content_modules()`) into modules of a family the shipped pack registers and the fixture pack does not. Lazy imports count. Reading at creation (sprint-creature-families 9db80d52b, 2026-12-15): distance=10 importers=8. Target: 0.
Blind spots: the Measure excludes content modules, and the fresh-process fixture-pack test (`test_fixture_pack.py`) covers that exclusion. The Still's executable action contract was renamed at sprint-pack-families close from `action_contracts_still` to `still_action_contracts`. It now follows the `still_*` naming rule, so the Measure's prefix rule and the import guard see it. The guard reads every `games/*/content/encounter_families.json`.

## Names are easy to say and hear

Goal: "this is an audio first game, and we don't want screw ups just because a name is hard to pronounce" (human 2026-12-23). Every name a player says or hears is on one list in the pack with its pronunciation, the voices say it that way, the speech recognizer hears it, and a new name passes the same test before it ships.
Measure: python3 scripts/names_measure.py
`distance` is `retired` plus `untested`. `retired` counts tracked files that hold a name replaced on 2026-12-23, in text or path, outside history records. `untested` counts shipped names without a passing voice test: 5 clips in 6 heard correctly, over at least 6.
Candidates: people saying the names in a real room, and the live recognizer stream; the trials used synthetic voices and one-request recognition. Near neighbours that both pass but a person may mix up: Kael and Kaelen, Hessa and Ressa, Torin and Doran.


## A change reruns only the tests that can see it

Goal: a sprint or free patch reruns the acceptance tests that can see its change, not nearly all of them (human 2026-12-24). Proxy: a tracked file keys at most 20 acceptance and Playwright tasks on average.
Measure: python3 -c 'import math,re,subprocess; s=subprocess.check_output(["python3","scripts/proof_key_breadth.py"],text=True); n,m,f=re.fullmatch(r"distance=(\d+) mean=([\d.]+) files=(\d+)",s.splitlines()[0]).groups(); print(f"distance={max(0,math.ceil(float(m))-20)} mean={m} files_above_20={n} files={f}")'
Baseline at `919428fe94870c6ccce3d25434bf694ac9a6974a` was distance 51, mean 70.4, and 887 of 3,519 files above 20 tasks. The above-target file count is informational. Registry and registration inputs reach nearly every acceptance task. The proxy read mean 12.2, distance 0, when the first patch landed on 2026-12-24. The goal stays open: in a replay of landed merges on 60 sampled tasks, free patches on agent code fell to 7-38%, but 12 of 19 sprint merges still rerun 90% or more.
Candidates: narrow the registration inputs (scripts/proof_registration_inputs.py keys each registry, its registration files and four schemas on about 443 tasks), then the package manifests and the stack script. Score sprint merges directly once the proxy stops moving.


## Proof works out what a test reads

Goal: Proof derives the content files, schemas and migrations an acceptance test reads from the test's declared pack, fixtures and imported readers, so adding an acceptance file needs no edit to a list of test names (human 2026-12-24).
Measure: python3 -c 'import subprocess; o=subprocess.run(["git","log","--no-merges","--since=30.days","--numstat","--format=","--","scripts/proof_runtime_inputs*","scripts/proof-runtime*"],capture_output=True,text=True,check=True).stdout; a=sum(int(l.split()[0]) for l in o.splitlines() if l[:1].isdigit()); print("distance=%d added=%d" % (max(0,a-60),a))'
Counts lines added over the last 30 days, with a target of at most 60. It read distance 243 on 2026-12-24 at `e399e6a52`. A module or data file split from `scripts/proof_runtime_inputs.py` keeps one of the two filename prefixes, so it stays counted.
Candidates: the published card free-proof-inputs-derived.

## An acceptance test names its own Proof family
Goal: each acceptance test states its family where the test lives, or Proof derives it, so adding or splitting an acceptance file needs no edit to a central pattern list and no family claims files by a name suffix (human 2026-12-24, accepting the region-gates retro's proposal).
Measure: python3 -c 'import subprocess; o=subprocess.run(["git","log","--no-merges","--since=30.days","--numstat","--format=","--","scripts/proof-famil*"],capture_output=True,text=True,check=True).stdout; a=sum(int(l.split()[0]) for l in o.splitlines() if l[:1].isdigit()); print("distance=%d added=%d" % (max(0,a-60),a))'
Reading 2026-12-24: distance=493 added=553. Target: at most 60 lines added to `scripts/proof-famil*` over the 30 days after landing.
Candidates: after sprint region-lands. The combat family claims every `*_shipped.py` acceptance file, so a non-combat one with no exclusion and no entry of its own is filed under combat silently.

## Every native journey runs on Android too

Goal: every journey we run on the iOS simulator also runs on Android. The nightly runs half on each platform and swaps them the next night, so each journey runs on each platform at least every 48 hours (human 2026-12-24).
Measure: python3 -c 'from pathlib import Path; import re; f=sorted(Path("apps/mobile/.maestro").glob("*.yaml")); assert f, "no journeys found"; m=[p.name for p in f if not re.search(r"(?m)^\s+- android\s*$", p.read_text().split("\n---",1)[0])]; print("distance=%d journeys=%d" % (len(m),len(f)))'
`distance` counts journeys whose Maestro header has no `android` tag. The harness must choose Android journeys by that tag, so a tagged journey is one the nightly runs. Reading at creation (develop 4eccfead4, 2026-12-25): distance=11 journeys=11. Target: 0, or only exceptions the human accepted, each with a written reason. The Android screen port moved the reading to distance=2 journeys=11, and Choir to distance=1.
The Measure cannot see the nightly rotation. Three checks close the milestone beside it:
- [x] One run builds, installs and passes launch and auth-form on an emulator this checkout owns.
- [x] The nightly runs every journey once, about half on each platform, and swaps the next night. Launch and auth-form run on both.
- [x] The nightly report names each journey's last pass per platform and flags any older than 48 hours.
Accepted exception (human 2026-12-25): `native-transport.yaml` stays iOS-only and runs every night. Microphone injection through the Android emulator's gRPC `injectAudio` reached the app's track in 1 of 5 runs. In the other four runs the emulator's capture device looped on read errors from the start of recording.

## The warm build is given its facts

Goal: `build_warm_layer` receives one instant and every loaded fact it renders as required arguments. It derives the period from the instant, reads no clock and loads nothing itself. Tests drive it through `warm_layer.py` or seeded rows (approved by the human 2026-12-25; from the world-drift retro).
Measure: python3 -c 'import subprocess; o=subprocess.run(["git","log","--no-merges","--since=30.days","--numstat","--format=","--","apps/agent/warm_*.py"],capture_output=True,text=True,check=True).stdout; a=sum(int(l.split()[0]) for l in o.splitlines() if l[:1].isdigit()); print("distance=%d added=%d" % (max(0,a-80),a))'
`distance` counts lines added to the warm modules over 30 days, above 80. Reading at creation (develop 1addbc151, 2026-12-25): distance=339 added=419, of which 158 are the extraction of `warm_layer.py`. Target: 0 over the 30 days after the refactor lands.
The Measure cannot see the refactor itself. One check closes the milestone beside it:
- [x] `build_warm_layer` has no optional fact, no clock read and no loading fallback.
Why: a caller that omits the instant gets one period's scene with another period's weather, and no error. Candidate: one card, because the call appears in 22 Python files, nearly all tests (issue #1043).
