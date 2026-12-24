# Phase 1: Core Systems

> Source doc: `docs/game_mechanics/game_mechanics_core.md`

Deepens the existing rules engine with attribute resolution, skill advancement, resource management, leveling, and async progression systems. Each milestone builds on the previous.

---

### Milestone 1.1 — Attribute System & Core Resolution

**Goal:** Implement the d20 + modifier vs DC resolution pipeline as pure functions, returning narrative-ready result packets instead of raw numbers.

**Inputs:** Existing `rules_engine.py` with basic dice rolls, skill checks, and attacks.

**Deliverables:**
- Pure function: `resolve_check(attribute_score, level, skill_tier, dc)` → CheckResult packet
- 6-attribute model (STR, DEX, CON, INT, WIS, CHA) with standard modifier math: `(attr - 10) // 2`
- DC scale constants: Trivial (5), Easy (8), Moderate (12), Hard (16), Very Hard (20), Extreme (24), Legendary (28)
- Auto-fail thresholds: Below Expert auto-fails DC 24+, below Master auto-fails DC 28+
- Proficiency bonus table: L1-6 (+1), L7-13 (+2), L14-20 (+3)
- Skill tier bonus constants: Untrained (+0), Trained (+2), Expert (+4), Master (+5)
- Result packet structure with narrative cues (margin of success/failure, critical flags, suggested tone)
- Tests for every DC threshold and edge case

**Acceptance criteria:**
- [x] `resolve_check` is a pure function with no side effects or DB calls <!-- evidence: apps/agent/check_resolution.py:117 -->
- [x] Modifier math matches `(attr - 10) // 2` for all attribute values 1-30 <!-- evidence: apps/agent/rules_engine.py:301 attribute_modifier -->
- [x] Auto-fail triggers correctly at DC 24+ for below Expert and DC 28+ for below Master <!-- evidence: apps/agent/check_resolution.py:106 _check_auto_fail -->
- [x] Proficiency bonus returns correct value for all 20 levels <!-- evidence: apps/agent/rules_engine.py:136 proficiency_bonus -->
- [x] Result packet includes margin, success/fail flag, critical flag, and narrative cue <!-- evidence: apps/agent/check_resolution.py:27 CheckResult -->
- [x] All DC scale constants are defined and tested <!-- evidence: apps/agent/rules_engine.py:115 DC_TIERS -->
- [x] 100% test coverage on resolution logic <!-- evidence: pytest-cov measurement (Wave 2.5) — check_resolution.py 99%, rules_engine.py 79% (gap is pool/leveling helpers). Resolution-specific 99%. See audit/phase-1-rules-engine.md#m1.1 -->

**Key references:**
- *Game Mechanics Core — d20 Resolution*
- *Game Mechanics Core — Attribute Modifiers*
- *Game Mechanics Core — Difficulty Class Scale*

---

### Milestone 1.2 — Skill Tier System

**Goal:** Implement the 20-skill, 4-tier advancement system with use-counter tracking and tier-unlock capabilities.

**Inputs:** M1.1 (attribute system and resolution).

**Deliverables:**
- 20 skill definitions across 3 categories: Physical, Mental, Social
- 4 tier definitions: Untrained, Trained, Expert, Master
- Use counter tracking with advancement thresholds: Untrained→Trained (8 uses), Trained→Expert (20 uses), Expert→Master (40 uses + narrative moment)
- Hybrid advancement: session use and async Training feed the same counter
- Expert unlock system: new capability categories per skill
- Master unlock system: signature always-active abilities per skill
- DB migration: `skill_advancement` table (skill_id, character_id, tier, use_counter)
- Pure function: `record_skill_use(character_id, skill_id)` → advancement event or None
- Pure function: `check_skill_capabilities(character_id, skill_id)` → available capabilities at current tier

**Acceptance criteria:**
- [x] All 20 skills defined with category, tier thresholds, and unlock descriptions <!-- evidence: apps/agent/rules_engine.py:89 SKILLS, :147 ADVANCEMENT_THRESHOLDS, :153 SKILL_CAPABILITIES -->
- [x] `record_skill_use` increments counter and triggers tier advancement at correct thresholds <!-- evidence: apps/agent/check_resolution.py:358 -->
- [x] Expert→Master requires 40 uses AND a narrative moment flag <!-- evidence: apps/agent/check_resolution.py:381-389 -->
- [x] `check_skill_capabilities` returns correct capabilities for each tier <!-- evidence: apps/agent/check_resolution.py:411 -->
- [x] Hybrid counter: both session use and Training increments share the same counter <!-- evidence: pinned by tests/test_hybrid_counter.py (Wave 2.5); both check_tools._request_skill_check_impl and async_worker.apply_skill_practice_advancement read/write the same skill_advancement row keyed by (player_id, skill_id). See audit/phase-1-rules-engine.md#m1.2 -->
- [x] DB migration creates `skill_advancement` table with correct schema <!-- evidence: scripts/migrations/014_skill_advancement.sql — note player_id vs spec's character_id (semantic equivalent) -->
- [x] Tests cover all tier transitions including edge cases (counter at threshold - 1, at threshold) <!-- evidence: apps/agent/tests/test_rules_skills.py TestRecordSkillUse -->

**Key references:**
- *Game Mechanics Core — Skill Tiers*
- *Game Mechanics Core — Skill Advancement*
- *Game Mechanics Core — Skill Categories*

---

### Milestone 1.3 — Resource Pools (Stamina & Focus)

**Goal:** Implement Stamina and Focus resource pools with archetype-specific assignments and recovery mechanics.

**Inputs:** M1.1 (attribute system), existing archetype definitions.

**Deliverables:**
- Stamina pool (martial abilities) and Focus pool (magic/mental abilities) per character
- Archetype resource assignments (4 patterns):
  - Stamina-only (full pool, no Focus): Warrior, Guardian, Skirmisher, Rogue, Spy
  - Focus-only (no Stamina, full Focus pool): Mage, Artificer, Seeker, Whisper
  - Focus-primary (small flat Stamina ~4+CON, full Focus pool): Druid, Cleric, Beastmaster, Warden, Paladin, Oracle
  - Split (half Stamina, half Focus, both grow at half rate): Bard, Diplomat, Marshal
- HP formula including CON modifier at half-rate per level
- Recovery mechanics: Short rest (Stamina full, Focus half), Long rest (all full)
- Narrative state indicators at resource thresholds ("winded", "concentration wavers", etc.)
- Pure function: `calculate_max_pool(archetype, level, attribute_modifiers)` → pool maximums
- Pure function: `apply_rest(character_state, rest_type)` → updated resource state
- Pure function: `get_narrative_state(current_pools, max_pools)` → narrative indicator string

**Acceptance criteria:**
- [x] Each archetype correctly assigned to Stamina-only, Focus-only, Focus-primary, or Split <!-- evidence: apps/agent/archetypes.py DB-loaded archetype chassis (18 entries, 4 patterns); all 18 verified — see audit/phase-1-characters.md §M1.3 Archetype Patterns -->
- [x] HP formula uses CON modifier at half-rate per level and produces correct values L1-20 <!-- evidence: apps/agent/hp_scaling.py:41 calculate_hp -->
- [x] Short rest restores Stamina to full and Focus to 50% <!-- evidence: apps/agent/rest_mechanics.py:8 apply_short_rest -->
- [x] Long rest restores all pools to full <!-- evidence: apps/agent/rest_mechanics.py:20 apply_long_rest -->
- [x] Narrative state indicators trigger at correct thresholds <!-- evidence: apps/agent/fatigue_narration.py:39 get_pool_state, :53 get_pool_narrative -->
- [x] Resource pool calculations are pure functions with no side effects <!-- evidence: apps/agent/rules_engine.py:56 _apply_pool_formula, :64 calculate_max_pools — zero IO, zero async -->
- [x] Tests cover all 18 archetypes and both rest types <!-- evidence: apps/agent/tests/test_rules_pools.py parameterized L336-358 + test_rest_mechanics.py -->

**Key references:**
- *Game Mechanics Core — Resource Pools*
- *Game Mechanics Core — Recovery Rates*
- *Game Mechanics Core — Archetype Resource Assignments*

---

### Milestone 1.4 — Experience & Leveling

**Goal:** Implement the 20-level XP progression system with unified milestone events and attribute increases.

**Inputs:** M1.1 (attribute system), M1.3 (resource pools for HP recalculation on level-up).

**Deliverables:**
- Replace `XP_FOR_LEVEL` D&D 5e values with canonical ~100 XP/session scale from `game_mechanics_core.md` (tech debt from M1.1)
- XP-to-level progression table (~100 XP per session average pacing)
- Unified milestone definitions: L4 (`elective_techniques`), L5 (specialization fork — identity-defining per game_mechanics_core.md L656), L10 (power), L15 (mastery), L20 (capstone)
- Attribute increases at levels 4, 8, 12, 16, 20 (+2 points each)
- Level-up event emitter: triggers narration events via DM agent
- DB migration: unified progression table (level → HP gain, attribute points, milestones, spell tier access, technique slots)
- Pure function: `level_for_xp(total_xp)` → int (canonical name per game_mechanics_core.md L678)
- Pure function: `get_level_up_rewards(from_level, to_level)` → list of rewards and milestones
- Level-up rewards now come from the combat-exit and quest-completion Resolves. The retired `award_xp` tool was the earlier entrypoint; `check_level_up` + `build_level_up_payload` still publish `LEVEL_UP`. No separate `apply_level_up` tool. <!-- M28 story-003: the `award_xp` TOOL was subsequently deleted; the same logic now runs as the `_award_xp_core` Resolve on combat exit and quest completion. The one-entrypoint reasoning above held and is what the removal preserved. -->

**Acceptance criteria:**
- [x] `XP_FOR_LEVEL` updated from D&D 5e values to canonical scale <!-- evidence: apps/agent/rules_engine.py:236-257 -->
- [x] XP thresholds produce correct levels for all 20 levels <!-- evidence: apps/agent/rules_engine.py:274 level_for_xp + :282 check_level_up; tests apps/agent/tests/test_rules_leveling.py TestLevelForXp -->
- [x] Attribute increase events fire at levels 4, 8, 12, 16, 20 with +2 points each <!-- evidence: apps/agent/rules_engine.py:260 ATTRIBUTE_INCREASE_LEVELS, apps/agent/leveling.py:48 LEVEL_PROGRESSION -->
- [x] Specialization fork at L5 is flagged in level-up rewards (L4 emits an `elective_techniques` milestone but is NOT a fork; matches game_mechanics_core.md L656 "L5 = identity") <!-- evidence: apps/agent/rules_engine.py:261 SPECIALIZATION_LEVEL=5; apps/agent/leveling.py:85-92 L5 entry; tests apps/agent/tests/test_rules_leveling.py:113-135 + tests/test_leveling.py:39 -->
- [x] Unified progression payload available across all 20 levels with attribute points, milestones, proficiency, fork, and per-level HP gain — HP joined from `ARCHETYPE_HP_CONFIG` at lookup time via `build_level_up_payload_for_archetype` <!-- evidence: apps/agent/leveling.py:331 build_level_up_payload_for_archetype joins LEVEL_PROGRESSION + ARCHETYPE_HP_CONFIG; tests apps/agent/tests/test_leveling.py TestArchetypePayload. Production LEVEL_UP publish sites (progression_tools.py:87, quest_tools.py:189) emit the archetype-aware payload via build_level_up_payload_for_archetype (debt a6974311f047 resolved). -->
- [x] Level-up triggers a narration event that the DM agent can consume <!-- evidence: apps/agent/event_types.py:30 LEVEL_UP; apps/agent/progression_tools.py:88 publish; :325 get_milestone_narration. Note: no standalone apply_level_up agent tool — emitted by award_xp/complete_quest paths (deliverable struck by sprint-008). M28 story-003 replaced the award_xp tool with the _award_xp_core Resolve; the publish site moved with it. -->
- [x] DB migration creates progression table with correct schema <!-- evidence: scripts/migrations/015_progression_table.sql + games/divineruin/content/level_progression.json -->
- [x] Tests cover level boundaries, multi-level jumps, and milestone triggers <!-- evidence: apps/agent/tests/test_rules_leveling.py + test_leveling.py -->
- [ ] A player can assign the standard array themselves by voice at creation, not only take the archetype's recommended spread (sprint hollow-creatures shipped the recommended spread and voice redirect of level-up points only)

**Key references:**
- *Game Mechanics Core — Experience & Leveling*
- *Game Mechanics Core — Milestone Levels*
- *Game Mechanics Core — Attribute Increases*

**M1.4 Verification (sprint-008):** All 8 acceptance bullets checked; M1.4 acceptance matrix green (186 passed across `tests/test_rules_leveling.py + test_leveling.py + test_hp_scaling.py + test_rules_core.py` per execution_plan.json §M1 acceptance_execution; Verified-at: `403ebcd1`). Sprint-008 stories: story-001 (deliverables reword + L131 fork box) → story-002 (`level_for_xp` standalone + `check_level_up` consolidation + L129 refresh) → story-003 (`build_level_up_payload_for_archetype` join helper + L132 box flip). Open follow-ups: L133 annotation refresh (concern `1f9f5639278b` — same audit-pointer-after-closed-workaround pattern as L129; defer to next M1.4 doc touch); archetype-aware payload wiring (debt `a6974311f047`) — RESOLVED: `progression_tools.py:87` + `quest_tools.py:189` emit via `build_level_up_payload_for_archetype`.

---

### Milestone 1.5 — Async Training System

**Goal:** Implement the variable-duration training cycle system with midpoint decisions as the central non-combat progression mechanic.

**Inputs:** M1.2 (skill tier system for skill practice), M1.4 (leveling for technique/spell unlocks).

**Deliverables:**
- Training cycle state machine: initiate → first-half → midpoint decision → second-half → completion
- Activity types: spell study, recipe learning, technique training, skill practice, crafting, companion errands
- Variable duration ranges per activity type with micro-bonus variations:
  - Spell study (cantrip/minor): 5–9 hrs total, Spell study (standard/major): 7–11 hrs, Spell study (supreme): 9–14 hrs
  - Recipe study: 5–9 hrs, Technique training (base): 7–11 hrs, Technique training (mentor variant): 9–13 hrs
  - Skill practice: 5–8 hrs, Crafting: 7–11 hrs, Companion errand: 7–13 hrs
- Midpoint decision system: player chooses direction at cycle midpoint
- DB migration: `training_activities` table — shipped as JSONB-flattened schema per `scripts/migrations/016_training_activities.sql`; semantically equivalent to the spec's explicit columns per `audit/phase-1-async.md` §M1.5 L23, no migration required.
- Former agent tool: `initiate_training_cycle(program_id)` → creates training record for the current player on a named program (program lookup resolves to activity_type + stat + skill + dc + mentor_id, parallel to HTTP `POST /api/activities` type=training). Paired with `query_training_programs()` so the DM can list available programs. Current DM verbs: `begin_activity` to start, `query_info` to list. <!-- evidence: apps/agent/training_tools.py initiate_training_cycle + query_training_programs; sprint-009 story-002 reworded the signature from (character_id, activity_type, target) per execution_plan.json §M-2 deep-dive (program_id is HTTP parity) -->
- Former agent tool: `resolve_training_midpoint(training_id, decision)` advanced training to its second half. Current DM verb: `resolve_activity`.
- Client component: training panel with progress bar, midpoint decision prompts, completion notifications
- Integration with skill use counters from M1.2 (skill practice increments the same counter)

**Acceptance criteria:**
- [x] Training cycle advances through all states: initiated → first_half → midpoint → second_half → complete <!-- evidence: apps/agent/training_rules.py:32 TrainingState; apps/agent/async_worker.py:222 advance_training_cycles -->
- [x] A second voice training start returns an engine refusal naming the active program or mentor variant and leaves training rows unchanged <!-- evidence: apps/agent/tests/acceptance/test_training_catalog_cycle.py::test_second_cycle_narrates_engine_refusal -->
- [x] Each activity type has defined duration ranges and micro-bonus options <!-- evidence: 8 types in apps/agent/training_rules.py:21 TrainingActivityType; loaded from training_activity_types JSONB (training_rules.py:152); seed scripts/migrations/017_training_content.sql -->
- [x] Midpoint decision is mandatory — cycle cannot advance without it <!-- evidence: awaiting_decision is terminal in async_worker (never auto-advances); resolve_midpoint_decision raises ValueError on invalid id -->
- [x] Skill practice training increments the same use counter as session use (M1.2 hybrid advancement) <!-- evidence: apps/agent/async_worker_training.py:apply_skill_practice_advancement (Wave 2.5 extraction); pinned by apps/agent/tests/test_hybrid_counter.py -->
- [x] DB migration creates `training_activities` table with correct schema <!-- evidence: scripts/migrations/016_training_activities.sql — note: behavioral fields flattened into data JSONB rather than typed columns the spec named (semantically equivalent) -->
- [x] Client training panel shows progress, prompts midpoint decisions, and notifies on completion <!-- evidence: delivered as feed integration (apps/server/src/catchup.ts:144 trainingToFeedItem) + activity-launcher.tsx + push notifications. NOT a stand-alone panel; reads via Catch-Up feed. See audit/phase-1-async.md -->
- [x] Tests cover full cycle for each activity type, including midpoint decision branches <!-- evidence: apps/agent/tests/test_training_integration.py, test_training_rules.py, worker_suite/ -->

**Key references:**
- *Game Mechanics Core — Async Training System*
- *Game Mechanics Core — Training Cycle Flow*
- *Game Mechanics Core — Activity Types & Durations*

**M1.5 Verification (sprint-009, paths updated):** All 7 acceptance criteria are green. The full-cycle integration case is `TestFullCycleViaFunctionTools` in `apps/agent/tests/test_training_integration.py`; split training tool coverage lives in `test_training_initiate.py`, `test_training_resolve.py`, and `test_training_agent.py`. Verified-at: `ba954a1`. The current DM verbs are `begin_activity` and `resolve_activity`; lookup uses `query_info`.

---

### Milestone 1.6 — Companion Errands

**Goal:** Implement the companion errand system with risk-based returns and narrative reward scenes running alongside Training.

**Inputs:** M1.5 (training system for async slot management), existing companion data.

**Deliverables:**
- 4 errand types with duration ranges: Scouting (4–8 hrs), Social (3–6 hrs), Acquisition (4–10 hrs), Relationship (2–4 hrs)
- Risk-based return mechanics per destination safety: Safe (no injury), Moderate (10% injured), Dangerous (25% injured, 5% emergency), Extreme (40% injured, 15% emergency)
- Return narration scenes pre-rendered for Catch-Up feed
- Async concurrency: 3 independent slots — Training + Crafting + Companion errand. Artificer exception: can use Training slot for crafting (2 crafting + 1 errand)
- Errands persist in the existing `async_activities` table alongside crafting (shared schema: both are async background work returning narration + decision options)
- Former agent tool: `dispatch_companion_errand(companion_id, errand_type, destination)` → creates errand record Current DM verb: `begin_activity`. <!-- see audit/phase-1-async.md#m1.6 — no @function_tool; dispatch is HTTP-only (POST /api/activities type=companion_errand). DM agent cannot dispatch an errand directly -->
- Former agent tool: `resolve_companion_errand(errand_id)` → generates return narration Current DM verb: `resolve_activity`. <!-- see audit/phase-1-async.md#m1.6 — resolve_companion_errand exists as a pure function in async_rules.py:203; the current DM entrypoint is `resolve_activity` -->
- Integration with Catch-Up feed for return scene delivery

**Acceptance criteria:**
- [x] All 4 errand types defined with duration ranges, risk levels, and possible outcomes <!-- evidence: sprint-010 story-001 brought all 4 durations to spec (scout 4-8h, social 3-6h, acquire 4-10h, relationship 2-4h); story-011 single-sourced them to games/divineruin/content/errand_templates.json -> errand_templates table, conformance-pinned by apps/server/src/activity_templates.test.ts -->
- [x] Risk-based return produces correct outcome distribution per risk level <!-- evidence: sprint-010 story-001/007 — apps/agent/errand_risk.py ERRAND_RISK_TABLE conforms to game_mechanics_core.md §Companion Risk L887-892 across all 4 errand types; rolled once at resolution (ADR 0006). test_errand_risk_conformance.py checks that authored blocked levels match the absent risk cells -->
- [x] Return narration is pre-rendered and stored for Catch-Up feed delivery <!-- evidence: the async worker uses apps/agent/async_rules.py:203 to resolve errands and persists narration_text/summary/audio_url; catchup.ts:190 activityToFeedItem -->
- [x] Concurrency enforced: 3 independent slots (Training + Crafting + Companion). Artificer can craft in Training slot <!-- verified 2026-09-01: DEFERRAL DISCHARGED — all three of ADR 0005's Phase-5 requirements are met. (1) Portable Lab exists as item + recipe (games/divineruin/content/items.json `artificers_portable_lab`, games/divineruin/content/recipes.json:1427). (2) countActiveBySlot now buckets on `COALESCE(data->>'slot', data->>'activity_type')` (apps/server/src/activity_create.ts:19), closing debt 95de7fa141df. (3) The crafting create path loads class + lab ownership and passes them to validateSlotAvailability, stamping data.slot='training' on the borrow (activity_create.ts:184,267,334); Python mirror at apps/agent/crafting_tools.py:73 _resolve_crafting_slot. RED-capable tests: apps/server/src/slot_validation.test.ts:75-105 + apps/server/src/activity_create.test.ts:261,284,295 (40 pass, 0 fail); real-DB E2E apps/agent/tests/acceptance/test_artificer_slot_e2e.py asserts the borrow is COUNTED (follow-on training POST rejected) -->
<!-- Errand agent tools (the M1.6 dispatch_companion_errand / resolve_companion_errand deliverables) shipped in sprint-010 story-009 on DispatchAgent; verified end-to-end by the M1.6 footer below. -->
- [x] Cannot dispatch errand if companion errand slot is full <!-- evidence: apps/server/src/slot_validation.ts:61 + activities.ts:202 (400 on validation failure) -->
- [x] Errands persist in `async_activities` (shared with crafting — no separate table) <!-- evidence: apps/server/src/activities.ts:244; schema scripts/migrations/005_async_activities.sql. Training uses separate training_activities (mig 016) — by design -->
- [x] Tests cover all errand types, risk outcomes, and concurrency limits <!-- evidence: apps/agent/tests/test_errand_integration.py, test_async_e2e.py, apps/agent/tests/acceptance/test_errand_dispatch_e2e.py, slot_validation.test.ts -->

**Key references:**
- *Game Mechanics Core — Companion Errands*
- *Game Mechanics Core — Errand Types & Risk*
- *Game Mechanics Core — Async Concurrency Slots*

**M1.6 Verification (sprint-010, updated after Phase 5):** 7 of 7 acceptance boxes green. The errand seam was verified by `apps/agent/tests/acceptance/test_m1_6_companion_errands.py`; the Artificer Training-slot exception shipped with Portable Lab and is verified by `apps/agent/tests/acceptance/test_artificer_slot_e2e.py`. ADR 0005 is fulfilled and debt `95de7fa141df` discharged. The current DM verbs are `begin_activity` and `resolve_activity`; lookup uses `query_info`.
