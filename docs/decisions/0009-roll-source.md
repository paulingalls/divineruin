# ADR 0009 — Scoped dice roll source

Status — Accepted (2026-11-28).

## Context

Tests script dice by patching the resolver modules that imported `dice.roll`.
That ties each test to the current import graph. In the baseline tree, 15
production modules import `roll` directly and 27 import `dice`. There are
also 35 production modules importing `random`, including annotations and
delegations.

## Decision

`dice.roll` selects its source when called, so existing imports and aliases
such as `dice_roll` see the same source. An explicit `rng=` supplies its
own `randint`. Otherwise, a scoped source supplies it if present.
Ordinary production calls still construct a fresh `random.SystemRandom()`
per roll and draw one inclusive integer from 1 through the die size for each
die. Parsing, draw order, keep/drop and modifiers follow the same rules.

```python
with scripted_rolls({20: 19, 8: [3, 6]}):
    roll("d20")  # 19
    roll("2d8")  # 3, 6
```

A positive die size maps to a constant face or a finite queue of faces in
draw order. All faces must be integers within the die's range. The scope
copies sequences on entry. An asyncio task created inside a scope inherits
the same source and shares the queues. Finish those tasks before exiting
the scope. Draw ordering between concurrent tasks depends on scheduling.
Independent tasks can install independent scopes. Nested scopes restore
the previous source and its position.

A missing die or exhausted queue raises `RuntimeError` at the draw and
reports the die and remaining queues. A normal exit raises for unconsumed
faces or re-raises the first draw error if the caller caught it. If the
body raises or is cancelled, the scope preserves that exception and adds
any pending diagnostics as notes. Invalid script data raises `ValueError`
before entering the scope. Draw errors have a different type because
`check` interprets `ValueError` from `roll` as bad dice notation.

The acceptance test uses the registered LiveKit attack and save tools
with a real database, deterministic model input and room fixtures. It
asserts the attack and save receipts and persisted target HP.

## Rejected options

- Patching module paths ties test setup to every alias or caller involved
  in a behavior.
- Threading new `rng=` parameters through the call graph changes tool and
  resolver interfaces that have no reason to choose a source.
- A global seed ties assertions to every intervening draw and couples
  concurrent scenarios.

## Direct random cutover candidates

All 35 baseline production modules that import `random` are listed here.
Module paths are relative to `apps/agent` and test paths to
`apps/agent/tests`. “None” refers to direct source patches. Dice alias
and resolver patches still apply at their existing sites.

| Module | Draw or delegation | Patches and candidate |
|---|---|---|
| `async_rules.py` | Fresh or explicit Random for crafting d20, blessing probability, errand d20 and delegated quality selection | None. Seeded `test_async_rules.py`. Candidate for crafting and errand composition. |
| `check_resolution.py` | Random annotation, d20 through dice with optional rng | None. Candidate for explicit-rng retirement. |
| `check_resolution_attack.py` | Random annotation, weapon, critical, sneak and rider damage through dice | None. Candidate for explicit-rng retirement. |
| `check_resolution_save.py` | Random annotation, d20 and bonus dice delegated to dice | None. Candidate for explicit-rng retirement. |
| `combat_end.py` | Creates Random and passes it to reward draws | `acceptance/loot_harness.py:98`, `acceptance/test_m20_mp_combat_completeness_capstone.py:127`. Candidate for reward source ownership. |
| `combat_entry.py` | Creates Random for the encounter builder | `acceptance/test_generated_combat.py:41,181,242`, `acceptance/test_generated_combat_movement.py:102`. Candidate for encounter sampling. |
| `combat_maneuver.py` | Module or supplied RNG for escape and shove d20s, including defender and advantage | Maneuver patches and shared `random.randint` patches below. Candidate preserving Fate exclusions. |
| `combat_phase.py` | Random annotation on an unused parameter | None. Candidate for unused parameter removal. |
| `combat_reaction_contest.py` | Module or supplied RNG for reactor and opposer d20s | Contest patches and shared `random.randint` patches below. Candidate preserving held reuse and Fate exclusions. |
| `combat_resolution.py` | Random annotation, initiative and death saves via dice, optionally a supplied death face | None. Candidate for explicit-rng retirement. |
| `combat_rewards.py` | Random annotation, forwards RNG to the currency and loot owner | None directly. Covered by the `combat_end.py` reward source. |
| `condition_bonus.py` | Random annotation, d4 and upgraded d6 through dice | None. Candidate for explicit-rng retirement. |
| `crafting_resolution.py` | Random annotation, forwards RNG to async crafting | None directly. Seeded `test_crafting_resolution.py`. Candidate with async crafting. |
| `crafting_tools.py` | Fresh or supplied Random draws project duration in seconds | None. Candidate with `test_crafting_tools_projects.py`. |
| `dice.py` | SystemRandom or supplied RNG draws an inclusive face per die | SystemRandom patches below. The scoped source lands here. Existing patch callers and explicit RNG remain candidates. |
| `encounter_builder.py` | Supplied Random chooses a terminal configuration and predecessors | None directly. Patched through combat entry and seeded in `test_encounter_builder.py`. Candidate with encounter entry. |
| `encounter_loot.py` | Supplied Random runs probability gates and supplies currency and quantity dice | None directly. Generator seams in `acceptance/test_enemy_pockets.py:84`, `acceptance/test_still_anchors.py:230,277` and `test_zhael_unravel_fate_guards.py:148`. Seeded `combat/test_encounter_loot.py`. Candidate with rewards and pockets. |
| `enemy_pockets.py` | Creates Random for loot-table generation in the initialization transaction | `acceptance/loot_harness.py:92`, `acceptance/quick_fingers_harness.py:114`, `acceptance/test_enemy_pockets_fault.py:44`. Candidate with pocket checkpoint lifecycle. |
| `errand_resolution.py` | Random annotation, forwards RNG to errand outcome and risk | None. Candidate with async errands. |
| `errand_risk.py` | Fresh or explicit Random draws 1–100 | None directly. `worker_suite/test_single_activity_resolution.py:133,175` patches the risk resolver. Seeded `test_errand_risk.py`. Candidate for percentile risk. |
| `errand_tools.py` | Fresh or explicit Random draws template duration in seconds | None. Candidate for duration scheduling. |
| `experimentation.py` | Fresh or explicit Random draws recipe experimentation d20 | `_zhael_fate_exclusions.py:108`, driven by `test_zhael_fate_callers.py:359–364`. Resolver seams in `acceptance/test_common_bond_crafting.py:141–145` and `acceptance/test_crafting_skill_modifier_live.py:103–108`. Candidate preserving no-Fate behavior. |
| `gathering_tools.py` | Random annotation, forwards RNG to skill resolution | None directly. Resolver patch in `test_action_sound_cues.py:392`. Candidate for explicit-rng retirement. |
| `hollowed_hallucinations.py` | Imported choice picks an authored hallucination | `acceptance/test_hollowed_progression.py:109`. Candidate for a choice source with its own design. |
| `merchant_restock.py` | Daily, weekly and visit seeds drive inclusion, quantities, stock and sample | None. `acceptance/test_merchant_restock.py` and `acceptance/test_merchant_restock_guards.py` drive authored identities and time. Candidate preserving seeded stability. |
| `patron_synergy_combat.py` | Random annotation, critical, outnumbered and weapon d4/d6 bonuses via dice | None. Candidate for explicit-rng retirement. |
| `purification_tools.py` | Fresh or explicit Random draws each duration half | `acceptance/test_async_purification.py:44`. Candidate for duration draws. |
| `quality_outcomes.py` | Supplied Random chooses bonus properties and flaws | None. Seeded `test_quality_outcomes.py`. Candidate with crafting quality and non-die choice. |
| `query_tools.py` | Location-seeded Random passed to settlement counts and roster | None. Candidate preserving location-stable generation. |
| `settlement_generation.py` | Fresh or explicit Random draws role populations and shuffles names and personalities | None. Seeded `test_settlement_generation.py`. Counts and shuffles are separate candidates. |
| `social_tools.py` | Random annotation, forwards RNG to social skill resolution | None directly. Resolver patch in `test_communication_voice_rules.py:62`. Candidate for explicit-rng retirement. |
| `training_rules.py` | Fresh or explicit Random draws each duration half | None. Seeded `test_training_rules.py`. Candidate for duration scheduling. |
| `travel_tools.py` | Random annotation, forwards RNG to navigation skill resolution | None directly. Resolver patch in `acceptance/test_still_paradise_trap.py:154`. Candidate for explicit-rng retirement. |
| `traveling_merchant.py` | Merchant/week-seeded Random draws departure offsets with randrange(2) | None. `acceptance/test_traveling_merchant.py` and `acceptance/test_traveling_merchant_seed.py`. Candidate preserving itinerary stability. |
| `voice_replay.py` | FixedRng supplies face 20 through the resolver's explicit RNG | None. The utility patches `check_resolution.resolve_skill_check_dc` at line 314. Candidate for replay migration. |

### Maneuver patches

- `_zhael_fate_exclusions.py:61`, driven by `test_zhael_fate_callers.py:359–364`
- `acceptance/test_architect_entomb_release.py:43,77`
- `acceptance/test_mawling_dissolution_field.py:235`
- `acceptance/test_valdris_party_yield_guards.py:113`
- `test_party_aggressors.py:75`

### Shared randint patches

Both the maneuver and contest fallback paths read the module's
`random.randint`. A patch of that attribute reaches both paths, including
one qualified with `combat_maneuver.random` or `combat_reaction_contest.random`.
A patch that replaces a resolver module's entire `random` binding is local
to that resolver.

- `combat/test_prone_maneuver.py:104,126,156`
- `combat/test_beat3_hold.py:192`
- `combat/test_prone_master_immunity.py:40,94`
- `combat/test_grapple.py:279,294,313,328`
- `combat/test_stale_escape.py:81`
- `test_skill_tier_hydration.py:120`
- `acceptance/_catalog_cutover_helpers.py:272`, driven by catalog cutover acceptance
- `acceptance/test_m42_action_economy_capstone.py:108`

### Contest patches

- `_zhael_fate_exclusions.py:93`, driven by `test_zhael_fate_callers.py:359–364`
- `acceptance/test_defensive_reactions.py:86`
- `acceptance/test_disruption_reactions_guards.py:268`
- `acceptance/test_orenthel_mage_warding.py:160`
- `combat/test_melee_reach.py:318`
- `test_zhael_marshal_rally_guards.py:82`

### SystemRandom patches

- `_zhael_unravel_fixtures.py:38`
- `acceptance/choir_harness.py:50`
- `acceptance/test_hollowed_knight_fight.py:314`
- `acceptance/test_veilrender_fight.py:90`
- `acceptance/test_wild_shape_lifecycle.py:103`
- `combat/_round_checkpoint_helpers.py:213`
- `combat/test_hollowed_knight.py:74,103,315`
- `first_blood_harness.py:110,158`
- `tools/test_check.py:158` proves the default constructor still feeds tool receipts. Keep that coverage when migrating these patches.
