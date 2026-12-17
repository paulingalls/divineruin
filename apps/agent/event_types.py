"""Canonical game event type constants.

These strings are sent over the LiveKit data channel to the client.
Keep in sync with apps/mobile/src/audio/event-types.ts.
"""

from world_schema import schema_const

# Audio / music
PLAY_SOUND = "play_sound"
SET_MUSIC_STATE = "set_music_state"

# Dice
DICE_ROLL = "dice_roll"
DICE_RESULT = "dice_result"  # client-only alias for DICE_ROLL

# Session lifecycle
SESSION_INIT = "session_init"
SESSION_END = "session_end"
LEAVE_REQUESTED = schema_const("wire/player_hints.schema.json", "$defs", "leaveRequest", "properties", "type")

# Location
LOCATION_CHANGED = "location_changed"

# Combat
COMBAT_STARTED = "combat_started"
COMBAT_ENDED = "combat_ended"
# Combat HUD condition + tracker push (M12). Combat start emits directly after COMBAT_STARTED;
# every pause commit (ally pass, reaction window) and non-terminal Beat-4 wrap uses the buffered
# EventSink after building from their current state. Rolled-back pause/wrap transactions therefore
# publish nothing, and a terminal wrap relies on COMBAT_ENDED + hudStore.clearCombatState instead.
#   Packet: {round, combatants:[{id, name, isAlly, hpCurrent, hpMax,
#           conditions:[{type, stacks, source}], isActive}]}
# `round` reflects the supplied current state; at wrap that is the newly entered round. `isActive`
# marks the next-up live actor (fallen/dead skipped). Conditions carry {type, stacks, source} only.
# Mirror const in apps/mobile/src/audio/event-types.ts.
COMBAT_UI_UPDATE = "combat_ui_update"

# Character
SKILL_TIER_ADVANCED = "skill_tier_advanced"
XP_AWARDED = "xp_awarded"
LEVEL_UP = "level_up"
HP_CHANGED = "hp_changed"
STATUS_EFFECT = "status_effect"
DIVINE_FAVOR_CHANGED = "divine_favor_changed"
PLAYER_PORTRAIT_READY = "player_portrait_ready"

# Inventory & quests
# ITEM_ACQUIRED combat-loot packet (M20 story-001) gains `player_id` — the recipient party member
# a round-robinned drop was granted to (combat_end.py), mirroring CURRENCY_GAINED's player_id so
# the mobile HUD filters an item overlay to the local recipient via isEventForLocalPlayer. Non-combat
# emitters (quest rewards, etc.) may omit it — the client treats an absent id as the local player's
# (back-compat, same convention as RESONANCE_CHANGED's caster_id default; VEIL_WARD_CHANGED carries
# no caster_id at all — it is scope-owned, see below).
# Mirror const in apps/mobile/src/audio/event-types.ts.
ITEM_ACQUIRED = "item_acquired"
INVENTORY_UPDATED = "inventory_updated"
ITEM_DURABILITY_HIT = "item_durability_hit"
QUEST_UPDATED = "quest_updated"
QUEST_UPDATE = "quest_update"  # client-only alias for QUEST_UPDATED

# Currency (M4.7 story-002) — coin granted on combat victory (role-scaled, calculate_currency_drop).
# Packet: {player_id, amount, currency, source, new_balance} where `amount` is the gold
# gained this victory (aggregated across all defeated enemies, converted sp->gp at the grant
# boundary via silver_per_gold — story-008), `currency` is the unit ("gold"), `source` the grant
# context ("combat"), and `new_balance` the player's resulting players.data.gold (gold crowns).
# The HUD renders a glanceable "+N gp" chip from {amount, currency}; the DM voices the haul.
# Mirror const in apps/mobile/src/audio/event-types.ts.
CURRENCY_GAINED = "currency_gained"
CURRENCY_SPENT = "currency_spent"

# Magic (M3.1)
# Resonance state push. Packet: {state, caster_id} — the qualitative state only on the game_events
# topic; the raw number never crosses to the client (no-number spec magic.md:98, story-004).
# `caster_id` (M14 story-004) names WHICH party member the state belongs to so a multi-player client
# updates its single global HUD tracker only for the local player's pushes (game-event-handler.ts
# filters on it); it defaults to the session primary. Mirror const in apps/mobile/src/audio/event-types.ts.
RESONANCE_CHANGED = "resonance_changed"

# Magic (M3.2) — Veil Ward push. Packet: {active, scope_kind, scope_id, source} (story-008,
# veil_ward_scope_model.md §6). `active` is the party's RESOLVED warded state across ALL covering
# scopes, never the toggle of the scope a producer just mutated (§3); scope_kind/scope_id name the
# scope that answered, and are null when nothing wards the party.
#
# There is deliberately NO caster_id. A ward belongs to a scope and halves EVERY caster in it, so
# every in-scope client lights its indicator — there is nothing to filter on. RESONANCE_CHANGED
# above keeps its caster_id because Resonance is per-caster. Do not "restore consistency" by adding
# one back here: that is the multiplayer bug M24 removed (§6, "Asymmetry, on purpose").
# Mirror const in apps/mobile/src/audio/event-types.ts (story-005).
VEIL_WARD_CHANGED = "veil_ward_changed"

# Magic (M3.2) — Hollow Echo result push. Packet: {band} — the qualitative band only (the dramatic
# dice overlay maps band -> label/colour; the raw roll stays server-side, no-number discipline).
# Auto-rolled by cast_spell at Overreach. Mirror const in apps/mobile/src/audio/event-types.ts (story-005).
HOLLOW_ECHO_RESULT = "hollow_echo_result"

# Magic (M3.5) — Vaelti Hyper-awareness 1-round advance warning (story-009). Bus-only,
# server-internal: emitted when a Vaelti's cast reaches Overreach and consumed by
# bg_event_handlers, which queues the DM warning speech. Not pushed to the client.
VAELTI_ECHO_WARNING = "vaelti_echo_warning"

# World
HOLLOW_CORRUPTION_CHANGED = "hollow_corruption_changed"
DISPOSITION_CHANGED = "disposition_changed"
WORLD_EVENT = "world_event"
# Emitted by check(mode=discover) on a successful discovery (M6). Server-internal:
# the warm-layer rebuild + hot-layer record consumer lands in story-003 (bg_event_handlers
# does not yet handle it). Reveals reach the player via the DM's voice, not a HUD affordance
# — so this is intentionally NOT mirrored in apps/mobile (the client ignores unknown types).
HIDDEN_REVEALED = "hidden_revealed"

# Transcript
TRANSCRIPT_ENTRY = "transcript_entry"

# Companion HUD
COMPANION_CUE = "companion_cue"

# Character creation
CREATION_CARDS = "creation_cards"
CREATION_CARD_SELECTED = "creation_card_selected"

# Archetype milestones (M2.3) — the L5 specialization fork the HUD glances (story-005)
SPECIALIZATION_CHOICE = "specialization_choice"

# Client → Agent hints
CREATION_CARD_TAP = schema_const("wire/player_hints.schema.json", "$defs", "creationTap", "properties", "type")
# L5 specialization card tapped on the HUD during gameplay (story-008). Wire value
# matches apps/mobile/src/audio/event-types.ts SPECIALIZATION_CHOICE_TAP.
SPECIALIZATION_CHOICE_TAP = schema_const(
    "wire/player_hints.schema.json", "$defs", "specializationTap", "properties", "type"
)

PATRON_ABILITIES_UPDATED = "patron_abilities_updated"
