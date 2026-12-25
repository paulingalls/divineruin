"""Session-init payload builders — composes the full session_init payload.

Extracted from db_queries.py (story-008) by SRP. All async composers; they call
the general-purpose reads that remain in db_queries.
"""

import asyncio
import json
import logging
from collections.abc import Sequence

import abilities
import aethos_clock
import character_spells
import db
import db_activity_queries
import db_content_queries
import db_exit_queries
import db_queries
import db_quest_queries
import npc_presence
import rules_engine
import spell_knowledge
import spells
import temp_hp
from companion_profiles import get_companion_profile
from companion_refusal import get_companion_refusal
from guidance_ladder import current_stage, stage_target_location
from patron_passives import effective_hp
from session_map import map_locations, visible_progress
from tool_support import location_for_period

logger = logging.getLogger("divineruin.db")


async def _enrich_quests_with_scene_hints(quests: list[dict]) -> list[dict]:
    """Add 'hints' from scene beats to each quest's data for client display."""
    from scene_tools import _resolve_scene_from_graph

    scene_ids: list[str] = []
    for q in quests:
        for entry in q.get("scene_graph", []):
            sid = entry.get("scene_id")
            if sid and sid not in scene_ids:
                scene_ids.append(sid)
    scene_cache = await db_content_queries.get_scenes_batch(scene_ids) if scene_ids else {}
    for q in quests:
        scene = _resolve_scene_from_graph(scene_cache, q, q.get("current_stage", 0))
        hints: list[str] = []
        if scene:
            for beat in scene.get("beats", []):
                hints.extend(beat.get("companion_hints", []))
        q["hints"] = hints
    return quests


def _enrich_spell_row(spell_id: str, *, is_prepared: bool) -> dict | None:
    """Catalog-enrich one spell id for the character-sheet payload, or None if unknown.

    Display-only: an unresolvable id (missing catalog entry) is skipped (logged) rather
    than aborting the whole session payload — the FK + strict loader make this rare.
    """
    try:
        spell = spells.get_spell(spell_id)
    except ValueError:
        logger.warning("session_init: skipping unknown spell %r", spell_id)
        return None
    return {
        "spell_id": spell.id,
        "name": spell.name,
        "spell_tier": spell.spell_tier,
        "focus_cost": spell.focus_cost,
        "is_prepared": is_prepared,
    }


async def _build_player_spells(player_id: str, player: dict | None) -> dict:
    """Build the {core, learned} spell payload for the character sheet (story-007).

    core = the archetype's always-known spell-backed abilities (always prepared);
    learned = the character_spells elective library. A learned spell that is also core
    is deduped out of learned (core is the always-prepared grant). Each row is
    catalog-enriched to {spell_id, name, spell_tier, focus_cost, is_prepared}.
    """
    archetype_id = player.get("class") if player else None
    core: list[dict] = []
    core_ids = spell_knowledge.castable_spell_ids(archetype_id, ())
    if archetype_id:
        for ability in abilities.get_archetype_abilities(archetype_id):
            if ability.spell_id in core_ids:
                row = _enrich_spell_row(ability.spell_id, is_prepared=True)
                if row:
                    core.append(row)

    learned: list[dict] = []
    for known in await character_spells.get_known(player_id):
        if known["spell_id"] in core_ids:
            continue
        row = _enrich_spell_row(known["spell_id"], is_prepared=known["is_prepared"])
        if row:
            learned.append(row)

    return {"core": core, "learned": learned}


def _character_projection(player_id: str, player: dict, favor: dict | None, location_name: str) -> dict:
    # A field every player writer stores is copied only when present, so a corrupt row fails at
    # publish with the schema's /character path instead of reaching the HUD as invented stats.
    # Only display fields legacy rows legitimately omit get a default.
    character = {
        "player_id": player_id,
        "race": player.get("race", ""),
        "location_name": location_name,
        "temp_hp": temp_hp.from_player(player),
        "deity": player.get("deity"),
        "portrait_url": player.get("portrait_url"),
        "divine_favor": favor,
    }
    for key in (
        "name",
        "class",
        "level",
        "xp",
        "location_id",
        "attributes",
        "ac",
        "proficiencies",
        "saving_throw_proficiencies",
        "equipment",
        "gold",
    ):
        if key in player:
            character[key] = player[key]
    if "hp" in player:
        hp = effective_hp(player)
        character["hp"] = {"current": hp["current"], "max": hp["max"]}
    for key in ("stamina", "focus", "skill_tiers", "admitted_spell_sources"):
        if key in player:
            character[key] = player[key]
    flags = player.get("flags", {})
    if "onboarding_beat" in flags:
        character["flags"] = {"onboarding_beat": flags["onboarding_beat"]}

    if (
        rules_engine._get_skill_tier(player, "arcana") == "trained"
        and rules_engine._get_earned_skill_tier(player, "arcana") == "untrained"
    ):
        character["skill_tiers"] = {**player.get("skill_tiers", {}), "arcana": "trained"}
        if "proficiencies" in character:
            character["proficiencies"] = [*character["proficiencies"], "arcana"]
    return character


async def _media_projection() -> dict:
    pin = db.pinned_media_release()
    if not pin:
        return {}
    pool = await db.get_pool()
    manifest = await pool.fetchval(
        "SELECT catalogs->'audio_manifest.json' FROM public.content_releases WHERE id = $1",
        int(pin["release_id"]),
    )
    beds = {
        row["id"]: row["bed"]
        for row in json.loads(manifest)
        if row["kind"] == "soundscape" and row["delivery"] == "remote"
    }
    return {**pin, "soundscape_beds": beds}


async def get_session_init_payload(player_id: str, *, present_member_ids: Sequence[str] | None = None) -> dict:
    """Build the full session_init payload for a player."""
    instant = aethos_clock.now()
    period = aethos_clock.period(instant)
    # Fetch player first (need location_id), then parallelize the rest
    player, revision = await db_queries.get_player_at_patron_revision(player_id)
    from patron_ability_events import snapshot

    patron_snapshot = snapshot(player_id, player, revision)
    location_id = player.get("location_id", "") if player else ""

    location, inventory, quests, map_progress, locations, media = await asyncio.gather(
        db_content_queries.get_location(location_id) if location_id else asyncio.sleep(0),
        db_queries.get_inventory_snapshot(player_id),
        db_quest_queries.get_active_player_quests(player_id),
        db_activity_queries.get_player_map_progress(player_id),
        db_content_queries.get_all_locations(),
        _media_projection(),
    )

    roster = (player_id,) if present_member_ids is None else present_member_ids
    media_prefetch = await db_exit_queries.load_media_prefetch(location_id, locations, roster)
    if location is not None:
        from location_gates import visible_location

        location = visible_location(location_for_period(location, period))
        for authoring_key in ("conditions", "open_sky"):
            location.pop(authoring_key, None)

    # The companion's identity: resolved ONCE and passed into the portrait builder so the
    # payload and the portrait can never name two different companions. Nothing shipped a
    # companion name to the client before this — constraint 6, this is the producer.
    companion_id = db.resolve_player_companion_id(player)
    companion = None
    if companion_id is not None:
        profile = get_companion_profile(companion_id)
        companion = {"id": profile.id, "name": profile.name, "voice_id": profile.voice_id}
    from quest_world_effects import quests_for_player

    quests = quests_for_player(player, quests)
    npc_locations = await npc_presence.quest_npc_locations(map(current_stage, quests), instant)
    for index, quest in enumerate(quests):
        stage = current_stage(quest)
        if stage is None or (target := stage_target_location(stage, npc_locations)) is None:
            continue
        stages = list(quest["stages"])
        stages[quest["current_stage"]] = {**stage, "target_location_id": target}
        quests[index] = {**quest, "stages": stages}
    if player is not None and get_companion_refusal(player) is not None:
        quests = [{**quest, "hints": []} for quest in quests]
    else:
        quests = await _enrich_quests_with_scene_hints(quests)
    quests = [
        {key: value for key, value in quest.items() if key not in ("global_hints", "type", "updated_at")}
        for quest in quests
    ]
    portraits = db._build_portraits(companion_id)

    # Character-sheet spell list: core (archetype-fixed) + learned electives (story-007).
    spell_list = await _build_player_spells(player_id, player)

    visible_locations = map_locations(locations)
    return {
        "character": _character_projection(
            player_id, player, patron_snapshot["divine_favor"], location["name"] if location is not None else ""
        )
        if player is not None
        else None,
        "abilities": patron_snapshot["abilities"],
        "patron_revision": patron_snapshot["patron_revision"],
        "location": location if location_id else None,
        **media,
        "media_prefetch": media_prefetch,
        "quests": quests,
        **inventory,
        "map_progress": visible_progress(map_progress, visible_locations.keys()),
        "map_locations": list(visible_locations.values()),
        "world_state": {"time": period},
        "portraits": portraits,
        "spells": spell_list,
        "companion": companion,
    }
