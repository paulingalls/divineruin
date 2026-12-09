import re
from collections.abc import Mapping
from dataclasses import dataclass

from world_schema import ContentSchemaError, validate_world_row


@dataclass(frozen=True)
class VoiceConfig:
    voice: str
    speaking_rate: float
    inworld_markup: str = ""


DEFAULT_VOICE = "DM_NARRATOR"
CHARACTER_PATTERN = "[A-Z_]+"
CATALOG_TABLE = "voice_registry"
CATALOG_FILE = f"{CATALOG_TABLE}.json"


@dataclass(frozen=True)
class VoiceRow:
    inworld_voice: str | None
    rate_offset: float
    prompt_order: int


VOICES: dict[str, VoiceRow] = {}
ROLE_VOICE_KEYS: set[str] = set()


def admit_voices(indexes: Mapping[str, dict[str, dict]]) -> tuple[dict[str, VoiceRow], set[str]]:
    admitted: dict[str, VoiceRow] = {}
    providers: dict[str, str] = {}
    for identity, row in sorted(indexes[CATALOG_TABLE].items()):
        validate_world_row(CATALOG_TABLE, CATALOG_FILE, identity, row)
        character = row["character_id"]
        if not re.fullmatch(CHARACTER_PATTERN, character):
            raise ContentSchemaError(f"{CATALOG_FILE}: {identity}: /character_id: invalid dialogue tag")
        if character != identity:
            raise ContentSchemaError(f"{CATALOG_FILE}: {identity}: /character_id: differs from row key")
        provider = row.get("inworld_voice")
        if provider is not None:
            if provider in providers:
                raise ContentSchemaError(
                    f"{CATALOG_FILE}: {identity}: /inworld_voice: {provider!r} is also assigned to {providers[provider]}"
                )
            providers[provider] = identity
        admitted[identity] = VoiceRow(provider, row["rate_offset"], row["prompt_order"])

    def require_voice(filename: str, identity: str, field: str, key: str, *, spoken: bool = True) -> None:
        if key not in admitted:
            raise ContentSchemaError(f"{filename}: {identity}: {field}: unknown voice row {key!r}")
        if spoken and admitted[key].inworld_voice is None:
            raise ContentSchemaError(f"{filename}: {identity}: {field}: voice row {key!r} is non-verbal")

    require_voice(CATALOG_FILE, DEFAULT_VOICE, "/character_id", DEFAULT_VOICE)
    for kind in ("npcs", "role_archetypes"):
        for identity, row in indexes[kind].items():
            require_voice(f"{kind}.json", identity, "/voice_id", row["voice_id"])
    for identity, row in indexes["companions"].items():
        require_voice(
            "companions.json", identity, "/voice_id", row["voice_id"], spoken=not row.get("non_verbal", False)
        )
    for identity, row in indexes["gods"].items():
        require_voice(
            "gods.json", identity, "/whisper_profile/voice_character", row["whisper_profile"]["voice_character"]
        )

    ordered = dict(sorted(admitted.items(), key=lambda item: (item[1].prompt_order, item[0])))
    return ordered, {row["voice_id"] for row in indexes["role_archetypes"].values()}


def install_voices(rows: dict[str, VoiceRow], role_keys: set[str]) -> None:
    VOICES.clear()
    VOICES.update(rows)
    ROLE_VOICE_KEYS.clear()
    ROLE_VOICE_KEYS.update(role_keys)


def is_loaded() -> bool:
    return bool(VOICES)


async def load_voices() -> None:
    from db import fetch_catalog

    indexes = {
        CATALOG_TABLE: await fetch_catalog("SELECT character_id AS id, data FROM voice_registry"),
        "npcs": await fetch_catalog("SELECT id, data FROM npcs"),
        "companions": await fetch_catalog("SELECT id, data FROM companions"),
        "role_archetypes": await fetch_catalog("SELECT id, data FROM role_archetypes"),
        "gods": await fetch_catalog("SELECT god_id AS id, data FROM god_agent_state"),
    }
    install_voices(*admit_voices(indexes))


# Pinned explicitly on BOTH speech paths (base_agent's LiveKit plugin and tts_prerender's
# REST calls): the plugin carries its own default model, so leaving this implicit follows
# the vendor's choice rather than ours.
INWORLD_MODEL = "inworld-tts-2"

# Emotion → speaking rate. Only affects PACE, not volume or vocal quality.
# Inworld API range is [0.5, 1.5]; keep base rates in [0.85, 1.15] so
# voice offsets don't push combos out of bounds.
EMOTION_RATES: dict[str, float] = {
    "calm": 0.9,
    "neutral": 0.95,
    "angry": 0.95,
    "threatening": 0.85,
    "nervous": 1.1,
    "excited": 1.1,
    "whispering": 1.0,  # whisper is volume/breath, not pace
    "secretive": 0.9,
    "sad": 0.9,
    "grieving": 0.85,
    "authoritative": 0.9,
    "stern": 0.9,
    "amused": 1.0,
    "weary": 0.85,
    "urgent": 1.15,
    "divine": 0.9,
}

EMOTIONS: list[str] = sorted(EMOTION_RATES.keys())

# Inworld audio markup tags, prepended to text per request.
# One emotion/delivery tag per API call; empty = use voice's default delivery.
INWORLD_MARKUPS: dict[str, str] = {
    "calm": "",
    "neutral": "",
    "angry": "[angry]",
    "threatening": "[angry]",
    "nervous": "[fearful]",
    "excited": "[happy]",
    "whispering": "[whispering]",
    "secretive": "[whispering]",
    "sad": "[sad]",
    "grieving": "[sad]",
    "authoritative": "",
    "stern": "",
    "amused": "[happy]",
    "weary": "[sad]",
    "urgent": "[surprised]",
    "divine": "",
}

assert set(INWORLD_MARKUPS.keys()) == set(EMOTION_RATES.keys()), (
    "INWORLD_MARKUPS and EMOTION_RATES must have the same emotion keys"
)

MIN_SPEAKING_RATE = 0.5
MAX_SPEAKING_RATE = 1.5


def apply_markup(text: str, markup: str) -> str:
    """Prepend an Inworld TTS audio markup tag to text if present."""
    if markup:
        return f"{markup} {text}"
    return text


def get_voice_config(character: str, emotion: str = "neutral") -> VoiceConfig:
    narrator = VOICES[DEFAULT_VOICE]
    row = VOICES.get(character, narrator)
    voice = row.inworld_voice if row.inworld_voice is not None else narrator.inworld_voice
    if voice is None:
        raise RuntimeError("The admitted narrator requires an Inworld voice")
    rate = EMOTION_RATES.get(emotion.lower(), 1.0)
    rate += row.rate_offset
    # Inworld API requires speakingRate in [0.5, 1.5]
    rate = max(MIN_SPEAKING_RATE, min(MAX_SPEAKING_RATE, rate))
    markup = INWORLD_MARKUPS.get(emotion.lower(), "")
    return VoiceConfig(voice=voice, speaking_rate=rate, inworld_markup=markup)
