"""Apply authored world effects inside the caller's transaction."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import asyncpg
from livekit.agents.llm import ToolError

import aethos_clock
import db_content_queries
import db_mutations
import db_mutations_reputation
import db_relationship_queries
import event_types as E
from disposition import build_disposition_changed_payload, resolve_disposition, resolve_disposition_target
from location_gates import Way, claim_openings
from npc_moves import move_npc
from npcs import disposition_npc_id
from role_archetypes import shift_disposition
from session_data import SessionData
from world_effect_parser import parse_world_effect
from world_effect_targets import COMPANION_SHORTHAND, unlock_flag
from world_flags import set_world_flag

logger = logging.getLogger("divineruin.tools")


@dataclass
class PendingOpenings:
    """One stage's raised flags and opening lines. Several places may share a flag."""

    opening_member_ids: tuple[str, ...] | None = None
    raised: set[str] = field(default_factory=set)
    lines: dict[str, str] = field(default_factory=dict)


async def apply_world_effects(
    effects: list[str],
    session: SessionData,
    pending_events: list[tuple[str, dict]],
    conn: asyncpg.Connection | asyncpg.Pool | None = None,
    *,
    mutations=db_mutations,
    relationship_queries=db_relationship_queries,
    content=db_content_queries,
    reputation_mutations=db_mutations_reputation,
    party_ids: tuple[str, ...] | None = None,
    pending_notes: list[str] | None = None,
    actor_id: str | None = None,
    pending_openings: PendingOpenings | None = None,
    start_quest: Callable[[str], Awaitable[None]] | None = None,
) -> None:
    """Apply authored effects on the caller's transaction and collect their output."""
    record_note = session.record_event if pending_notes is None else pending_notes.append
    actor_id = actor_id if actor_id is not None else session.acting_player_id
    party_ids = party_ids if party_ids is not None else tuple(session.party.member_ids)
    for effect_str in effects:
        effect = parse_world_effect(effect_str)
        if effect[0] == "player_flag":
            _, flag, value = effect
            for pid in party_ids:
                await mutations.set_player_flag(pid, flag, value, conn=conn)
            continue
        if effect[0] == "disposition":
            _, shorthand, delta = effect
            if shorthand == COMPANION_SHORTHAND:
                if session.companion is None:
                    raise ToolError("This effect requires a bound companion.")
                npc_id = session.companion.id
                npc_name, default_disposition = session.companion.name, "neutral"
            else:
                npc_id = disposition_npc_id(shorthand)
                npc_name, default_disposition, _ = await resolve_disposition_target(
                    npc_id, session.companion, content_mod=content
                )
            reason = f"world_effect: {effect_str}"
            for pid in party_ids:
                current = await resolve_disposition(
                    npc_id,
                    pid,
                    conn=conn,
                    relationship_queries_mod=relationship_queries,
                    default_disposition=default_disposition,
                )
                new_disp = shift_disposition(current, delta, off_ladder="neutral")
                await mutations.set_npc_disposition(npc_id, pid, new_disp, reason, conn=conn)
                if pid == actor_id:
                    pending_events.append(
                        (
                            E.DISPOSITION_CHANGED,
                            build_disposition_changed_payload(npc_id, npc_name, current, new_disp, reason),
                        )
                    )
                logger.info("World effect: %s disposition %s → %s", npc_id, current, new_disp)
            continue

        if effect[0] == "reputation":
            _, faction_id, event_type, delta = effect
            faction = await content.get_faction(faction_id)
            if faction is None:
                raise ValueError(f"Unknown faction in world effect: {effect_str}")
            for pid in party_ids:
                new_value = await reputation_mutations.adjust_player_faction_reputation(
                    pid, faction_id, delta, f"world_effect: {effect_str}", conn=conn
                )
                if pid == actor_id:
                    record_note(f"{faction_id} reputation {delta:+d} → {new_value} ({event_type})")
                logger.info("World effect: %s reputation %+d → %s", faction_id, delta, new_value)
            continue

        if effect[0] == "move_npc":
            await move_npc(effect[1], effect[2], aethos_clock.now(), conn)
            continue

        if effect[0] == "event":
            pending_events.append((E.WORLD_EVENT, {"event_id": effect[1]}))
            continue

        if effect[0] == "start_quest":
            if start_quest is None:
                raise ValueError("start_quest requires an authored event")
            await start_quest(effect[1])
            continue

        await _apply_shared_effect(effect[0], effect[1], session, party_ids, pending_openings, conn, content)


async def _apply_shared_effect(
    kind: str,
    target: str,
    session: SessionData,
    party_ids: tuple[str, ...],
    pending_openings: PendingOpenings | None,
    conn: asyncpg.Connection | asyncpg.Pool | None,
    content,
) -> None:
    if conn is None:
        raise ValueError(f"{kind} requires a transaction")
    match kind:
        case "world_flag":
            if await set_world_flag(target, True, conn=conn) and pending_openings is not None:
                pending_openings.raised.add(target)
        case "unlock_location":
            if pending_openings is None:
                raise ValueError("unlock_location requires an opening cue sink")
            location = await content.get_location(target, uncached_conn=conn)
            if location is None:
                raise ValueError(f"Unknown location in world effect: {target!r}")
            key = Way(target, None, None, location).key(location)
            flag = unlock_flag(location)
            if await set_world_flag(flag, True, conn=conn):
                pending_openings.raised.add(flag)
            opened = (key,) if flag in pending_openings.raised else ()
            present = pending_openings.opening_member_ids
            if present is None:
                present = session.present_member_ids
            if await claim_openings(present, {key: location["open_hint"]}, opened=opened, conn=conn):
                pending_openings.lines[key] = location["open_hint"]
        case "offer_quest":
            await conn.execute(
                """
                INSERT INTO public.quest_offers (player_id, quest_id)
                SELECT player_id, $2 FROM unnest($1::text[]) AS player_id
                ON CONFLICT DO NOTHING
                """,
                party_ids,
                target,
            )
        case _:
            raise ValueError(f"Unhandled world effect kind: {kind!r}")
