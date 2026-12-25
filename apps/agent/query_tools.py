"""World query tools for the DM agent."""

import json
import logging
import random
from typing import Literal

from livekit.agents.llm import ToolError, function_tool
from livekit.agents.voice import RunContext

import abilities
import ability_persistence
import aethos_clock
import attribute_increases
import character_spells
import combat_spatial
import crafting_tools
import creature_catalog
import db_activity_queries
import db_content_queries
import db_queries
import db_relationship_queries
import elective_choices
import encounter_registry
import infusion
import oath_choice
import patron_synergy_heal
import query_patron
import recipe_tools
import scene_encounter_registry
import spell_knowledge
import spells
import training_tools
from combat_ability_gate import MARSHAL_RALLY, SHADOW_STEP, attack_recipe, combat_ability
from companion_refusal import HARD_REFUSAL_LEAD
from db_errors import db_tool
from npc_presence import Whereabouts, describe_whereabouts, npc_presence_facts, project_refused_companion, session_hold
from patron_synergy import has_engine_synergy
from quest_admission import quest_offers
from session_data import SessionData
from settlement_generation import generate_settlement_npcs, generate_settlement_roster
from tool_support import (
    _location_for_narration,
    _npc_for_narration,
    _validate_id,
    filter_knowledge,
    location_for_period,
)

logger = logging.getLogger("divineruin.tools")


async def _resolve_disposition(
    npc_id: str, player_id: str, npc: dict, *, relationship_queries=db_relationship_queries
) -> str:
    disposition = await relationship_queries.get_npc_disposition(npc_id, player_id)
    if disposition is None:
        disposition = npc.get("default_disposition", "neutral")
    return disposition


@function_tool()
@db_tool
async def query_info(
    context: RunContext[SessionData],
    kind: Literal[
        "creature",
        "combat",
        "location",
        "npc",
        "lore",
        "inventory",
        "settlement_population",
        "recipe",
        "training_programs",
        "workspaces",
        "abilities",
        "patron",
    ],
    target_id: str | None = None,
) -> str:
    """Look up world info in one call. Set kind and (for most kinds) target_id:
    - kind="creature": catalog summary by target_id; omit it for regional creatures and party-fit encounter_templates ids for enter_mode.
    - kind="combat": current actor/location/zone IDs and distances; target_id selects the origin.
    Combat and abilities list an oath_choice for the speaking player when eligible. Read its terms
    aloud, wait for confirmation and pass its offered IDs to select.
    For an exposed Choir core, engine_damage_spell_exceptions lists blocked spells by player ID.
    - kind="location", target_id=<location id>: scene details, atmosphere, exits.
    - kind="npc", target_id=<npc id>: current place, return time when away from here, personality, speech style, and relationship-filtered knowledge.
    - kind="lore", target_id=<topic keyword>: history, gods, the Hollow, races, cultures.
    - kind="inventory": target party player inventory IDs and eligible_held_item_ids; omit target_id for the acting player.
    Inventory entries expose item_target_id="item:<owner_player_id>:<item_id>"; pass that
    selector to activate Dispel Corruption, e.g. "item:player_1:rend_shard".
    - kind="settlement_population", target_id=<location id>: how many of each NPC role staff a
      settlement, scaled by its size (tier) and character (personality), plus a `roster` of
      those NPCs with a name, personality traits, and a `voice_id` each — use it to voice an
      unnamed townsfolk (a guard, an innkeeper) instead of inventing one, speaking them with
      the [voice_id, emotion]: "..." tag.
    - kind="recipe", target_id=<recipe id>: requirements and ingredients for a recipe.
    - kind="training_programs": player-scoped training programs; spell rows include
      studiable_spell_ids (no target_id needed).
    - kind="workspaces", target_id=<npc id>: available workspaces and this player's daily
      rental price from that NPC; omit target_id for per-disposition daily prices.
    - kind="abilities": pending elective choices, attribute choices until next long rest,
      the current player's owned ability ids, castable spells, reaction windows,
      and active learned variant ids (no target_id needed).
    - kind="patron": the current player's patron standing, progress, authored favor action ids,
      Layer 1 gift, Layer 2 Resonance modifier, and Layer 3 abilities with ids and availability for activate.
      No target_id needed. Only an active gift is granted.
      Use the facts and narration_cue in deaths_awareness or horizon_sense when present.
      Signs of recent violent death and the direction north remain narrated.
      synergy is this archetype's Layer 4 enhancement from the current patron (null when Unbound); only its active clauses apply; a pending clause is promised, not yet a power.
      Unbound Veil Clarity reveals exact
      Resonance; the response lists unbound_raw_channeling for activate and the autonomy milestones with their availability."""
    return await _query_info_impl(context, kind, target_id)


async def _query_info_impl(
    context: RunContext[SessionData],
    kind: str,
    target_id: str | None = None,
    *,
    recipe_mod=recipe_tools,
    training_mod=training_tools,
    crafting_mod=crafting_tools,
    queries=db_queries,
) -> str:
    if kind == "creature":
        return await creature_catalog.creature_summary(context.userdata, target_id)
    if kind == "combat":
        session = context.userdata
        actor = session.acting_player_id
        player = await queries.get_player(actor)
        state = session.combat_state
        current_oath_choice = oath_choice.offer(session, actor, player)
        try:
            facts = combat_spatial.facts(state, target_id or actor)
            facts.update(await encounter_registry.query_facts(state, queries=queries))
        except ValueError as error:
            raise ToolError(str(error)) from error
        facts["oath_choice"] = current_oath_choice
        return json.dumps(facts)
    if kind == "inventory":
        return await _query_inventory_impl(context, target_id) if target_id else await _query_inventory_impl(context)
    if kind == "training_programs":
        return await training_mod._query_training_programs_impl(context)
    if kind == "workspaces":
        return await crafting_mod._query_available_workspaces_impl(context, target_id)
    if kind == "abilities":
        return await _query_abilities_impl(context)
    if kind == "patron":
        return await query_patron.query_patron(context)
    if target_id is None:
        raise ToolError(f"query_info(kind={kind!r}) requires target_id.")
    if kind == "location":
        return await _query_location_impl(context, target_id)
    if kind == "npc":
        return await _query_npc_impl(context, target_id)
    if kind == "lore":
        return await _query_lore_impl(context, target_id)
    if kind == "settlement_population":
        return await _query_settlement_population_impl(context, target_id)
    if kind == "recipe":
        return await recipe_mod._query_recipe_requirements_impl(context, target_id)
    raise ToolError(f"Unknown query_info kind: {kind!r}.")


async def _query_abilities_impl(
    context: RunContext[SessionData],
    *,
    queries=db_queries,
    persistence=ability_persistence,
    ability_catalog=abilities,
    character_spells_mod=character_spells,
    spell_knowledge_mod=spell_knowledge,
    spell_catalog=spells,
) -> str:
    session: SessionData = context.userdata
    player_id = session.acting_player_id
    player = await queries.get_player(player_id)
    player_class = player.get("class") if player else None
    if player is None or not isinstance(player_class, str) or not player_class:
        raise ToolError("Cannot query abilities: current player has no class.")

    known_rows = await persistence.get_character_abilities(player_id)
    known_ids = {row["ability_id"] for row in known_rows}
    library_rows = await character_spells_mod.get_known(player_id)
    castable_ids = spell_knowledge_mod.castable_spell_ids(player_class, (row["spell_id"] for row in library_rows))

    # An empty catalog means unknown or unloaded, not zero ownership; returning [] would falsely
    # tell the DM the player owns no reactions.
    catalog = ability_catalog.get_archetype_abilities(player_class)
    if not catalog:
        raise ToolError(f"Cannot query abilities: no abilities loaded for class {player_class!r}.")

    owned = [
        ability
        for ability in catalog
        if ability_catalog.owns_ability(
            player_class,
            player["level"],
            ability,
            owns_elective=ability.id in known_ids,
        )
    ]
    emitted_ids = {ability.id for ability in owned}
    for ability_id in sorted(known_ids - emitted_ids):
        try:
            ability = ability_catalog.get_ability(ability_id)
        except ValueError as error:
            raise ToolError(str(error)) from error
        if ability_catalog.owns_ability(player_class, player["level"], ability, owns_elective=True):
            owned.append(ability)

    results = []
    for ability in owned:
        if ability.id == MARSHAL_RALLY and not session.in_combat:
            continue
        row = {"id": ability.id, "name": ability.name, "ability_type": ability.ability_type}
        if ability.spell_id is not None:
            row["spell_id"] = ability.spell_id
        elif ability.id == MARSHAL_RALLY:
            row.update(combat=combat_ability(ability), declaration={"kind": "ability", "targets": []})
        elif ability.id == SHADOW_STEP:
            row["declaration"] = {"kind": "ability_move", "destination": "required {x,y,z} coordinates in feet"}
        elif recipe := attack_recipe(ability.id):
            row["declaration"] = recipe
        elif ability.ability_type != "reaction":
            row["combat"] = combat_ability(ability)
        if ability.id == infusion.ABILITY_ID:
            row["effect"] = ability.effect
            row["infusion"] = infusion.describe(player)
        if ability.ability_type == "reaction":
            row["window"] = ability.window
        if ability.ability_type == "elective":
            row["combat"] = "declaration" in row or combat_ability(ability)
            active_variant_id = await persistence.get_active_variant(player_id, ability.id)
            if active_variant_id is not None:
                row["active_variant_id"] = active_variant_id
        results.append(row)
        if ability.id == patron_synergy_heal.INSPIRE and has_engine_synergy(player, patron_synergy_heal.INSPIRE_HEAL):
            results.append({**row, "id": patron_synergy_heal.INSPIRE_HEAL, "name": "Inspire (Heal)"})
    spell_rows = []
    for spell_id in sorted(castable_ids):
        try:
            spell = spell_catalog.get_spell(spell_id)
        except ValueError as error:
            raise ToolError(str(error)) from error
        spell_rows.append(
            {"id": spell.id, "name": spell.name, "tier": spell.spell_tier, "focus_cost": spell.focus_cost}
        )
    return json.dumps(
        {
            "abilities": results,
            "spells": spell_rows,
            "oath_choice": oath_choice.offer(session, player_id, player),
            "attribute_increases": attribute_increases.offers(player_id, player),
            "elective_choices": elective_choices.offers(
                player_id, elective_choices.pools(catalog, player["level"]), known_ids
            ),
        }
    )


async def _query_location_impl(
    context: RunContext[SessionData],
    location_id: str,
    *,
    content=db_content_queries,
    activities=db_activity_queries,
) -> str:
    logger.info("query_info[location] called: location_id=%s", location_id)
    _validate_id(location_id, "location_id")
    location = await content.get_location(location_id)
    if location is None:
        raise ToolError(f"Location '{location_id}' not found.")

    session: SessionData = context.userdata
    location = location_for_period(location, aethos_clock.period(aethos_clock.now()))
    narration = _location_for_narration(location)
    current_id = session.combat_state.location_id if session.combat_state is not None else session.location_id
    if location_id == current_id:
        favor = await activities.get_divine_favor(session.acting_player_id)
        if favor is None:
            raise ToolError("Cannot query location: current player has no divine_favor row.")
        narration.update(await query_patron.ecosystem_cue(session, favor))
        from location_gates import describe_gates

        narration.update(await describe_gates(location, narration, session.present_member_ids, content=content))
    return json.dumps(narration)


async def _query_settlement_population_impl(
    context: RunContext[SessionData],
    location_id: str,
    *,
    content=db_content_queries,
    rng=None,
) -> str:
    """Generate a settlement's NPC counts and named roster from its tier + personality.

    Reads the location's settlement_tier/personality (story-001 fields) and delegates to the
    pure generate_settlement_npcs + generate_settlement_roster rules engine. Fail-loud (ADR
    0002): an unknown or non-settlement location raises ToolError rather than returning an
    empty population. `rng` is injectable for deterministic tests; production seeds it from
    location_id (concern b3c8b30eb849) so repeat queries of the same town return identical
    counts, names and traits in- and cross-session, while distinct settlements still get
    distinct populations.
    """
    logger.info("query_info[settlement_population] called: location_id=%s", location_id)
    _validate_id(location_id, "location_id")
    location = await content.get_location(location_id)
    if location is None:
        raise ToolError(f"Location '{location_id}' not found.")
    tier = location.get("settlement_tier")
    personality = location.get("personality")
    if not tier or not personality:
        raise ToolError(f"Location '{location_id}' is not a settlement (no tier/personality).")
    seeded_rng = rng if rng is not None else random.Random(location_id)
    try:
        population = generate_settlement_npcs(tier, personality, rng=seeded_rng)
        roster = generate_settlement_roster(population, rng=seeded_rng)
    except ValueError as e:
        raise ToolError(f"Cannot generate a settlement population for '{location_id}': {e}") from e
    return json.dumps(
        {
            "location_id": location_id,
            "settlement_tier": tier,
            "personality": personality,
            "population": population,
            "total": sum(population.values()),
            "roster": roster,
        }
    )


async def _query_npc_impl(
    context: RunContext[SessionData],
    npc_id: str,
    *,
    queries=db_queries,
    relationship_queries=db_relationship_queries,
    content=db_content_queries,
) -> str:
    logger.info("query_info[npc] called: npc_id=%s", npc_id)
    _validate_id(npc_id, "npc_id")
    session: SessionData = context.userdata
    actor = session.acting_player_id
    npc = await content.get_npc(npc_id)
    is_catalog_npc = npc is not None
    if npc is None and actor == session.primary_player_id:
        player = await queries.get_player(actor)
        if player is not None:
            present = project_refused_companion([], player, session.location_id)
            npc = next((row for row in present if row["id"] == npc_id), None)
    if npc is None:
        raise ToolError(f"NPC '{npc_id}' not found.")

    disposition = await _resolve_disposition(npc_id, actor, npc, relationship_queries=relationship_queries)
    knowledge = filter_knowledge(npc.get("knowledge", {}), disposition)
    narration = _npc_for_narration(npc, disposition, knowledge)
    instant = aethos_clock.now()
    here = False
    if is_catalog_npc:
        hold = await session_hold(session, context.session.current_agent)
        move = await content.get_npc_move(npc_id, instant)
        scheduled, whereabouts = npc_presence_facts(npc_id, npc, session.location_id, instant, hold, move)
        here = scheduled.current_room == session.location_id
        if here:
            offers = await quest_offers(
                session.primary_player_id, session.present_member_ids, [npc_id], queries=queries
            )
            if npc_offers := offers.get(npc_id):
                narration["quest_offers"] = npc_offers
    else:
        whereabouts = Whereabouts(session.location_id, None)
    [place] = await describe_whereabouts([(npc_id, npc, whereabouts)], instant, content=content)
    narration.update(place)
    facts = npc.get("reinvitation")
    if here and actor == session.primary_player_id and HARD_REFUSAL_LEAD in npc.get("knowledge", {}):
        player = await queries.get_player(session.primary_player_id)
        if player is not None and player["location_id"] == session.location_id:
            projected = project_refused_companion([npc], player, session.location_id)
            facts = projected[0].get("reinvitation")
    await scene_encounter_registry.npc_facts(session, npc_id, npc, narration, queries=queries, here=here)
    if facts is not None:
        if "lead" in facts:
            knowledge.append(facts["lead"])
        narration["reinvitation_action"] = facts["action"]
    return json.dumps(narration)


async def _query_lore_impl(
    context: RunContext[SessionData],
    topic: str,
    *,
    content=db_content_queries,
) -> str:
    logger.info("query_info[lore] called: topic=%s", topic)
    entries = await content.search_lore(topic)
    if not entries:
        return json.dumps(
            {"note": f"No lore entries found for '{topic}'. Improvise from your general knowledge of Aethos."}
        )

    results = []
    for entry in entries:
        results.append(
            {
                "title": entry.get("title"),
                "category": entry.get("category"),
                "content": entry.get("content"),
                "tags": entry.get("tags", []),
            }
        )
    return json.dumps({"entries": results})


async def _query_inventory_impl(
    context: RunContext[SessionData],
    target_id: str | None = None,
    *,
    queries=db_queries,
) -> str:
    session: SessionData = context.userdata
    from combat_item_rider import eligible_items, party_player
    from combat_quick_fingers import inventory_selector
    from inventory_selection import stack_selector, stolen_provenance
    from item_effects import CONSUME_PREFIX, heal_profile
    from weapon_proficiency import validate_weapon_profile

    player_id = target_id or session.acting_player_id
    if target_id and not party_player(session, player_id):
        raise ToolError('held-item riders apply to party players only; declare held_item_id "" for companions')
    logger.info("query_info[inventory] called: player_id=%s", player_id)
    items = await queries.get_player_inventory(player_id)
    facts = {
        "target_id": player_id,
        "eligible_held_item_ids": [i["id"] for i in eligible_items(session, player_id, items)],
    }
    if not items:
        return json.dumps(
            {**facts, "items": [], "note": "This player's inventory is empty. They carry nothing of note."}
        )

    results = []
    for item in items:
        mark = item.get("stolen_from")
        tainted = item.get("tainted", False)
        profile = heal_profile(item["id"], item)
        weapon = validate_weapon_profile(item["id"], item)
        results.append(
            {
                "name": item.get("name"),
                "type": item.get("type"),
                "id": item.get("id"),
                "transact_item_id": stack_selector(item["id"], tainted, mark),
                "stolen_from": mark,
                "quick_fingers_item": inventory_selector(item["id"], tainted=tainted, stolen_from=mark),
                **({"provenance": stolen_provenance(mark)} if mark is not None else {}),
                "item_target_id": f"item:{player_id}:{item['id']}",
                **(
                    {"consume_id": f"{CONSUME_PREFIX}{item['id']}"}
                    if profile is not None and not item.get("tainted")
                    else {}
                ),
                **(weapon if weapon is not None else {"subtype": item.get("subtype")}),
                "durability_tier": item.get("durability_tier"),
                "quantity": item.get("slot_info", {}).get("quantity", 1),
                "tainted": item.get("tainted", False),
                "description": item.get("description"),
                "rarity": item.get("rarity"),
                "effects": item.get("effects", []),
                "lore": item.get("lore"),
            }
        )
    return json.dumps({**facts, "items": results})
