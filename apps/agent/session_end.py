"""Session end: one shared recap for explicit end requests and session close.

Not on an agent's ``on_exit``. That runs on every mode handoff (``AgentActivity.drain``
awaits it, agent_activity.py:919-932), so a SESSION_END published there reached the client
on the way into every fight and flipped it to the end-of-session summary screen
(``apps/mobile/src/audio/game-event-handler.ts:264-291``). Debt 2009d9ef.
"""

from __future__ import annotations

import asyncio
import logging
from copy import deepcopy
from typing import TYPE_CHECKING

from livekit.agents import AgentSession
from livekit.agents.voice.events import CloseEvent, CloseReason

import db
import db_mutations
import event_types as E
import play_fights
import room_admin
import session_outcome
import spells
from caster_state import ConcentrationState
from combat_conditions_persist import reconcile_member_conditions
from combat_departure import forget_participant
from combat_round_checkpoint import combat_image
from combat_state import CombatState, load_snapshot
from concentration_break import end_concentration, remove_owned_spell_conditions
from game_events import publish_game_event
from host_handoff import promote_after_departure
from session_ledger import LiveEndReason
from session_summary import generate_session_summary

if TYPE_CHECKING:
    from session_data import SessionData

logger = logging.getLogger("divineruin.session_end")

# Allow a full reply already in playout, then model and voice startup and a brief goodbye.
CLOSING_LINE_SECONDS = 45.0


async def _closing_deadline() -> None:
    await asyncio.sleep(CLOSING_LINE_SECONDS)
    logger.warning("Session closing line dropped: it exceeded the %g-second deadline", CLOSING_LINE_SECONDS)


def ensure_session_end(
    sd: SessionData,
    *,
    session: AgentSession | None = None,
    closing: str | None = None,
    reason: LiveEndReason | None = None,
    event: CloseEvent | None = None,
) -> asyncio.Task[None]:
    """The one end path for Leave, close callbacks and session caps; never retry a recap."""
    if sd.session_end_task is None:
        sd.session_end_task = asyncio.create_task(_end(sd, session, closing, sd.close_reason or reason, event))
    return sd.session_end_task


async def _end(
    sd: SessionData,
    session: AgentSession | None,
    closing: str | None,
    reason: LiveEndReason | None,
    event: CloseEvent | None,
) -> None:
    if event is not None and sd.lifetime is not None:
        await sd.lifetime.startup_finished.wait()
        if not sd.lifetime.started:
            return
    takeover_room = None
    if reason is None:
        if event is not None and event.reason == CloseReason.JOB_SHUTDOWN:
            reason = "job_shutdown"
            takeover_room = sd.room.name if sd.room is not None else None
        else:
            reason = "error"
            if event is None or event.reason != CloseReason.ERROR:
                logger.warning("Unattributed close of session %s: %s", sd.session_id, event and event.reason)
    state: session_outcome.State | None = "failed"
    try:
        if closing is not None:
            from speech_delivery import deliver_speech

            assert session is not None
            await deliver_speech(
                session, closing, logger, "Session closing line", revoked=_closing_deadline, tool_choice="none"
            )
        if event is None or sd.background is not None:
            state = None
            await run_session_end(sd)
    finally:
        try:
            await session_outcome.finalize(
                sd.primary_player_id, sd.session_id, state, sd.lifetime, reason=reason, takeover_room=takeover_room
            )
        finally:
            if session is not None:
                await session.aclose()


async def run_guest_departure(sd: SessionData, player_id: str, session) -> None:
    """Complete one member's goodbye after their turn has finished playing."""
    end_published = False
    removed = False
    saved = False
    guest_completion = player_id != (sd.outcome_player_id or sd.primary_player_id)
    summary_in_progress = False
    try:
        if sd.departing_player_id != player_id or not sd.party.contains(player_id):
            raise RuntimeError(f"No pending departure for {player_id!r}")
        if sd.room is None or not sd.room.name:
            raise RuntimeError("Guest departure requires a named LiveKit room")
        lifecycle = sd.multiplayer_owner.lifecycle if sd.multiplayer_owner else None
        if lifecycle is None:
            raise RuntimeError("Guest departure requires party lifecycle")
        summary_in_progress = True
        payload = await generate_session_summary(sd, sd.transcript_path, sd.session_start_time, player_id=player_id)
        summary_in_progress = False
        payload = {**payload, "player_id": player_id}
        await publish_game_event(sd.room, E.SESSION_END, payload, sd.event_bus)
        end_published = True
        summary_in_progress = True
        await db_mutations.save_session_summary(player_id, sd.session_id, payload)
        await session_outcome.complete(player_id, sd.session_id, "saved", guest_completion=guest_completion)
        saved = True
        async with sd.combat_state_lock:
            await _end_departing_concentration(sd, player_id)
            await room_admin.remove_player(sd.room.name, player_id)
            removed = True
            lifecycle.mark_departed(player_id)
        try:
            if sd.lifetime is not None:
                await sd.lifetime.member_left(player_id)
        except Exception:
            logger.exception("Failed to close membership for player %s in session %s", player_id, sd.session_id)
        finally:
            if player_id == sd.primary_player_id:
                await promote_after_departure(sd, player_id, session)
            else:
                sd.party.members[:] = [member for member in sd.party.members if member.player_id != player_id]
    except Exception:
        logger.exception("Guest departure failed for %s", player_id)
        try:
            if saved and not removed:
                await session_outcome.invalidate_departure(player_id, sd.session_id, guest_completion=guest_completion)
            elif not saved and summary_in_progress:
                await session_outcome.complete(player_id, sd.session_id, "failed", guest_completion=guest_completion)
        except Exception:
            logger.exception("Failed to update departure outcome for %s", player_id)
        if end_published and not removed:
            try:
                await publish_game_event(
                    sd.room, E.SESSION_END, {"player_id": player_id, "cancelled": True}, sd.event_bus
                )
            except Exception:
                logger.exception("Failed to cancel guest end event for %s", player_id)
        if removed:
            instruction = "Tell the party the departure completed but the new primary could not be prepared."
        else:
            instruction = "Tell the party briefly that the departure failed and they can try again."
        session.generate_reply(instructions=instruction)
        raise
    finally:
        # The leaver's own disconnect can land at any await above; clear it only once they are
        # out of the party, so a member still in it keeps the grace that retries their departure.
        if sd.reconnection_owner is not None and not sd.party.contains(player_id):
            sd.reconnection_owner.member_departed(player_id)
        sd.settle_departure()


async def _end_departing_concentration(sd: SessionData, player_id: str) -> None:
    member = sd.member_state(player_id)
    if not member.concentration.is_active and sd.combat_state is None:
        return
    state = deepcopy(sd.combat_state)
    updates = {}
    cancelled_roll = False
    async with db.transaction() as conn:
        ledger = await play_fights.lock_session(conn, sd.lifetime, allow_closed=True) if state is not None else None
        await end_concentration(sd, player_id, combat_state=state, conn=conn, updates=updates, release_combat_rows=True)
        if state is not None:
            _forget_caster_in_history(state, player_id, member.concentration.spell_id)
            if (participant := state.get_participant(player_id)) is not None:
                await reconcile_member_conditions(participant, conn=conn)
                if ledger is not None:
                    await play_fights.depart(conn, ledger.session_id, state.combat_id, participant)
                state.departed_player_ids.append(player_id)
                cancelled_roll = forget_participant(state, player_id)
            if ledger is not None or sd.lifetime is None:
                await db_mutations.save_combat_state(state.combat_id, state.to_dict(), conn=conn)
    member.concentration = updates.get(player_id, member.concentration)
    sd.combat_state = state
    if state is not None and sd.fate_offer is not None and (cancelled_roll or sd.fate_offer.roller_id == player_id):
        sd.fate_offer = None


def _forget_caster_in_history(state: CombatState, caster_id: str, spell_id: str | None) -> None:
    """Edit each round image so a rewind cannot restore effects a departed caster sustained."""
    for checkpoint in state.round_checkpoints:
        data = checkpoint["players"].get(caster_id, {}).get("data", {})
        held = ConcentrationState.from_record(data.get("concentration")).spell_id
        if "concentration" in data:
            data["concentration"] = {"spell_id": None}
        image = load_snapshot(checkpoint["combat"])
        for sid in {sid for sid in (spell_id, held) if sid is not None}:
            remove_owned_spell_conditions(image, sid, caster_id, applied=spells.get_spell(sid).applies_condition)
        checkpoint["combat"] = combat_image(image)


async def run_session_end(sd: SessionData) -> None:
    """Generate the session summary, publish it to the client, and store the row.

    Every input is session-scoped, read off ``SessionData``: an agent instance knows only
    its own slice of the session, and the recap covers the whole of it. A lone remaining
    member gets their own tallies, because after a host hand-off the session-wide ones still
    hold the departed host's earnings.
    """
    sole_member = sd.primary_player_id if len(sd.party.members) == 1 else None
    player_id = sd.primary_player_id
    try:
        payload = await generate_session_summary(sd, sd.transcript_path, sd.session_start_time, player_id=sole_member)
        await db_mutations.save_session_summary(player_id, sd.session_id, payload)
    except BaseException:
        await session_outcome.complete(
            player_id,
            sd.session_id,
            "failed",
            guest_completion=player_id != (sd.outcome_player_id or sd.primary_player_id),
        )
        raise
    await session_outcome.complete(
        player_id, sd.session_id, "saved", guest_completion=player_id != (sd.outcome_player_id or sd.primary_player_id)
    )
    await publish_game_event(sd.room, E.SESSION_END, payload, sd.event_bus)
