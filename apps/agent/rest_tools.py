"""Safe, atomic party recovery through the exploration rest verb."""

import json

from livekit.agents.llm import ToolError, function_tool
from livekit.agents.voice import RunContext

import ability_persistence
import concentration_lifetime
import db
import db_content_queries
import db_mutations
import db_mutations_conditions
import db_mutations_travel
import db_queries
import db_session_queries
import event_types as E
import infusion
import temp_hp
from archetypes import get_archetype_chassis
from attribute_increase_persistence import lock_increases
from conditions import hollowed_stage
from db_errors import db_tool
from game_events import publish_game_event
from hollowed_progression import advance_hollowed_on_long_rest, drain_hollowed_on_long_rest
from patron_gift_tools import recharge
from patron_passives import effective_max_hp
from resonance_events import publish_resonance_changed
from rest_mechanics import RestType, apply_rest, record_last_rested_settlement, reset_resonance_on_rest
from session_data import SessionData
from song_of_rest import Recovery, apply_song_of_rest


def _pool_values(player: dict, key: str) -> tuple[int, int]:
    pool = player.get(key)
    if not isinstance(pool, dict) or any(type(pool.get(k)) is not int for k in ("current", "max")):
        raise ValueError(f"Rest requires integer {key}.current and {key}.max")
    return pool["current"], pool["max"]


@function_tool()
@db_tool
async def rest(context: RunContext[SessionData], rest_type: RestType, use_song_of_rest: bool) -> str:
    """Rest when players choose recovery at a safe inn or tavern; narrate the returned
    recovery or refusal. short: Stamina refills and Focus recovers to half.
    Set use_song_of_rest=true only when the party wants a learned Song of Rest during
    a short rest. One eligible singer pays Focus after recovery and each resting member
    who can hear rolls extra healing. Use false for ordinary rests.
    long: HP, Stamina and Focus refill and the settlement becomes the party's anchor.
    Narrate any Hollowed worsening or Wisdom loss listed in hollowed_changes.
    Rest is unavailable during combat or outside a safe rest location. Present,
    co-located party members recover together.
    """
    if use_song_of_rest and rest_type != "short":
        raise ToolError("Song of Rest can only be used during a short rest.")
    session = context.userdata
    actor = session.acting_player_id
    owner = session.multiplayer_owner
    member_ids = sorted(pid for pid in session.party.member_ids if owner.lifecycle.is_live(pid)) if owner else [actor]
    if actor not in member_ids:
        raise ToolError("You must be present to rest.")
    async with session.combat_state_lock:
        if session.in_combat:
            raise ToolError("You cannot rest during combat.")
        location_id = session.location_id
        try:
            location = await db_content_queries.get_location(location_id)
        except ValueError as error:
            raise ToolError(str(error)) from error
        if location is None:
            raise ValueError(f"Rest location {location_id!r} is missing")
        if "rest" not in location.get("tags", []):
            raise ToolError("This location has no place to rest.")
        if not location.get("settlement_tier"):
            raise ToolError("Rest requires an inn or tavern in a settlement.")
        if "danger_level" in location and location["danger_level"] != 0:
            raise ToolError("It is too dangerous to rest here.")
        anchor = None
        hollowed_changes = []
        song = None
        async with db.transaction() as conn:
            party_ids = sorted(session.party.member_ids) if owner else member_ids
            party = await db_queries.get_players_for_update(party_ids, conn=conn)
            if set(party) != set(party_ids):
                raise ValueError(f"Rest is missing player rows: {set(party_ids) - set(party)}")
            if party[actor].get("location_id") != location_id:
                raise ToolError("You are no longer at this rest location.")
            players = {pid: party[pid] for pid in member_ids if party[pid].get("location_id") == location_id}
            # The hour passes for the whole party; only the members resting here recover.
            concentration_updates, concentration_expired = await concentration_lifetime.settle_time(
                session, party, 3600, long_rest_ids=players if rest_type == "long" else (), conn=conn
            )
            if concentration_expired:
                players = await db_queries.get_players_for_update(sorted(players), conn=conn)
            recovery: dict[str, Recovery] = {}
            max_hp: dict[str, int] = {}
            for pid, row in players.items():
                current_hp, base_max_hp = _pool_values(row, "hp")
                max_hp[pid] = effective_max_hp(row, base_max_hp)
                resource = get_archetype_chassis(row["class"]).resource
                stamina = _pool_values(row, "stamina") if "stamina" in row or resource.stamina_formula else None
                focus = _pool_values(row, "focus") if "focus" in row or resource.focus_formula else None
                recovery[pid] = apply_rest(
                    rest_type, *(stamina or (None, None)), *(focus or (None, None)), current_hp, max_hp[pid]
                )
            if use_song_of_rest:
                remote_ids = [pid for pid in member_ids if pid not in players]
                song = await apply_song_of_rest(players, recovery, max_hp, remote_ids, conn=conn)
            session.validate_acting_player(actor)
            if rest_type == "long":
                anchor = await record_last_rested_settlement(list(players), location_id, conn=conn)
            for pid, (stamina, focus, hp) in recovery.items():
                session.validate_acting_player(actor)
                if hp != players[pid]["hp"]["current"]:
                    await db_mutations.update_player_hp(pid, hp, conn=conn)
                player = players[pid]
                drain = await drain_hollowed_on_long_rest(pid, player, conn=conn) if rest_type == "long" else None
                if drain is None:
                    await ability_persistence.update_player_resources(pid, stamina=stamina, focus=focus, conn=conn)
                if rest_type == "long":
                    await infusion.clear(pid, player, conn=conn)
                    if temp_hp.from_player(player):
                        await db_mutations.update_player_temp_hp(pid, 0, conn=conn)
                    await db_mutations_travel.reset_travel_hours(pid, conn=conn)
                await reset_resonance_on_rest(pid, conn=conn)
                await recharge(pid, player, rest_type, conn=conn)
                if rest_type == "long":
                    await lock_increases(pid, player, conn=conn)
                    active = player.get("conditions")
                    advanced = advance_hollowed_on_long_rest(active) if drain is None else None
                    if advanced is not None:
                        await db_mutations_conditions.save_player_conditions(pid, advanced, conn=conn)
                    if advanced is not None or drain is not None:
                        stage = hollowed_stage(active)
                        hollowed_changes.append(
                            {
                                "player_id": pid,
                                "name": player["name"],
                                "from_stage": stage,
                                "to_stage": hollowed_stage(advanced) if advanced is not None else stage,
                                **(drain or {}),
                            }
                        )
        concentration_lifetime.adopt(session, concentration_updates)
        for pid in players:
            session.member_state(pid).resonance.current = 0
        for pid in players:
            payload = await db_session_queries.get_session_init_payload(
                pid, present_member_ids=session.present_member_ids
            )
            await publish_game_event(
                session.room, E.SESSION_INIT, payload, session.event_bus, destination_identities=[pid]
            )
            from patron_ability_events import publish_patron_abilities

            await publish_patron_abilities(session.room, pid, session.event_bus)
            await publish_resonance_changed(session, resonance_track=session.member_state(pid).resonance, caster_id=pid)
        return json.dumps(
            {
                "rested": True,
                "rest_type": rest_type,
                "location_id": location_id,
                "players": list(players),
                "settlement_id": anchor,
                "hollowed_changes": hollowed_changes,
                **({"concentration_expired": concentration_expired} if concentration_expired else {}),
                **({"song_of_rest": song} if song is not None else {}),
            }
        )
