"""Names of game events and incoming player hints."""

from world_schema import schema_const

PLAY_SOUND = schema_const("wire/game_event.schema.json", "$defs", "playSound", "properties", "type")
SET_MUSIC_STATE = schema_const("wire/game_event.schema.json", "$defs", "setMusicState", "properties", "type")
DICE_ROLL = schema_const("wire/game_event.schema.json", "$defs", "diceRoll", "properties", "type")
SESSION_INIT = schema_const("wire/game_event.schema.json", "$defs", "sessionInit", "properties", "type")
SESSION_END = schema_const("wire/game_event.schema.json", "$defs", "sessionEnd", "properties", "type")
LOCATION_CHANGED = schema_const("wire/game_event.schema.json", "$defs", "locationChanged", "properties", "type")
TIME_OF_DAY_CHANGED = schema_const("wire/game_event.schema.json", "$defs", "timeOfDayChanged", "properties", "type")
COMBAT_STARTED = schema_const("wire/game_event.schema.json", "$defs", "combatStarted", "properties", "type")
COMBAT_ENDED = schema_const("wire/game_event.schema.json", "$defs", "combatEnded", "properties", "type")
COMBAT_UI_UPDATE = schema_const("wire/game_event.schema.json", "$defs", "combatUiUpdate", "properties", "type")
SKILL_TIER_ADVANCED = schema_const("wire/game_event.schema.json", "$defs", "skillTierAdvanced", "properties", "type")
XP_AWARDED = schema_const("wire/game_event.schema.json", "$defs", "xpAwarded", "properties", "type")
LEVEL_UP = schema_const("wire/game_event.schema.json", "$defs", "levelUp", "properties", "type")
HP_CHANGED = schema_const("wire/game_event.schema.json", "$defs", "hpChanged", "properties", "type")
STATUS_EFFECT = schema_const("wire/game_event.schema.json", "$defs", "statusEffect", "properties", "type")
DIVINE_FAVOR_CHANGED = schema_const("wire/game_event.schema.json", "$defs", "divineFavorChanged", "properties", "type")
PLAYER_PORTRAIT_READY = schema_const(
    "wire/game_event.schema.json", "$defs", "playerPortraitReady", "properties", "type"
)
ITEM_ACQUIRED = schema_const("wire/game_event.schema.json", "$defs", "itemAcquired", "properties", "type")
INVENTORY_UPDATED = schema_const("wire/game_event.schema.json", "$defs", "inventoryUpdated", "properties", "type")
ITEM_DURABILITY_HIT = schema_const("wire/game_event.schema.json", "$defs", "itemDurabilityHit", "properties", "type")
QUEST_UPDATED = schema_const("wire/game_event.schema.json", "$defs", "questUpdated", "properties", "type")
CURRENCY_GAINED = schema_const("wire/game_event.schema.json", "$defs", "currencyGained", "properties", "type")
CURRENCY_SPENT = schema_const("wire/game_event.schema.json", "$defs", "currencySpent", "properties", "type")
RESONANCE_CHANGED = schema_const("wire/game_event.schema.json", "$defs", "resonanceChanged", "properties", "type")
VEIL_WARD_CHANGED = schema_const("wire/game_event.schema.json", "$defs", "veilWardChanged", "properties", "type")
HOLLOW_ECHO_RESULT = schema_const("wire/game_event.schema.json", "$defs", "hollowEchoResult", "properties", "type")
FENNICK_ECHO_WARNING = schema_const("wire/game_event.schema.json", "$defs", "fennickEchoWarning", "properties", "type")
HOLLOW_CORRUPTION_CHANGED = schema_const(
    "wire/game_event.schema.json", "$defs", "hollowCorruptionChanged", "properties", "type"
)
DISPOSITION_CHANGED = schema_const("wire/game_event.schema.json", "$defs", "dispositionChanged", "properties", "type")
WORLD_EVENT = schema_const("wire/game_event.schema.json", "$defs", "worldEvent", "properties", "type")
HIDDEN_REVEALED = schema_const("wire/game_event.schema.json", "$defs", "hiddenRevealed", "properties", "type")
TRANSCRIPT_ENTRY = schema_const("wire/game_event.schema.json", "$defs", "transcriptEntry", "properties", "type")
COMPANION_CUE = schema_const("wire/game_event.schema.json", "$defs", "companionCue", "properties", "type")
CREATION_CARDS = schema_const("wire/game_event.schema.json", "$defs", "creationCards", "properties", "type")
CREATION_CARD_SELECTED = schema_const(
    "wire/game_event.schema.json", "$defs", "creationCardSelected", "properties", "type"
)
SPECIALIZATION_CHOICE = schema_const(
    "wire/game_event.schema.json", "$defs", "specializationChoice", "properties", "type"
)
PATRON_ABILITIES_UPDATED = schema_const(
    "wire/game_event.schema.json", "$defs", "patronAbilitiesUpdated", "properties", "type"
)

LEAVE_REQUESTED = schema_const("wire/player_hints.schema.json", "$defs", "leaveRequest", "properties", "type")
CREATION_CARD_TAP = schema_const("wire/player_hints.schema.json", "$defs", "creationTap", "properties", "type")
SPECIALIZATION_CHOICE_TAP = schema_const(
    "wire/player_hints.schema.json", "$defs", "specializationTap", "properties", "type"
)
