# Phase 16 — One Owner per Rule Across Languages

**Source:** Constraint 8 (rewritten by the human on 2026-11-28): a rule, price, schema or kind list lives in one language. The other side reads its result from the database, or validates against the one schema file. This inventory comes from a read-only sweep of develop at 5a15cd1b on 2026-11-28. It matched files by name, shared literals, content parsers, wire payloads and git co-change.

A box is checked when the pair has one owner. The reader side is then deleted, reads a database row or view the owner writes, or validates against a shared schema file under `schema/`. The checking card names the kept owner and the reader's test on the owner's real output (Constraint 8). The owner given here is a recommendation. A card may choose the other side, and records why.

Co-change is counted as TS commits / Python commits / commits touching both. Prefixes: **S** `apps/server/src/`, **H** `packages/shared/src/entities/`, **M** `apps/mobile/src/`, **A** `apps/agent/`.

### Milestone 16.1 — Game rules computed twice (18)

Fix these first. When one of them drifts, a player gets a different result through REST than through voice, and nothing fails loudly.

**Acceptance criteria:**
- [x] Image asset id (free-item-image-ids, #879). The item catalog owns the slug. Catalog checks verify tracked PNGs, and the HTTP inventory, Python snapshot and room packets use the catalog slug.
- [x] Sale quote: A/sale_pricing.py owns pricing. Craft resolution stores the quote and both collection paths pay it.
- [x] Whole-silver rounding: A/workspace.py `whole_silver` is the sole implementation.
- [x] Repair pricing is owned by Python. A/repair_item.py charges the price from A/durability.py and A/workspace.py using standing from A/disposition.py. The server quote reader and its route were deleted.
- [x] Aethos day: A/aethos_clock.py owns the calculation. story-no-disk-readers-server removed the unused TypeScript copy and its tests.
- [x] Errand gate: Postgres `errand_dispatch_refusal` (migration 079) reads authored destinations, companion restrictions, and blocked levels against top-level location danger. `test_errand_dispatch_e2e.py` drives authenticated HTTP and registered voice dispatch against the seeded gate and checks the stored template duration bounds.
- [x] Slot model: Postgres `claim_activity_slot` (migration 078) owns the three slots and the Portable Lab borrow. `test_artificer_slot_e2e.py` exercises authenticated HTTP and registered voice callers against the same rows.
- [x] Slot count and lock SQL: `claim_activity_slot` serializes each player's claims before counting occupied slots. The cross-surface acceptance races two dispatches against an empty history.
- [x] Craft duration: The recipe row owns both wait bounds. REST and registered voice creation persist them, and the REST template listing displays them. Seeded acceptance covers the shipped field-craft bounds and an independently authored interval.
- [x] Inventory allocation: PostgreSQL owns eligible counts and atomic deductions. Authenticated REST and registered voice use the same material rules, excluding stolen stacks and consuming eligible tainted stacks first.
- [x] Workspace tier: Postgres `accessible_workspaces` owns rental and Portable Lab access. Registered voice lookup and craft starts on both surfaces exercise its output.
- [x] Assigned companion. Python stamps the catalog-derived assignment in `players.data.companion.assigned_id`. Registered voice, the worker and REST read that identity; refusal remains player state.
- [x] Training cycle start: PostgreSQL owns the first-half roll, initial state and transition time for REST and both registered voice starts.
- [x] Spell-tier unlock: Python stamps unlocked tiers for REST training.
- [x] Patron favor tier. Python stamps the canonical tier on the player row. PostgreSQL uses the stored tier to capture Craft Blessing and set the same bounds for voice and REST.
- [x] Effective max HP. Python stores its calculation in `players.data.hp.effective_max`. S/character.ts reads the stored value. 14/6/2.
- [x] Creature tiers. `apps/agent/creature_tiers.py` owns the player-level bands. The shared TypeScript copy and its duplicate tests were removed.
- [x] Inventory snapshot. PostgreSQL `inventory_snapshot` owns the complete ordered projection for REST and room packets. The registered voice query builds its DM view from those same items.
- [x] Spell source admission. Python stamps the sources accepted by `validate_spell_source` alongside unlocked tiers. REST reads the stamp to list and start spell training.

### Milestone 16.2 — Content loaders and validators (27)

The engine uses one schema per pack file. The checker applies every binding in `games/divineruin/content/` and reports zero unbound catalog kinds.

**Acceptance criteria:**
- [x] Abilities. `schema/archetype_abilities.schema.json` owns row admission.
- [x] Archetypes. `schema/archetypes.schema.json` owns row admission.
- [x] Milestones. `schema/archetype_milestones.schema.json` owns row admission.
- [x] Mentor variants. `schema/mentor_variants.schema.json` owns row admission.
- [x] Role archetypes. `schema/role_archetypes.schema.json` owns row admission.
- [x] Spells. The checker, agent loader and server startup validate against `schema/spells.schema.json`. Python owns the condition, creature and scaling-order checks.
- [x] Recipes and quality bands. Recipe rows and quality tables use shared schemas. Python owns cross-catalog recipe references and quality selection.
- [x] Inventory pools. The pool schema serves the checker, Python runtime reads and the TypeScript transactional seed gate. Python owns stock references, duplicate stock identities and ordered ranges.
- [x] Traveling merchant itinerary. `schema/npc.schema.json` owns itinerary shape. The Python catalog and seed checker enforce calendar, stock and quest references.
- [x] Economy pricing row. The pricing schema serves the checker and both readers. Python owns basis-point precision, composed-rate admission and military pool references.
- [x] Training activity types. The training-type schema serves the checker, server startup and worker preflight. Python checks duration ordering.
- [x] Creature stat blocks. `schema/creatures.schema.json` owns the row shape. The checker and Python catalog readers validate it, and Python owns executable legality. TypeScript retains the interface.
- [x] Creature turn traits: `apps/agent/creature_turn_traits.py` owns admission. The reader search across packages/shared, apps, scripts and e2e finds no reference to the deleted TypeScript validator.
- [x] Damage types and affinity: `apps/agent/combat_damage_affinity.py` owns admission and reads the damage type vocabulary from `schema/spell_damage.schema.json`. The reader search across packages/shared, apps, scripts and e2e finds no reference to the deleted TypeScript validator or list.
- [x] Legendary block. Python validates authored legendary bindings and resolves combat spends. TypeScript retains the data type. Alternate-owner acceptance exercises the seeded Architect’s legendary terrain action.
- [x] Action extensions: `apps/agent/action_contracts.py` owns executable legality. The reader search finds no reference to the deleted TypeScript validators.
- [x] Still actions: `apps/agent/action_contracts_still.py` owns executable legality. The reader search finds no reference to the deleted TypeScript validator or kind list.
- [x] Encounter references. `schema/encounter_template.schema.json` owns reference shape. Python combat entry and the seed checker enforce referenced identities and Named solitude.
- [x] Encounter actions, roles and resistance tags: `apps/agent/encounter_actions.py` and `apps/agent/combat_init_validation.py` own action admission. Python reads roles from `schema/encounter_template.schema.json` and validates resistance tags against `social_resolution.RESISTANCE_TAGS`. The reader search finds no reference to the deleted TypeScript validators or lists.
- [x] Weapon proficiency. `apps/agent/weapon_proficiency.py` owns token membership. TypeScript projects the row shape. The archetype and item catalog tests cover their respective readers.
- [x] Gods and synergy clauses. The checker, agent loader and server startup validate against `schema/gods.schema.json`. Python owns archetype and engine references and patron ability identities. `god-synergy-context-rows.ts` supplies authored fidelity pins.
- [x] Companions. `schema/companions.schema.json` owns row admission.
- [x] Locations and the exit grammar. `schema/location.schema.json` serves the seed checker, the agent’s cached and cold reads, and Ajv at server startup. Python owns exit evaluation and reference checks.
- [x] Items. The item schema serves server startup and Python database and inventory reads. Python owns weapon token membership and heal and protective effect policy.
- [x] Sound catalogs. The checker, agent preflight and mobile Ajv test use the combat and action sound schemas. Python owns catalog collisions. Metro resolves each sound through its bundled asset map.
- [ ] Seeding. `TABLE_MAP` in scripts/seed_content.py owns catalog snapshot membership, with mutable tables excluded. `PYTHON_CATALOGS` dispatches Python parsers, and scripts/seed_catalogs.ts selects the tables its startup parsers read from the snapshot. The quest `global_hints` shape (keyed by stage id, three non-blank lines) is still checked by both validators and declared as a tuple in packages/shared/src/entities/quest.ts. Its only runtime reader is A/guidance_ladder.py.
- [x] Activity templates. Shared schemas admit training programs and errand templates for the checker, server startup and Python readers. Python checks program references.

### Milestone 16.3 — Shared enums and kind lists (7)

**Acceptance criteria:**
- [x] Condition names. `schema/vocabulary.schema.json` owns the names. The Python catalog checks its installed specs against the enum, content validators reference it, and shared TypeScript exposes it to the HUD.
- [x] Terrain. `apps/agent/terrain.py` owns the enum, property table and accessors. The unused TypeScript table and accessors are deleted. TypeScript location and creature rows carry terrain strings.
- [x] Region ids: games/divineruin/content/regions.json owns the ids. TS creature validation takes region ids from its caller and Python reads the seeded regions catalog.
- [x] Settlement sizes and traits. Python owns workspace size policy in `workspace.py`, economy admission in `sale_pricing.py`, and population personalities in `settlement_templates.py`. The unused TypeScript settlement and stock lists are deleted. `schema/inventory_pools.schema.json` requires hamlet, village, town and city for tier-2 quantities and also admits capital for tier-3 eligibility. `schema/pricing.schema.json` retains required settlement and personality keys for price coverage, including capital and Keldaran holds for merchant funds and trade hubs for personality modifiers.
- [x] Disposition ladder. `schema/role_archetypes.schema.json` owns the ordered ladder. Python reads it. The NPC schema references it for defaults and mentor requirements. TypeScript uses a string type. Sale pricing keeps its non-hostile subset.
- [x] Resonance states and Hollow Echo bands. A shared wire schema owns the ids. Python checks its mechanics tables at import and mobile reads the schema for event admission.
- [x] Music states. A shared wire schema drives agent publication, mobile event admission and debug buttons. The bundled track registry covers every playable state.

### Milestone 16.4 — Wire payload contracts (9)

Python produces these unless noted. The consumer validates against the producer's schema file; `packages/shared/fixtures/event_wire.json` is the starting point.

**Acceptance criteria:**
- [x] Game event types and payloads. `schema/wire/game_event.schema.json` owns event names and admission at Python publication and mobile receipt. Combat, rewards, sound, music, location, world, transcript, companion, creation, portraits, HP, patron, inventory and session end reference payload schemas and reject undeclared packet fields. Session init is tracked separately below.
- [x] Inventory refresh uses `schema/wire/inventory_snapshot.schema.json` to validate the Postgres projection in the agent, REST adapter and mobile. The real projection reaches the inventory panel through HTTP, room updates, session hydration and activity responses.
- [x] Session summary: M/session/session-summary.ts ↔ A/session_summary.py. 1/9/0.
- [x] HP changed uses `schema/wire/hp_changed.schema.json` at agent publication and mobile receipt. `A/hp_changed_payload.py` builds the payload.
- [x] Patron snapshot. Python validates against `schema/wire/patron_snapshot.schema.json` before publishing. Mobile validates targeted updates and session-init projections with a generated validator.
- [x] Player hints. Mobile encodes creation taps, specialization taps and leave requests against `schema/wire/player_hints.schema.json`. The agent admits the same schema before acting on packets.
- [x] Session init. `apps/agent/db_session_queries.py` produces the payload and `schema/wire/events/session.schema.json` owns admission. `wire-session-init.integration.test.ts` replays Python-produced receipts through the mobile reader. `apps/agent/session_hydration.py` was listed for co-change only and writes no session init field.
- [x] Valkey room and outcome keys. The server and agent share `schema/valkey/session_keys.schema.json` for key prefixes and session outcome validation.
- [x] Async activity data shape: crafting, companion errands, purification, and idle clips use `schema/async_activity.schema.json`. Training cycles use `schema/training_activity.schema.json`. The REST server and DM agent validate against both contracts.

**Out of scope:** infra pairs with no game knowledge (db, error_line, media_dir, push) and test-harness probes.
