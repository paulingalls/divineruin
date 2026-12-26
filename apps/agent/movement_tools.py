"""Movement tools — player location changes and exit requirements."""

import json
import logging
from collections.abc import Mapping, Sequence

from livekit.agents.llm import ToolError, function_tool
from livekit.agents.voice import RunContext

import aethos_clock
import db
import db_content_queries
import db_exit_queries
import db_mutations
import db_mutations_travel
import db_queries
import db_quest_queries
import db_relationship_queries
import encounter_registry
import event_triggers
import event_types as E
import play_events
import quest_progress
import ward_resolution
from action_sound_content import publish_action_sound
from db_errors import db_tool
from event_bus import SpeechPayload
from game_events import publish_game_event
from location_gates import Way, refuse_entry
from player_rows import lock_players
from region_types import REGION_CITY
from session_data import SessionData
from session_map import map_locations
from tool_support import _validate_id, location_for_period
from veil_ward_events import veil_ward_payload

logger = logging.getLogger("divineruin.tools")


async def party_level_warning(
    destination: dict | None,
    member_ids: Sequence[str],
    *,
    queries,
    known_players: Mapping[str, dict] | None = None,
) -> dict[str, str]:
    recommended = destination.get("recommended_level") if destination else None
    if recommended is None:
        return {}

    total = 0
    for player_id in member_ids:
        player = known_players.get(player_id) if known_players is not None else None
        if player is None:
            player = await queries.get_player(player_id)
        if player is None:
            raise ToolError(f"Player '{player_id}' not found.")
        total += player["level"]
    if total <= (recommended - 3) * len(member_ids):
        return {"level_warning": f"This destination is recommended for level {recommended}."}
    return {}


@function_tool()
@db_tool
async def move_player(
    context: RunContext[SessionData],
    destination_id: str,
) -> str | tuple:
    """Move the party to a connected location. Provide the destination
    location ID from the current location's exits. Returns the full scene
    context for the new location. Arriving may complete a location-based quest stage; it then appears in
    `quest_updates` — voice its `narrative_beat` and any `gate_openings` lines. The stage has already advanced.
    If `level_warning` is returned, voice it before narrating arrival."""
    return await _move_player_impl(context, destination_id)


async def require_party_departure(
    member_ids: Sequence[str], destination_id: str, *, content, queries, conn
) -> dict[str, dict]:
    players = await lock_players(member_ids, queries=queries, conn=conn)
    await encounter_registry.require_departure(players, destination_id, content=content, conn=conn)
    return players


async def apply_arrival(
    session: SessionData,
    destination_id: str,
    destination_location: dict | None,
    *,
    content=db_content_queries,
    queries=db_queries,
    db_mod=db,
    mutations=db_mutations,
    travel_mutations=db_mutations_travel,
    check_departure: bool = False,
    period: str | None = None,
    authored: event_triggers.PendingEvents | None = None,
) -> str:
    """Apply party arrival at `destination_id`: persist location, map progress and travel state atomically,
    emit LOCATION_CHANGED + corruption tracking, sync session location/corruption, and record the
    visit + companion memory. Shared by move_player and the travel tool so both surface the same
    client-facing arrival side-effects (HUD location, visited-map, corruption). Returns the previous
    location id. Does NOT do exit-requirement gating or scene-context build — callers own those."""
    previous_location_id = session.location_id
    speaker_id = session.acting_player_id
    member_ids = tuple(sorted(session.party.member_ids))
    async with db_mod.transaction() as conn:
        session.validate_acting_player(speaker_id)
        if check_departure:
            await require_party_departure(member_ids, destination_id, content=content, queries=queries, conn=conn)
        apply = await write_arrival(
            session,
            destination_id,
            destination_location,
            previous_location_id,
            member_ids,
            conn=conn,
            period=period,
            authored=authored,
            content=content,
            queries=queries,
            db_mod=db_mod,
            mutations=mutations,
            travel_mutations=travel_mutations,
        )
    publish = apply()
    await publish()
    return previous_location_id


@play_events.session_operation
async def write_arrival(
    session: SessionData,
    destination_id: str,
    destination_location: dict | None,
    previous_location_id: str,
    member_ids: tuple[str, ...],
    *,
    conn,
    period: str | None = None,
    authored: event_triggers.PendingEvents | None = None,
    content=db_content_queries,
    queries=db_queries,
    db_mod=db,
    mutations=db_mutations,
    travel_mutations=db_mutations_travel,
):
    if destination_location is None:
        raise ToolError(f"Destination '{destination_id}' not found.")
    if period is None:
        period = aethos_clock.period(aethos_clock.now())
    presentation = location_for_period(destination_location, period)
    new_corruption = destination_location["corruption_level"]
    locations = await content.get_all_locations(conn=conn)
    positions = map_locations(locations)
    destination_exits = destination_location.get("exits", {})
    exit_connections = db_mod.extract_exit_connections(destination_exits)
    pending_events: list[tuple[str, dict]] = []

    if authored is None:
        authored = event_triggers.PendingEvents()
    if previous_location_id is not None and previous_location_id != destination_id:
        await event_triggers.settle(
            session, "place_left", previous_location_id, authored, conn=conn, content=content, queries=queries
        )

    await encounter_registry.enter(
        session,
        previous_location_id,
        destination_id,
        destination_location,
        member_ids,
        queries=queries,
        mutations=mutations,
        conn=conn,
    )

    for member_id in member_ids:
        await mutations.update_player_location(member_id, destination_id, conn=conn)
        if destination_id != previous_location_id:
            if previous_location_id is not None:
                await mutations.record_departure(member_id, previous_location_id, conn=conn)
            await mutations.upsert_map_progress(member_id, destination_id, exit_connections, conn=conn)
        await travel_mutations.update_player_travel_state(member_id, None, conn=conn)

    cue_count = len(authored.cues)
    await event_triggers.settle(
        session, "place_entered", destination_id, authored, conn=conn, content=content, queries=queries
    )
    replaces_default = len(authored.cues) > cue_count
    pending_events.extend(authored.events)

    # The Veil Ward is scope-owned (M24), so moving can change it: a party that walks out of a
    # warded location is no longer warded, and one that walks into a Sacred site is. Nothing
    # else re-reads the ward between casts, so without this the HUD indicator would keep lying.
    #
    # Resolved HERE, inside the transaction, against the DESTINATION: conn closes below and
    # session.location_id is not updated until after the commit, so the session still names the
    # location we are leaving.
    arrival_ward, arrival_scope = await ward_resolution.resolve_scope_ward_with_scope(
        session, conn=conn, location_id=destination_id
    )

    media = await db_exit_queries.load_media_prefetch(destination_id, locations, session.present_member_ids, conn=conn)
    pending_events.append(
        (
            E.LOCATION_CHANGED,
            SpeechPayload(
                {
                    "previous_location": previous_location_id,
                    "new_location": destination_id,
                    "location_name": destination_location.get("name", destination_id),
                    "atmosphere": presentation.get("atmosphere", ""),
                    "region": destination_location.get("region", ""),
                    "connections": exit_connections,
                    "ambient_sounds": presentation["ambient_sounds"],
                    "tags": destination_location.get("tags", []),
                    "map_locations": list(positions.values()),
                    "time_of_day": period,
                    "media_prefetch": media,
                },
                replaces_default=replaces_default,
            ),
        )
    )

    def apply():
        # Session state updated ONLY after successful commit
        session.location_id = destination_id
        authored.record_progress(session)

        # Corruption tracking — location-based, resets on safe areas.
        for member_id in member_ids:
            previous_corruption = session.member_state(member_id).corruption_level
            session.member_state(member_id).corruption_level = new_corruption
            if new_corruption != previous_corruption:
                pending_events.append(
                    (
                        E.HOLLOW_CORRUPTION_CHANGED,
                        SpeechPayload(
                            {
                                "player_id": member_id,
                                "level": new_corruption,
                                "previous": previous_corruption,
                                "location_id": destination_id,
                            },
                            replaces_default=replaces_default,
                        ),
                    )
                )

        # Ward tracking — scope-based, mirrors the corruption block above: compute, compare, append only
        # on change. `active` is the RESOLVED state (§3), which is exactly what resolve_scope_ward returns.
        previously_warded = session.location_ward is not None
        session.location_ward = arrival_ward
        if (arrival_ward is not None) != previously_warded:
            pending_events.append((E.VEIL_WARD_CHANGED, veil_ward_payload(arrival_ward, arrival_scope)))

        loc_name = destination_location.get("name", destination_id) if destination_location else destination_id
        session.record_companion_memory(f"Traveled to {loc_name}")
        if destination_id not in session.session_locations_visited:
            session.session_locations_visited.append(destination_id)
        for member_id in member_ids:
            session.record_player_metric(member_id, "locations_visited", destination_id)

        async def publish():
            for event_type, payload in pending_events:
                await publish_game_event(session.room, event_type, payload, event_bus=session.event_bus)

        return publish

    return apply


async def _move_player_impl(
    context: RunContext[SessionData],
    destination_id: str,
    *,
    db_mod=db,
    mutations=db_mutations,
    travel_mutations=db_mutations_travel,
    queries=db_queries,
    quest_queries=db_quest_queries,
    relationship_queries=db_relationship_queries,
    content=db_content_queries,
) -> str | tuple:
    session: SessionData = context.userdata
    async with session.combat_state_lock:
        if session.in_combat:
            raise ToolError("Cannot move between locations during combat.")
        return await _move_player_locked(
            context,
            destination_id,
            db_mod=db_mod,
            mutations=mutations,
            travel_mutations=travel_mutations,
            queries=queries,
            quest_queries=quest_queries,
            relationship_queries=relationship_queries,
            content=content,
        )


async def _move_player_locked(
    context: RunContext[SessionData],
    destination_id: str,
    *,
    db_mod,
    mutations,
    travel_mutations,
    queries,
    quest_queries,
    relationship_queries,
    content,
) -> str | tuple:
    logger.info("move_player called: destination_id=%s", destination_id)
    _validate_id(destination_id, "destination_id")
    session: SessionData = context.userdata

    current_location = await content.get_location(session.location_id)
    if current_location is None:
        raise ToolError(f"Current location '{session.location_id}' not found.")

    exits = current_location["exits"]
    route = next(
        ((direction, edge) for direction, edge in exits.items() if edge["destination"] == destination_id), None
    )
    if route is None:
        valid = [edge["destination"] for edge in exits.values()]
        raise ToolError(f"No exit to '{destination_id}' from current location. Valid destinations: {valid}.")
    direction, exit_entry = route

    destination_location = await content.get_location(destination_id)
    way = Way(session.location_id, direction, exit_entry, destination_location)
    if any(way.gates()):
        async with db_mod.transaction() as conn:
            if blocked := await refuse_entry(destination_id, way, session.present_member_ids, conn=conn):
                return blocked
    warning = await party_level_warning(destination_location, session.party.member_ids, queries=queries)

    # Shared arrival side-effects (location + map progress + LOCATION_CHANGED + corruption + visit).
    instant = aethos_clock.now()
    period = aethos_clock.period(instant)
    authored = event_triggers.PendingEvents()
    previous_location_id = await apply_arrival(
        session,
        destination_id,
        destination_location,
        queries=queries,
        db_mod=db_mod,
        mutations=mutations,
        travel_mutations=travel_mutations,
        check_departure=True,
        authored=authored,
        period=period,
        content=content,
    )
    quest_updates = await quest_progress.advance_on_arrival(
        context,
        destination_id,
        db_mod=db_mod,
        mutations=mutations,
        queries=queries,
        quest_queries=quest_queries,
        relationship_queries=relationship_queries,
        content=content,
    )
    await publish_action_sound(session, "action_move")
    session.record_event(f"Moved to {destination_id}")

    from scene_tools import _build_scene_context

    scene = await _build_scene_context(
        destination_id,
        session,
        location=destination_location,
        crossed=way,
        instant=instant,
        content=content,
        queries=queries,
        relationship_queries=relationship_queries,
    )
    result = {
        "moved": True,
        "previous_location": previous_location_id,
        "quest_updates": quest_updates,
        **scene,
        **authored.response(),
        **warning,
    }
    logger.info(
        "move_player result: %s → %s, %d NPCs, %d targets",
        previous_location_id,
        destination_id,
        len(result.get("npcs", [])),
        len(result.get("targets", [])),
    )
    return arrival_result(context, destination_id, destination_location, current_location["region_type"], result)


def arrival_result(
    context: RunContext[SessionData],
    destination_id: str,
    destination_location: dict | None,
    origin_region: str,
    result: dict,
) -> str | tuple:
    session = context.userdata
    dest_region = destination_location["region_type"] if destination_location is not None else REGION_CITY
    json_str = json.dumps(result)

    # Hand off ONLY on an activity-context change — entering or leaving a dispatch
    # activity (training), which gets its own focused agent. Region crossings (M7
    # story-003) NO LONGER hand off: region rides the Stage, so the same warm
    # ExplorationAgent persists across city/wilderness/dungeon and only its region
    # attribute is updated in place (keeping the cached static layer alive).
    from dispatch_agent import DispatchAgent, create_dispatch_agent

    dest_is_training = bool(destination_location and destination_location.get("agent_context") == "training")
    current_is_training = isinstance(context.session.current_agent, DispatchAgent)
    activity_change = dest_is_training != current_is_training

    if activity_change:
        from livekit.agents.llm import ChatContext

        from gameplay_agent import create_gameplay_agent

        dest_name = destination_location.get("name", destination_id) if destination_location else destination_id
        atmosphere = result["location"].get("atmosphere", "")

        if dest_is_training:
            parts = [f"The player has entered the training hall at {dest_name}."]
        else:
            parts = [f"The player has arrived at {dest_name} ({dest_region} region)."]
        if atmosphere:
            parts.append(f"The atmosphere is {atmosphere}.")
        if session.companion and session.companion.is_present:
            parts.append(f"{session.companion.name} is at the player's side.")
        parts.append(
            "Narrate the transition — describe what the player sees, hears, and feels "
            "as they enter this new area. Be vivid and sensory."
        )

        for receipt in (result, *result.get("quest_updates", ())):
            if authored := receipt.get("authored_events"):
                parts.append(json.dumps(authored))
        summary_ctx = ChatContext()
        summary_ctx.add_message(role="system", content=" ".join(parts))
        if dest_is_training:
            return create_dispatch_agent(chat_ctx=summary_ctx), json_str
        # Leaving dispatch back out to exploration — recreate the exploration agent
        # for the destination region (region passed through, but the prompt is now
        # region-agnostic, so this only seeds _agent_type).
        return create_gameplay_agent(
            dest_region, destination_id, companion=session.companion, chat_ctx=summary_ctx
        ), json_str

    # No handoff: a region crossing updates the persisting agent's region in place
    # (the transition narration is covered by NAVIGATION_PROMPT + the scene json above).
    if origin_region != dest_region:
        from gameplay_agent import set_agent_region

        set_agent_region(context.session.current_agent, dest_region)

    return json_str
