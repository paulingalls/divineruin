"""This lane certifies Python emissions; client-side music derivation runs in the mobile event suite."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from _retired_tools import RETIRED_TOOL_REPLACEMENTS
from agent_tool_profiles import AGENT_TOOL_LISTS
from sample_fixtures import make_context, make_mock_room, published_payloads

import db
import db_content_queries
import event_types as E
import movement_tools
import spells
from creation_agent import CreationAgent
from session_data import CreationState, SessionData
from spell_casting import _cast_spell_impl

# One clean cantrip (focus_cost 0, non-concentration) so the real cast resolves
# without a target/gate -- mirrors the M17 capstone's seed shape.
_CANTRIP_ID = "divine_sacred_flame"

# Real catalog rows that carry both `tags` and `ambient_sounds` -- the two fields the
# client Stage needs to derive exploration/tension/dungeon music + soundscape.
_DESTINATION_ID = "fixture_cave"


async def _seed_player(pool, player_id: str, **overrides) -> None:
    """Upsert a living players.data row with a full Focus pool (mirrors the M17 capstone)."""
    data = {
        "player_id": player_id,
        "location_id": "fixture_quay",
        "class": "cleric",
        "level": 5,
        "focus": {"current": 10, "max": 10},
    }
    data.update(overrides)
    await pool.execute(
        "INSERT INTO players (player_id, data) VALUES ($1, $2::jsonb) "
        "ON CONFLICT (player_id) DO UPDATE SET data = $2::jsonb",
        player_id,
        json.dumps(data),
    )


# --- 1. No agent registers an audio tool (thin re-assertion of the headline M27 "done") ---


@pytest.mark.parametrize("name,tools", AGENT_TOOL_LISTS)
def test_no_agent_registers_audio_tools(name: str, tools: list) -> None:
    retired = {"play_sound", "set_music_state"}
    assert all(RETIRED_TOOL_REPLACEMENTS[tool] is None for tool in retired)
    leaked = retired & {t.__name__ for t in tools}
    assert not leaked, f"{name} still registers removed audio tool(s): {sorted(leaked)}"


# --- 2. A player move emits LOCATION_CHANGED carrying tags + ambient_sounds (client-derived Stage) ---


async def test_location_move_emits_stage_audio_data(reset_db_pool: str) -> None:
    destination_location = await db_content_queries.get_location(_DESTINATION_ID)
    assert destination_location is not None, f"{_DESTINATION_ID} missing from seeded content"

    ctx = make_context(player_id="cap_m27_mover", location_id="fixture_path", room=make_mock_room())
    session = ctx.userdata

    db_mod = MagicMock()
    conn = await db.get_pool()
    db_mod.transaction.return_value.__aenter__ = AsyncMock(return_value=conn)
    db_mod.transaction.return_value.__aexit__ = AsyncMock(return_value=False)
    db_mod.extract_exit_connections = db.extract_exit_connections
    mutations = AsyncMock()

    with patch.object(
        movement_tools.ward_resolution, "resolve_scope_ward_with_scope", AsyncMock(return_value=(None, None))
    ):
        await movement_tools.apply_arrival(
            session, _DESTINATION_ID, destination_location, db_mod=db_mod, mutations=mutations
        )

    location_changed = [p for p in published_payloads(session.room) if p["type"] == E.LOCATION_CHANGED]
    assert len(location_changed) == 1, (
        f"expected exactly one LOCATION_CHANGED, got types {[p['type'] for p in published_payloads(session.room)]}"
    )
    payload = location_changed[0]
    assert payload["tags"], "LOCATION_CHANGED must carry non-empty tags for the client Stage to derive music"
    assert payload["ambient_sounds"], "LOCATION_CHANGED must carry non-empty ambient_sounds for the client Stage"


# --- 3. Creation Awakening fires SET_MUSIC_STATE{wonder} via a deterministic Resolve, no LLM tool ---


async def test_creation_awakening_emits_wonder_resolve() -> None:
    """Leave push_creation_music unpatched to reach the payload through CreationAgent.on_enter."""
    agent = CreationAgent()
    mock_session = MagicMock()  # NOT AsyncMock: generate_reply is called un-awaited, and an
    # un-awaited coroutine raises RuntimeWarning, which pyproject escalates to an error.
    session_data = SessionData(
        player_id="cap_m27_awakening", location_id="", room=make_mock_room(), creation_state=CreationState()
    )
    mock_session.userdata = session_data

    with (
        patch.object(type(agent), "session", new_callable=lambda: property(lambda self: mock_session)),
        # BaseGameAgent's entry starts an affect-analyzer task and opens a TranscriptLogger
        # file handle; neither is under test and both would leak out of the run.
        patch("base_agent.TranscriptLogger"),
        patch.object(agent, "_affect_analyzer"),
    ):
        await agent.on_enter()

    published = published_payloads(session_data.room)
    music_events = [p for p in published if p["type"] == E.SET_MUSIC_STATE]
    assert len(music_events) == 1, f"expected exactly one SET_MUSIC_STATE, got types {[p['type'] for p in published]}"
    assert music_events[0]["music_state"] == "wonder"


# --- 4. Combat/spell SFX still emit PLAY_SOUND -- no regression from the story-003 teardown ---


async def test_spell_cast_still_emits_play_sound(reset_db_pool: str) -> None:
    pool = await db.get_pool()
    caster_id = f"cap_m27_{_CANTRIP_ID}"
    await _seed_player(pool, caster_id)
    await spells.load_spells()
    spell = spells.get_spell(_CANTRIP_ID)

    ctx = make_context(player_id=caster_id, location_id="fixture_quay", room=make_mock_room())
    await _cast_spell_impl(ctx, _CANTRIP_ID)

    play_sounds = [p for p in published_payloads(ctx.userdata.room) if p["type"] == E.PLAY_SOUND]
    assert len(play_sounds) == 1, (
        f"expected exactly one PLAY_SOUND, got types {[p['type'] for p in published_payloads(ctx.userdata.room)]}"
    )
    assert play_sounds[0]["sound_name"] == spell.sound_id
    assert play_sounds[0]["sound_name"] in spells.SPELL_SOUND_KEYS
