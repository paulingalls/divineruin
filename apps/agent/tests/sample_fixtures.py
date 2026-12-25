"""Shared sample data for tests — import from here instead of duplicating."""

import json
import random
from collections.abc import Mapping
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from pack_files import pack_file, selected_combat_world

import db_crafting_queries
import db_training
import event_types as E
from caster_state import ConcentrationState, ResonanceTrack
from milestones import Grant, Milestone, SpecializationOption
from npc_presence import NPCPresence
from party_state import PartyMember
from session_data import CompanionState, SessionData
from world_schema import validate_world_row

FIXED_NOW = datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC)


class FixedRng(random.Random):
    """A random.Random whose every randint is deterministic — forces dice.roll's
    d20 (randint(1, n)) to a fixed value so check/gather/travel resolvers are
    boundary-testable. Shared across the resolver test suites; don't re-declare."""

    def __init__(self, value: int):
        super().__init__()
        self._value = value

    def randint(self, a: int, b: int) -> int:
        return self._value


@asynccontextmanager
async def mock_txn(conn):
    yield conn


def make_db_mod(conn: MagicMock | None = None) -> tuple[MagicMock, MagicMock]:
    mock_conn = conn if conn is not None else MagicMock()
    mock_conn.execute = AsyncMock()
    mock_db = MagicMock()
    mock_db.transaction = lambda: mock_txn(mock_conn)
    return mock_db, mock_conn


def craft_bounds_stub(expected_player_id: str = "player_1") -> AsyncMock:
    async def fetch_bounds(player_id: str, minimum: int, maximum: int, *, conn: object) -> dict[str, int]:
        assert player_id == expected_player_id
        return {"duration_min_seconds": minimum, "duration_max_seconds": maximum}

    return AsyncMock(spec=db_crafting_queries.blessed_craft_bounds, side_effect=fetch_bounds)


def training_start_stub() -> AsyncMock:
    return AsyncMock(
        spec=db_training.start_cycle,
        return_value=("running_first_half", 21600, datetime(2026, 5, 19, 18, tzinfo=UTC)),
    )


def fake_location_content(*overrides: dict) -> MagicMock:
    rows = {}
    for index, row in enumerate(overrides):
        identity = row["id"]
        name = row.get("name", identity)
        region = row.get("region", "sunward_coast")
        rows[identity] = {
            "id": identity,
            "name": name,
            "tier": 1,
            "district": "test",
            "region": region,
            "region_type": "city",
            "terrain": "city",
            "tags": [],
            "atmosphere": "",
            "exits": {},
            "corruption_level": 0,
            "map_position": {"x": index, "y": index, "label": name, "region": region},
            **row,
        }
        validate_world_row("location", "locations.json", identity, rows[identity])
    return MagicMock(
        get_location=AsyncMock(side_effect=lambda identity, **_: rows.get(identity)),
        get_all_locations=AsyncMock(return_value=rows),
    )


def fake_scene_queries(
    *,
    player: dict | None,
    npcs: list[dict] | None = None,
    targets: list[dict] | None = None,
    dispositions: dict[str, str] | None = None,
) -> MagicMock:
    return MagicMock(
        get_player=AsyncMock(return_value=player),
        get_players_for_update=AsyncMock(
            side_effect=lambda ids, **_: {pid: player for pid in ids} if player is not None else {}
        ),
        get_active_player_quests=AsyncMock(return_value=[]),
        get_npc_presence=AsyncMock(return_value=NPCPresence([], npcs or [], {})),
        get_npc_dispositions=AsyncMock(return_value=dispositions if dispositions is not None else {}),
        get_targets_at_location=AsyncMock(return_value=targets if targets is not None else []),
        get_settlement_market=AsyncMock(return_value=[]),
        get_unstarted_quests_by_giver=AsyncMock(return_value=[]),
    )


def patch_location_reads(*rows: dict):
    content = fake_location_content(*rows)
    return patch.multiple(
        "db_content_queries", get_location=content.get_location, get_all_locations=content.get_all_locations
    )


def published_payloads(room):
    """Event payloads (decoded JSON dicts) published to a mock room's data channel, in order.
    The acceptance-capstone shape — asserts on full payloads, not just types."""
    return [json.loads(call[0][0]) for call in room.local_participant.publish_data.call_args_list]


def directed_hp_packets(room):
    return [
        (call.kwargs["destination_identities"], payload)
        for call, payload in zip(
            room.local_participant.publish_data.call_args_list, published_payloads(room), strict=True
        )
        if payload["type"] == "hp_changed"
    ]


def published_types(room):
    """Event types published to a mock room's data channel, in order."""
    return [payload["type"] for payload in published_payloads(room)]


def published_events(ctx):
    """Event objects published via a mock context's event_bus, in order.
    The unit-tool shape: tools call ctx.userdata.event_bus.publish(event); this returns
    those event objects (NOT decoded JSON — that's published_payloads(room))."""
    return [call.args[0] for call in ctx.userdata.event_bus.publish.call_args_list]


def level_up_payload(room):
    """Return the LEVEL_UP event payload from a mock room's publish_data calls, or None."""
    for call in room.local_participant.publish_data.call_args_list:
        data = json.loads(call[0][0])
        if data["type"] == E.LEVEL_UP:
            return data
    return None


def make_context(
    player_id="player_1",
    location_id="accord_guild_hall",
    room=None,
    *,
    party_member_ids=None,
    companion_id=None,
):
    """Build a bare test context. ``party_member_ids`` (M4.8 story-007) extends the default
    solo party with additional PartyMember ids (each with fresh default sub-state) — needed to
    exercise the OOC condition producer's party gate against a non-caster target.
    ``companion_id`` seeds a minimal present ``CompanionState`` for the companion-allowlist path."""
    ctx = MagicMock()
    ctx.userdata = SessionData(player_id=player_id, location_id=location_id, room=room)
    # No agent is running in a bare test context; keep current_agent falsy so code that
    # resolves `getattr(session.current_agent, "_agent_type", DEFAULT)` hits the default
    # instead of an auto-vivified MagicMock attribute (e.g. combat_init pre_combat_agent_type).
    ctx.session.current_agent = None
    for extra_id in party_member_ids or []:
        if extra_id == player_id:
            continue
        ctx.userdata.party.members.append(
            PartyMember(
                player_id=extra_id,
                resonance=ResonanceTrack(),
                concentration=ConcentrationState(),
            )
        )
    if companion_id is not None:
        ctx.userdata.companion = CompanionState(id=companion_id, name=companion_id)
    return ctx


def make_mock_room():
    room = MagicMock()
    room.local_participant = MagicMock()
    room.local_participant.publish_data = AsyncMock()
    return room


SAMPLE_PLAYER = {
    "speed": 30,
    "name": "Arwen",
    "class": "skirmisher",
    "level": 2,
    "attributes": {
        "strength": 12,
        "dexterity": 16,
        "constitution": 14,
        "intelligence": 10,
        "wisdom": 13,
        "charisma": 8,
    },
    "proficiencies": ["stealth", "perception"],
    "saving_throw_proficiencies": ["strength", "dexterity"],
    "equipment": {
        "main_hand": {
            "id": "longbow_common",
            "name": "Longbow",
            "damage": "1d8",
            "damage_type": "piercing",
            "properties": [],
        }
    },
    "hp": {"current": 28, "max": 28},
    "ac": 15,
}

SAMPLE_ENCOUNTER = {
    "scene_placement": {
        "party_start": {"x": 0, "y": 0, "z": 0},
        "companion_start": {"x": 0, "y": 5, "z": 0},
        "actors": {"dire_wolf_1": {"x": 20, "y": 0, "z": 0}},
        "locations": {},
        "zones": {},
    },
    "recommended_party_level": 1,
    "id": "wolf_pack",
    "name": "Wolf Pack",
    "difficulty": "moderate",
    "enemies": [{"id": "dire_wolf_1", "creature_id": "fixture_wolf", "role": "standard"}],
}

# Generic guild-hall player for mutation/progression/quest tool tests.
# Distinct from SAMPLE_PLAYER (Arwen): level 1, xp 0, and a valid archetype.
GUILD_PLAYER = {
    "speed": 30,
    "name": "Kael",
    "class": "warrior",
    "level": 1,
    "xp": 0,
    "attributes": {
        "strength": 14,
        "dexterity": 12,
        "constitution": 13,
        "intelligence": 10,
        "wisdom": 11,
        "charisma": 8,
    },
    "proficiencies": ["athletics", "stealth", "perception"],
    "saving_throw_proficiencies": ["strength", "constitution"],
    "equipment": {
        "main_hand": {
            "id": "longsword_guild",
            "name": "Longsword",
            "damage": "1d8",
            "damage_type": "slashing",
            "properties": [],
        }
    },
    "hp": {"current": 25, "max": 25},
    "ac": 14,
}

SAMPLE_NPC = {
    "id": "guildmaster_torin",
    "name": "Guildmaster Torin",
    "role": "guild hall master",
    "default_disposition": "neutral",
    "voice_notes": "deep baritone",
}

SAMPLE_ITEM = {
    "id": "health_potion",
    "name": "Health Potion",
    "type": "consumable",
    "description": "A glowing red vial.",
    "rarity": "common",
}

SAMPLE_LOCATION = {
    "corruption_level": 0,
    "region_type": "city",
    "id": "accord_guild_hall",
    "name": "Guild Hall",
    "description": "Heavy oak doors open onto a hall.",
    "atmosphere": "busy, purposeful",
    "key_features": ["the main counter"],
    "hidden_elements": [],
    "exits": {
        "south": {"destination": "accord_market_square"},
        "east": {
            "destination": "accord_temple",
            "requires": {"player_flag": "temple_key"},
            "blocked_hint": "The bronze door holds fast.",
            "open_hint": "The bronze door swings inward.",
        },
    },
    "tags": ["guild"],
    "conditions": {},
}

SAMPLE_DESTINATION = {
    "corruption_level": 0,
    "region_type": "city",
    "id": "accord_market_square",
    "name": "Market Square",
    "description": "A bustling open-air market.",
    "atmosphere": "noisy, chaotic",
    "ambient_sounds": "market_bustle",
    "ambient_sounds_night": "harbor_quiet",
    "key_features": ["merchant stalls"],
    "hidden_elements": [],
    "exits": {"north": {"destination": "accord_guild_hall"}},
    "tags": ["market"],
    "conditions": {},
}


# --- Shared milestone fixtures for progression/quest XP tests ---
# A warrior milestone ladder mirroring archetype_milestones.json shapes:
# L5 fork with populated options (the fork-present path), L10 auto-grant with the
# extra_attack flag, L15/L20 narrative-only. Imported by both test_progression_tools
# and test_quest_tools — keep it here, not duplicated per-file.

_FORK_OPTIONS = (
    SpecializationOption("battle_master", "Battle Master", "Tactical maneuvers."),
    SpecializationOption("berserker", "Berserker", "Reckless fury."),
)

_WARRIOR_MILESTONES = [
    Milestone("warrior_identity", "warrior", "identity", 5, "specialization_fork", False, _FORK_OPTIONS, None, "cue"),
    Milestone(
        "warrior_power",
        "warrior",
        "power",
        10,
        "auto_grant",
        False,
        (),
        Grant("Extra Attack", "Your blade strikes twice.", "extra_attack"),
        "cue",
    ),
    Milestone(
        "warrior_mastery",
        "warrior",
        "mastery",
        15,
        "auto_grant",
        False,
        (),
        Grant("Indomitable", "Reroll a failed save.", None),
        "cue",
    ),
    Milestone(
        "warrior_legend",
        "warrior",
        "legend",
        20,
        "auto_grant",
        False,
        (),
        Grant("Legendary Action", "Act outside the turn order.", None),
        "cue",
    ),
]


def _milestones_mod_for(ladder, archetype_id):
    """A milestones-module mock whose get_milestone_by_level resolves `ladder` for
    `archetype_id` and returns None for any other archetype."""
    mod = MagicMock()
    by_level = {m.level: m for m in ladder}
    mod.get_milestone_by_level = MagicMock(
        side_effect=lambda aid, level: by_level.get(level) if aid == archetype_id else None
    )
    return mod


CONTENT_ROOT = Path(__file__).resolve().parents[3]


class _TestCreatures(Mapping):
    # Read on first access, not at import: conftest imports this module before
    # pytest_configure selects the file's pack, so an import-time read would
    # take the ambient pack's creatures.
    @cached_property
    def _rows(self) -> dict:
        rows = json.loads(pack_file("creatures.json").read_text())
        synthetic = json.loads((CONTENT_ROOT / "packages/shared/fixtures/encounter_references.json").read_text())[
            "fixture_catalog"
        ]
        for row in synthetic:
            row["home_region"] = selected_combat_world("fixture_isle", row["home_region"])
            row["regions"] = [selected_combat_world("fixture_isle", region) for region in row["regions"]]
        return {row["id"]: row for row in [*rows, *synthetic]}

    def __getitem__(self, key: str) -> dict:
        return self._rows[key]

    def __iter__(self):
        return iter(self._rows)

    def __len__(self) -> int:
        return len(self._rows)


TEST_CREATURES = _TestCreatures()


async def load_test_creature(creature_id, **kwargs):
    from creature_combat_helpers import translate_creature

    if creature_id not in TEST_CREATURES:
        raise ValueError(f"unknown creature_id {creature_id!r}")
    return translate_creature(deepcopy(TEST_CREATURES[creature_id]), **kwargs)


def catalog_encounters():
    from creature_combat_helpers import translate_creature

    from encounter_references import validate_encounter_references
    from encounter_registry import named_owner_ids

    templates = json.loads((pack_file("encounter_templates.json")).read_text())
    owners = named_owner_ids()
    for template in templates:
        validate_encounter_references(template, TEST_CREATURES, named_owner_ids=owners)
        template["enemies"] = [
            translate_creature(
                TEST_CREATURES[ref["creature_id"]], encounter_id=template["id"], enemy_id=ref["id"], role=ref["role"]
            )
            for ref in template["enemies"]
        ]
    return templates
