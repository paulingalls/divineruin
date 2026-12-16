"""Atomically rewind a fight to the preceding round's opening."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import TYPE_CHECKING

import asyncpg
from livekit.agents.llm import ToolError

import ability_combat_registry
import combat_round_checkpoint as checkpoints
import db
import db_mutations
import db_mutations_resonance
import db_queries
import event_types as E
import hp_changed_payload
import patron_ability_tools
import reaction_spend
import zhael_unravel_core as core
from caster_state import ConcentrationState
from combat_departure import forget_participant
from combat_down import sync_companion_consciousness
from combat_events import isolated_publish
from combat_phase import combat_outcome
from combat_state import CombatState, load_snapshot
from combat_ui_update import build_combat_ui_update
from game_events import publish_game_event
from inventory_refresh import publish_inventory
from oath_breach import breach_marker
from oaths import OathBook, TimedOath
from patron_ability_events import publish_patron_abilities
from player_projections import stamp_player_projections
from resonance_events import publish_resonance_changed
from zhael_unravel_core import GIFT as GIFT

if TYPE_CHECKING:
    from livekit.agents.voice import RunContext

    from session_data import SessionData


async def activate_direct(
    context: RunContext[SessionData], target_id: str | None, target_ids: list[str] | None, condition: str | None
) -> str:
    if target_id is not None or target_ids is not None or condition is not None:
        raise ToolError("Unravel Fate affects the whole fight. Omit entity and condition selectors.")
    return await activate(context.userdata)


def project_patron(result: dict) -> None:
    for ability in result["abilities"]:
        if ability["id"] == GIFT:
            ability["activation_hint"] = (
                f'Use activate(id="{GIFT}") at a round boundary before declarations. '
                "The previous round unhappens and everyone declares again."
            )


def _require_opening(state: CombatState) -> None:
    reason = core.opening_refusal(
        outcome=combat_outcome(state),
        beat=state.beat,
        open_window=state.open_window,
        held_actions=state.held_actions,
        ally_continuation=state.ally_continuation,
        wrap_continuation=state.wrap_continuation,
        legendary_continuation=state.legendary_continuation,
        ability_continuation_pending=ability_combat_registry.continuation_pending(state),
    )
    if reason is not None:
        raise ToolError(reason)


def _restore_combat(previous: dict, live: CombatState) -> CombatState:
    restored = load_snapshot(deepcopy(previous))
    restored.departed_player_ids = list(live.departed_player_ids)
    for pid in restored.departed_player_ids:
        forget_participant(restored, pid)
    return restored


async def _apply_player(conn: asyncpg.Connection, pid: str, plan: core.PlayerRestore) -> dict:
    await conn.execute(
        "UPDATE players SET data = (data - $2::text[]) || $3::jsonb WHERE player_id = $1",
        pid,
        plan.removed,
        json.dumps(plan.fields),
    )
    if plan.inventory_removed:
        await conn.executemany(
            "DELETE FROM player_inventory WHERE player_id = $1 AND item_id = $2 AND tainted = $3 "
            "AND stolen_from IS NOT DISTINCT FROM $4",
            [(pid, *key) for key in plan.inventory_removed],
        )
    if plan.inventory_changed:
        await conn.executemany(
            """INSERT INTO player_inventory (player_id, item_id, tainted, stolen_from, data) VALUES ($1,$2,$3,$4,$5::jsonb)
            ON CONFLICT (player_id, item_id, tainted, stolen_from) DO UPDATE SET data = EXCLUDED.data""",
            [
                (pid, slot["item_id"], slot["tainted"], slot["stolen_from"], json.dumps(slot["data"]))
                for slot in plan.inventory_changed
            ],
        )
    return await stamp_player_projections(pid, conn=conn)


async def _publish(
    session: SessionData,
    restored: CombatState,
    players: dict[str, dict],
    resonance_ids: set[str],
    patron_ids: set[str],
    inventory_ids: set[str],
) -> None:
    for pid, player in players.items():
        with isolated_publish("Unravel Fate HP"):
            await publish_game_event(
                session.room,
                E.HP_CHANGED,
                hp_changed_payload.from_player(player),
                session.event_bus,
                destination_identities=[pid],
            )
    for pid in sorted(resonance_ids):
        with isolated_publish("Unravel Fate Resonance"):
            await publish_resonance_changed(session, resonance_track=session.member_state(pid).resonance, caster_id=pid)
    with isolated_publish("Unravel Fate combat UI"):
        await publish_game_event(session.room, E.COMBAT_UI_UPDATE, build_combat_ui_update(restored), session.event_bus)
    for pid in sorted(patron_ids):
        with isolated_publish("Unravel Fate patron abilities"):
            await publish_patron_abilities(session.room, pid, session.event_bus)
    for pid in sorted(inventory_ids):
        with isolated_publish("Unravel Fate inventory"):
            await publish_inventory(session, pid)


async def activate(session: SessionData) -> str:
    async with session.combat_state_lock:
        live = session.combat_state
        if live is None:
            raise ToolError(core.NO_FIGHT)
        _require_opening(live)
        try:
            actor = session.actor_player_id
        except (RuntimeError, ValueError) as error:
            raise ToolError(str(error)) from error
        members = {member.player_id: member for member in session.party.members}
        history_ids = {pid for checkpoint in live.round_checkpoints for pid in checkpoint["players"]}
        participant_ids = {p.id for p in live.participants if p.type in ("player", "temporary_hollowed")}
        player_ids = sorted(members.keys() | history_ids | participant_ids)
        async with db.transaction() as conn:
            current = await db_queries.get_players_for_update(player_ids, conn=conn)
            if missing := members.keys() - current.keys():
                raise ToolError(f"Unravel Fate cannot restore missing players: {sorted(missing)}.")
            ability = await patron_ability_tools._locked_ability(conn, actor, GIFT)
            committed = await db_mutations.load_combat_state(live.combat_id, conn=conn, for_update=True)
            if committed is None:
                raise ToolError(core.NO_FIGHT)
            if committed.combat_id != live.combat_id or committed.round_number != live.round_number:
                raise ToolError("The fight opening changed. Reload it before using Unravel Fate.")
            _require_opening(committed)
            previous = core.previous_opening(committed.round_number, committed.round_checkpoints, members.keys())
            if isinstance(previous, str):
                raise ToolError(previous)
            for pid, player in current.items():
                marker = breach_marker(player)
                if (
                    marker
                    and marker.combat_id == committed.combat_id
                    and marker.round_number >= previous["round_number"]
                ):
                    raise ToolError("Unravel Fate cannot rewind across a broken Oath of Justice.")
                for oath in OathBook.from_player(player, pid).records:
                    if isinstance(oath, TimedOath) and oath.combat_id == committed.combat_id:
                        if oath.round_number >= previous["round_number"]:
                            raise ToolError("Unravel Fate cannot rewind across a sworn Promised Hour.")
                        if oath.transition_round is not None and oath.transition_round >= previous["round_number"]:
                            raise ToolError("Unravel Fate cannot rewind across a settled Promised Hour.")
            saved = previous["players"]
            current_opening = committed.round_checkpoints[-1]
            departed = set(committed.departed_player_ids)
            roster = (members.keys() & saved.keys()) - departed
            opening_roster = (members.keys() & current_opening["players"].keys()) - departed
            previous_image = checkpoints.combat_image(_restore_combat(previous["combat"], committed))
            reason = core.restore_refusal(
                committed=checkpoints.combat_image(committed),
                opening=checkpoints.combat_image(_restore_combat(current_opening["combat"], committed)),
                saved_party=current_opening["players"],
                current_party=await checkpoints.read_party(conn, sorted(opening_roster)),
                unspent=reaction_spend.unspent(),
                previous=previous_image,
                excluded_players=saved.keys() - roster,
            )
            if reason is not None:
                raise ToolError(reason)
            inventory = await checkpoints.read_inventory(conn, sorted(roster))
            plan = core.plan_restore(
                actor=actor,
                roster=roster,
                combat=previous_image,
                saved=saved,
                current=current,
                inventory=inventory,
                spends={pid: patron_ability_tools.spent_state(current[pid], GIFT) for pid in sorted(roster)},
                restore_keys=checkpoints.RESTORE_KEYS,
                restore_flags=checkpoints.RESTORE_FLAGS,
            )
            restored = load_snapshot(plan.combat)
            restored_players = {}
            inventory_ids = set()
            patron_ids = {actor}
            for pid, player in plan.players.items():
                restored_players[pid] = await _apply_player(conn, pid, player)
                if player.data.get("patron_gifts") != current[pid].get("patron_gifts"):
                    patron_ids.add(pid)
                if player.inventory_removed or player.inventory_changed:
                    inventory_ids.add(pid)
            await patron_ability_tools._write_spend(conn, session, actor, GIFT)
            await db_mutations_resonance.update_player_resonance(actor, plan.resonance_total, conn=conn)
            flags = {
                pid: plan.players[pid].session_flags
                if pid in plan.players
                else {key: getattr(member, key) for key in checkpoints.SESSION_FLAGS}
                for pid, member in members.items()
            }
            concentration = {
                pid: ConcentrationState.from_record(player.get("concentration"))
                for pid, player in restored_players.items()
            }
            tracks = {
                pid: await db_mutations_resonance.read_player_resonance(pid, conn=conn)
                for pid in sorted(roster | {actor})
            }
            await checkpoints.capture(session, restored, conn=conn, mutations=db_mutations, session_flags=flags)

        session.combat_state = restored
        for pid, track in tracks.items():
            member = members[pid]
            member.resonance.current = track["current"]
            member.resonance.flickering_bonus = track["flickering_bonus"]
            if pid in roster:
                member.concentration = concentration[pid]
                for key, value in flags[pid].items():
                    setattr(member, key, value)
        sync_companion_consciousness(session, restored)
        await _publish(session, restored, restored_players, set(tracks), patron_ids, inventory_ids)
    return json.dumps(
        patron_ability_tools._activation_response(
            GIFT,
            ability,
            {"round": restored.round_number, "dm_cue": "The last round unhappened. Everyone declares again."},
        )
    )
