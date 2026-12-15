"""Hearthfire's encounter zone and round effects."""

import math
from copy import deepcopy
from functools import partial
from typing import TYPE_CHECKING

from livekit.agents.llm import ToolError

import check_resolution_save
import combat_spatial
import combat_spell_heal
import dice
import event_types as E
import hp_changed_payload
from aelora_hearthfire_registration import GIFT
from combat_down import is_terminally_down
from combat_movement_cost import AXES
from combat_participant import CombatParticipant
from combat_state import CombatState
from healing_dice import maximum_healing, shared_roll

if TYPE_CHECKING:
    from combat_events import EventSink
    from combat_fate_rolls import PacketRolls
    from session_data import SessionData


def _zones(state: CombatState) -> list[dict]:
    record = state.ability_records.get(GIFT)
    return record["zones"] if record is not None else []


def _occupants(state: CombatState, spatial: dict, zone: dict) -> list[CombatParticipant]:
    return [
        target
        for target in state.participants
        if combat_spatial.inside(zone["center"], combat_spatial.position(spatial, target.id), zone["radius_ft"])
    ]


def facts(state: CombatState, effects: dict, *, terminal: bool = False) -> dict:
    zones = []
    if not terminal and _zones(state):
        spatial = combat_spatial.require_spatial(state)
        for zone in _zones(state):
            occupants = [{"id": p.id, "name": p.name} for p in _occupants(state, spatial, zone)]
            zones.append({**zone, "occupants": occupants})
    return {"zones": zones, "heals": effects.get("heals", [])}


def place(state: CombatState | None, actor: str, *, target_id: str | None) -> tuple[CombatState, dict]:
    from patron_combat_edges import require_complete_round

    if state is None:
        raise ToolError("Hearthfire can only be used in combat.")
    require_complete_round(state, GIFT)
    # A zone placed mid-wrap would tick on resume without its first heal.
    if state.wrap_continuation is not None:
        raise ToolError("Finish the partially resolved round before using Hearthfire.")
    follower = state.get_participant(actor)
    if follower is None or follower.type != "player" or not follower.is_standing or is_terminally_down(follower):
        raise ToolError("Hearthfire requires a standing player in this fight.")

    updated = deepcopy(state)
    spatial = combat_spatial.require_spatial(updated)
    updated.ability_records.setdefault(GIFT, {"zones": []})["zones"].append(
        {
            "source_id": actor,
            "center": combat_spatial.position(spatial, actor),
            "radius_ft": 15,
            "rounds_remaining": 3,
            "admitted_ids": [],
            "failed_rounds": {},
        }
    )
    hearthfire = facts(updated, {})
    names = ", ".join(p["name"] for p in hearthfire["zones"][-1]["occupants"])
    return updated, {
        "ability_effects": {GIFT: hearthfire},
        "dm_cue": f"A hearth crackles to life around {follower.name}. Inside its warmth: {names}.",
    }


def contacts(state: CombatState, mover: CombatParticipant, origin: dict, endpoint: dict) -> list[dict]:
    if mover.is_ally or mover.is_structure or not _zones(state):
        return []
    delta = {axis: endpoint[axis] - origin[axis] for axis in AXES}
    length = math.hypot(*delta.values())
    if length == 0:
        return []
    direction = {axis: delta[axis] / length for axis in AXES}
    crossings = []
    for index, zone in enumerate(_zones(state)):
        center, radius = zone["center"], zone["radius_ft"]
        if mover.id in zone["admitted_ids"] or combat_spatial.inside(origin, center, radius):
            continue
        projection = sum((center[axis] - origin[axis]) * direction[axis] for axis in AXES) / length
        high = min(1.0, max(0.0, projection))
        if not combat_spatial.inside(_along(origin, delta, high), center, radius):
            continue
        # Keep the last exterior position so a refused mover encounters the boundary on retry.
        low = 0.0
        while low < (mid := (low + high) / 2) < high:
            if combat_spatial.inside(_along(origin, delta, mid), center, radius):
                high = mid
            else:
                low = mid
        crossings.append((high, {"zone_index": index, "edge": _along(origin, delta, low)}))
    return [contact for _, contact in sorted(crossings, key=lambda crossing: crossing[0])]


def _along(origin: dict, delta: dict, fraction: float) -> dict:
    return {axis: origin[axis] + fraction * delta[axis] for axis in AXES}


def _entry_dc(follower: CombatParticipant) -> int:
    from combat_ability_save import player_ability_dc

    return player_ability_dc(follower, "wisdom")


def freeze_source(state: CombatState, follower: CombatParticipant) -> None:
    for zone in _zones(state):
        if zone["source_id"] == follower.id:
            zone["source_save_dc"] = _entry_dc(follower)


async def settle_entry(
    session: "SessionData | None",
    state: CombatState,
    mover: CombatParticipant,
    contact: dict,
    progress: "PacketRolls | None",
) -> dict | None:
    from combat_fate_rolls import packet_save

    zone = _zones(state)[contact["zone_index"]]
    source_id = zone["source_id"]
    active_source_id = None if source_id in state.departed_player_ids else source_id
    if active_source_id is None:
        dc = zone["source_save_dc"]
    else:
        follower = state.get_participant(active_source_id)
        if follower is None:
            raise ValueError(f"Unknown Hearthfire source {source_id!r}")
        dc = _entry_dc(follower)
    receipt = {"source_id": source_id, "mover_id": mover.id, "dc": dc, "success": False}
    if zone["failed_rounds"].get(mover.id) == state.round_number:
        return {**receipt, "same_round": True, "dm_cue": f"Hearthfire still bars {mover.name}."}
    result = await packet_save(
        progress,
        session,
        mover.id,
        GIFT,
        partial(
            check_resolution_save.roll_participant_save,
            mover,
            "WIS",
            dc,
            GIFT,
            originating_participant_id=active_source_id,
            combat_state=state,
        ),
        state=state,
    )
    if result is None:
        return None
    if result.success:
        zone["admitted_ids"].append(mover.id)
        cue = f"{mover.name} pushes through Hearthfire."
    else:
        zone["failed_rounds"][mover.id] = state.round_number
        cue = f"Hearthfire stops {mover.name} at its edge."
    save_fields = result.receipt_fields(mover.id)
    del save_fields["save_type"]
    return {**receipt, **save_fields, "dm_cue": cue}


async def wrap_effects(
    session: "SessionData", state: CombatState, *, conn, mutations, queries, sink: "EventSink"
) -> dict:
    spatial = combat_spatial.require_spatial(state)
    heals = []
    for zone in _zones(state):
        roll = shared_roll("1d6", dice.roll)
        for target in _occupants(state, spatial, zone):
            if not target.is_ally or is_terminally_down(target):
                continue
            rolled = roll(maximum_healing(target.conditions))
            was_fallen = target.is_fallen
            restored = await combat_spell_heal.restore(target, rolled, conn=conn, mutations=mutations, queries=queries)
            heals.append(
                {
                    "source_id": zone["source_id"],
                    "target_id": target.id,
                    "target_name": target.name,
                    "round": state.round_number,
                    "rolled": rolled,
                    "healed": restored,
                    "hp_current": target.hp_current,
                    "hp_max": target.hp_max,
                    "rose": was_fallen and not target.is_fallen,
                }
            )
            if restored and target.type == "player":
                await sink.emit(
                    session.room,
                    E.HP_CHANGED,
                    hp_changed_payload.from_participant(target),
                    event_bus=session.event_bus,
                    destination_identities=[target.id],
                )
    return {"heals": heals} if heals else {}


def expire(state: CombatState) -> None:
    zones = [
        {**zone, "rounds_remaining": zone["rounds_remaining"] - 1}
        for zone in _zones(state)
        if zone["rounds_remaining"] > 1
    ]
    if zones:
        state.ability_records[GIFT]["zones"] = zones
    else:
        del state.ability_records[GIFT]


def save_advantage(state: CombatState, ally_id: str) -> bool:
    recipient = state.get_participant(ally_id)
    if recipient is None or not recipient.is_ally:
        return False
    spatial = combat_spatial.require_spatial(state)
    return any(p.id == ally_id for zone in _zones(state) for p in _occupants(state, spatial, zone))
