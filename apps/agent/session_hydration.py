"""Session-init state hydration — rehydrate persisted resonance/veil_ward/concentration and
set+persist the gated Thessyn flickering_bonus once per fresh session (M3.5 / story-004).

agent.dm_session builds a fresh SessionData whose resonance/veil_ward/concentration sit at their
defaults — it never reloaded the values a returning player persisted last session. This composer
closes that gap and wires the Thessyn Deep-Adaptation chain end-to-end:

  1. read the three persisted states from players.data onto SessionData,
  2. increment the player session_count once (story-002, hydrate_player_session),
  3. compute the session-gated flickering_bonus (story-003, compute_flickering_bonus) and BOTH
     set it on ResonanceTrack AND persist it (story-001, update_player_flickering_bonus).

Persisting the gated bonus is the crux: it makes the DB-read path (read_player_resonance) and the
in-memory session derive the SAME Resonance band — one source, no drift (concern 90fdda98f16b).

Called once per fresh session by agent.dm_session — reconnects reuse the in-memory SessionData
(_setup_reconnection), mirroring hydrate_companion_state's once-per-session contract. The injected
*_mod params are the test seam (mirrors _cast_spell_impl's DI); production uses the defaults.
"""

import asyncio
import json
from datetime import UTC, datetime

import asyncpg

import concealment
import db
import db_content_queries
import db_mutations
import db_mutations_concentration
import db_mutations_divine
import db_mutations_resonance
import db_mutations_resurrection
import db_mutations_travel
import db_mutations_veil_ward
import db_queries
import event_types as E
import favor_rules
import game_events
import oath_breach
import patron_gift_tools
import player_session
import racial_resonance
from player_projections import stamp_player_projections
from retired_places import relocation_cue, retired_successor
from session_data import ConcentrationState, SessionData
from veil_ward import WardScope


def _retired_references(
    player: dict, default_location: str | None, locations: dict[str, dict]
) -> tuple[str | None, str | None, str | None]:
    travel = player.get("travel_state") or {}
    return (
        retired_successor(player.get("location_id") or default_location, locations),
        retired_successor(player.get("last_rested_settlement_id"), locations),
        retired_successor(travel.get("destination"), locations),
    )


async def admit_player_places(
    player_id: str,
    player: dict,
    *,
    default_location: str | None = None,
    first_session: bool = False,
) -> tuple[dict, str]:
    if not any(
        (
            player.get("location_id"),
            default_location,
            player.get("last_rested_settlement_id"),
            player.get("travel_state"),
        )
    ):
        return player, ""
    locations = await db_content_queries.get_all_locations()
    if not any(_retired_references(player, default_location, locations)):
        return player, ""

    async with db.transaction() as conn:
        locked = await db_queries.get_player(player_id, conn=conn, for_update=True)
        if locked is None:
            raise RuntimeError(f"Player {player_id!r} disappeared during place admission")
        origin = locked.get("location_id") or default_location
        location, rest, destination = _retired_references(locked, default_location, locations)
        if location is not None:
            await db_mutations.update_player_location(player_id, location, conn=conn)
            locked["location_id"] = location
        if rest is not None:
            await db_mutations_resurrection.set_last_rested_settlement(player_id, rest, conn=conn)
            locked["last_rested_settlement_id"] = rest
        if destination is not None:
            travel = {**locked["travel_state"], "destination": destination}
            await db_mutations_travel.update_player_travel_state(player_id, travel, conn=conn)
            locked["travel_state"] = travel
        cue = relocation_cue(
            locked.get("name") or player_id,
            (origin, location) if origin is not None and location is not None and not first_session else None,
            destination,
            location or origin,
            locations,
        )
    return locked, cue


async def apply_session_favor_decay(
    session: SessionData,
    player_id: str,
    *,
    now: datetime | None = None,
    conn: asyncpg.Pool | None = None,
) -> tuple[str, int] | None:
    instant = now or datetime.now(UTC)
    source = conn or await db.get_pool()
    async with source.acquire() as connection:
        return await _decay_locked(session, player_id, connection, instant)


async def _decay_locked(session: SessionData, player_id: str, connection, now: datetime) -> tuple[str, int] | None:
    payload = None
    async with connection.transaction():
        row = await connection.fetchrow(
            "SELECT data->'divine_favor' AS favor FROM players WHERE player_id=$1 FOR UPDATE",
            player_id,
        )
        if row is None:
            raise ValueError(f"missing player row: {player_id}")
        favor = row["favor"]
        if isinstance(favor, str):
            favor = json.loads(favor)
        amount = await _session_decay_amount(player_id, favor or {}, connection, now)
        if not amount:
            await stamp_player_projections(player_id, conn=connection)
            return None
        previous = favor["level"]
        new_level = favor_rules.apply_favor_delta(previous, favor["max"], -amount)
        await db_mutations_divine.persist_favor_decay(player_id, new_level, now.isoformat(), conn=connection)
        if new_level != previous:
            payload = favor_rules.build_divine_favor_changed_payload(
                player_id=player_id,
                patron_id=favor["patron"],
                previous_level=previous,
                new_level=new_level,
                max_level=favor["max"],
                last_whisper_level=favor["last_whisper_level"],
                reason="neglect",
            )
    if payload is not None:
        if player_id == session.primary_player_id:
            session.favor_loss = (payload["patron_id"], -payload["amount"])
        await game_events.publish_game_event(session.room, E.DIVINE_FAVOR_CHANGED, payload, session.event_bus)
        return payload["patron_id"], -payload["amount"]
    return None


async def _session_decay_amount(player_id: str, favor: dict, connection: asyncpg.Connection, now: datetime) -> int:
    if (favor.get("patron") or "none") == "none":
        return 0
    if "last_served_at" not in favor and "last_decay_at" not in favor:
        await db_mutations_divine.initialize_favor_clock(player_id, now.isoformat(), conn=connection)
        return 0
    return favor_rules.neglect_decay(favor, now)


async def hydrate_patron_ability_session(
    session: SessionData,
    player_id: str,
    *,
    conn: asyncpg.Pool | None = None,
) -> None:
    lock = session.patron_ability_entry_locks.setdefault(player_id, asyncio.Lock())
    async with lock:
        if player_id in session.patron_ability_entries:
            return
        source = conn or await db.get_pool()
        async with source.acquire() as connection:
            await _recharge_session_abilities(player_id, session.session_id, connection)
        session.patron_ability_entries.add(player_id)
    from patron_ability_events import publish_patron_abilities

    await publish_patron_abilities(session.room, player_id, session.event_bus)


async def _recharge_session_abilities(player_id: str, session_id: str, connection) -> None:
    async with connection.transaction():
        player = await db_queries.get_player(player_id, conn=connection, for_update=True)
        if player is None:
            raise ValueError(f"missing player row: {player_id}")
        await patron_gift_tools.recharge(player_id, player, "per_session", conn=connection)
        await oath_breach.enter_session(player_id, player, session_id, conn=connection)


async def hydrate_session_state(
    session: SessionData,
    player: dict,
    *,
    resonance_mutations_mod=db_mutations_resonance,
    veil_ward_mutations_mod=db_mutations_veil_ward,
    concentration_mutations_mod=db_mutations_concentration,
    player_session_mod=player_session,
    racial_mod=racial_resonance,
    conn: asyncpg.Pool | None = None,
    now: datetime | None = None,
) -> None:
    """Rehydrate a FRESH session's persisted state and set+persist the gated Thessyn bonus.

    Loads resonance/concentration from players.data onto ``session`` and the veil ward from the
    session's LOCATION scope (M24: the ward is scope-owned, so it is not on the player row),
    increments the player session_count once, and computes the session-gated flickering_bonus
    which it BOTH sets on ResonanceTrack AND persists — so the DB-read path and the in-memory
    session derive one band. A None/non-Thessyn race short-circuits the gate to 0 (still
    persisted — a harmless 0).
    """
    player_id = session.primary_player_id
    await hydrate_patron_ability_session(session, player_id, conn=conn)
    if not session.in_combat:
        await concealment.expire_orphaned_gift(player_id, player, conn=conn)
    res = await resonance_mutations_mod.read_player_resonance(player_id, conn=conn)
    # The ward is read from the LOCATION the session starts in, never from the player row (M24).
    # A fresh session is never in combat, so a location scope is the only one that can cover it.
    ward = await veil_ward_mutations_mod.read_active_ward(WardScope.location(session.location_id), conn=conn)
    conc = await concentration_mutations_mod.read_player_concentration(player_id, conn=conn)
    session_count = await player_session_mod.hydrate_player_session(player_id, conn=conn)

    # The gated band-shift is computed from the just-incremented count + race, then persisted so a
    # later read_player_resonance derives the same band the session holds (single source, no drift).
    # Write only on a real transition: res["flickering_bonus"] is the persisted value already in
    # hand, so a steady band (non-Thessyn 0==0, a Thessyn past the gate 1==1) skips the redundant
    # UPDATE and we persist only when the Deep-Adaptation crossing actually shifts the bonus.
    bonus = racial_mod.compute_flickering_bonus(player.get("race"), session_count)
    if bonus != res["flickering_bonus"]:
        await resonance_mutations_mod.update_player_flickering_bonus(player_id, bonus, conn=conn)

    session.resonance.current = res["current"]
    session.resonance.flickering_bonus = bonus
    # The HUD mirror, not an authority: None for an unwarded scope, absence rather than a
    # default-inactive row. The cast path resolves its own ward from the DB (ward_resolution).
    session.location_ward = ward
    session.concentration = ConcentrationState.from_record(conc)
    await apply_session_favor_decay(session, player_id, now=now, conn=conn)
