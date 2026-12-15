"""Direct spell healing for working combat snapshots and locked exploration rows."""

from __future__ import annotations

from typing import TYPE_CHECKING, NotRequired, TypedDict

import ability_roll_registry
import combat_hollow_resonance
import db_mutations
import db_mutations_resonance
import db_queries
import dice
import patron_passives
from combat_down import is_terminally_down, revive
from combat_enemy_active import heal, healed_hp
from combat_structures import line_blocker
from conditions import apply_condition
from healing_dice import maximum_healing, shared_roll
from patron_synergy_heal import INSPIRE_HEAL, for_cast
from rules_engine import attribute_modifier
from spells import normalize_target_list

if TYPE_CHECKING:
    from abilities import Ability
    from combat_spell_profile import HealProfile
    from declarations import Declaration
    from patron_synergy_heal import HealComponent, HealSynergy
    from session_data import CombatParticipant, CombatState
    from spell_cast_result import CastResult
    from spells import Spell


class HpChange(TypedDict):
    healed: int
    hp_current: int
    hp_max: int


class HealDie(TypedDict):
    id: str
    dice: str


class HealingResult(HpChange):
    target_id: str
    rolled: int
    modifier: int
    synergy_components: NotRequired[list[HealComponent] | list[HealDie]]


class GiftReceipt(HpChange):
    id: str
    name: str
    target_ids: list[str]


def _explicit_targets(
    source: Spell | Ability, profile: HealProfile, caster_id: str, target_id: str | None, target_ids: list[str] | None
) -> list[str]:
    if profile["recipients"] == "all_allies":
        if target_id is not None or target_ids is not None:
            raise ValueError(f"{source.name} selects its allies automatically")
        return []
    if target_ids is not None:
        if profile["recipients"] == "single":
            raise ValueError(f"{source.name} heals one recipient; use a single target")
        return normalize_target_list(source, target_id, target_ids)
    return [target_id if target_id is not None else caster_id]


def combat_recipients(
    state: CombatState, caster: CombatParticipant, declaration: Declaration, spell: Spell, profile: HealProfile
) -> list[CombatParticipant]:
    if profile.get("out_of_combat_only"):
        raise ValueError(f"{spell.name} can only be cast outside combat")
    targets = _explicit_targets(spell, profile, caster.id, declaration.target_id, declaration.target_ids)
    if profile["recipients"] == "all_allies":
        return [
            p
            for p in state.participants
            if p.is_ally and not is_terminally_down(p) and line_blocker(state, caster.id, p.id) is None
        ]
    return [combat_ally(state, tid, spell.name) for tid in targets]


def combat_ally(state: CombatState, target_id: str, source_name: str) -> CombatParticipant:
    target = state.get_participant(target_id)
    if target is None or not target.is_ally:
        raise ValueError(f"{source_name} requires an ally in the fight: {target_id}")
    if is_terminally_down(target):
        raise ValueError(f"{source_name} cannot heal a dead ally: {target_id}")
    return target


def exploration_recipients(
    source: Spell | Ability,
    profile: HealProfile,
    caster_id: str,
    caster: dict,
    target_id: str | None,
    target_ids: list[str] | None,
    locked_rows: dict[str, dict],
) -> dict[str, dict]:
    targets = _explicit_targets(source, profile, caster_id, target_id, target_ids)
    location = caster["location_id"]
    present = {pid: row for pid, row in locked_rows.items() if row["location_id"] == location}
    if profile["recipients"] == "all_allies":
        return present
    for tid in targets:
        if tid not in present:
            raise ValueError(f"{source.name} requires a present party player: {tid}")
    return {tid: present[tid] for tid in targets}


def _healing_modifier(profile: HealProfile, attributes: dict[str, int]) -> int:
    attribute = profile.get("attribute")
    return attribute_modifier(attributes.get(attribute, 10)) if attribute is not None else 0


def _receipt(
    target_id: str, before: int, hp: int, maximum: int, rolled: int, modifier: int, components: list[HealComponent]
) -> HealingResult:
    result: HealingResult = {
        "target_id": target_id,
        "rolled": rolled,
        "modifier": modifier,
        "healed": max(0, hp - before),
        "hp_current": hp,
        "hp_max": maximum,
    }
    if components:
        result["synergy_components"] = components
    return result


async def restore(
    target: CombatParticipant, amount: int, *, conn, mutations=db_mutations, queries=db_queries, heals: int = 1
) -> int:
    if amount > 0 and target.hp_current < target.hp_max and target.type == "player":
        player = await queries.get_player(target.id, conn=conn)
        if player is None:
            raise ValueError(f"Missing authoritative player {target.id!r}")
        roll_facts = await ability_roll_registry.player_roll_facts(player, conn=conn)
        amount += ability_roll_registry.healing_bonus(roll_facts, heals)
    restored = heal(target, amount)
    if target.is_fallen and restored > 0:
        revive(target, target.hp_current)
    if restored and target.type == "player":
        await mutations.update_player_hp(target.id, target.hp_current, conn=conn)
    return restored


def _gift_receipt(
    caster_id: str, caster_row: dict, current: int, maximum: int, results: list[HealingResult]
) -> GiftReceipt | None:
    targets = list(dict.fromkeys(r["target_id"] for r in results if r["healed"] > 0 and r["target_id"] != caster_id))
    if not targets or current >= maximum or (gift := patron_passives.dawns_resilience(caster_row)) is None:
        return None
    hp = healed_hp(current, maximum, 2 * len(targets))
    return {
        "id": gift["id"],
        "name": gift["name"],
        "target_ids": targets,
        "healed": hp - current,
        "hp_current": hp,
        "hp_max": maximum,
    }


def inspire_receipt(packet: dict, profile: HealProfile, results: list[HealingResult]) -> None:
    for result in results:
        result["synergy_components"] = [{"id": INSPIRE_HEAL, "dice": profile["dice"]}]
    packet["healing_results"] = results
    packet["effect"] = "Inspire heals with the bard's Inspire die."
    packet["narration_cue"] = "Orenthel's warmth rides the bard's voice and eases the wound."


def hp_updates(caster_id: str, packet: dict) -> dict[str, HpChange]:
    updates = {r["target_id"]: r for r in packet["healing_results"] if r["healed"] > 0}
    if gift := packet.get("gift_triggered"):
        updates[caster_id] = gift
    return updates


async def land(
    profile: HealProfile,
    caster: CombatParticipant,
    recipients: list[CombatParticipant],
    *,
    caster_row: dict,
    synergy: HealSynergy | None,
    packet: dict,
    conn,
    resonance_updates: dict[str, int] | None = None,
) -> list[HealingResult]:
    roll = shared_roll(profile["dice"], dice.roll)
    modifier = _healing_modifier(profile, caster.attributes)
    results = []
    for target in recipients:
        maximized = maximum_healing(target.conditions)
        rolled = roll(maximized)
        base_heal = rolled + modifier
        before = target.hp_current
        components = synergy(target.id, before, base_heal, maximized) if synergy is not None else []
        await restore(target, base_heal + sum(c["bonus"] for c in components if "bonus" in c), conn=conn)
        if rounds := profile.get("regeneration_rounds"):
            target.conditions = apply_condition(target.conditions, "regenerating", source=caster.id)
            for condition in target.conditions:
                if condition["type"] == "regenerating":
                    condition["ticks_remaining"] = rounds
        landed = await _land_components(
            target.id,
            components,
            player_recipient=target.type == "player",
            resonance_updates=resonance_updates,
            conn=conn,
        )
        results.append(_receipt(target.id, before, target.hp_current, target.hp_max, rolled, modifier, landed))
    gift = _gift_receipt(caster.id, caster_row, caster.hp_current, caster.hp_max, results)
    if gift is not None:
        await restore(caster, gift["healed"], conn=conn)
        packet["gift_triggered"] = gift
    return results


async def land_combat_cast(
    state: CombatState,
    spell: Spell,
    profile: HealProfile,
    caster: CombatParticipant,
    recipients: list[CombatParticipant],
    *,
    caster_row: dict,
    result: CastResult,
    conn,
) -> None:
    resonance_updates: dict[str, int] = {}
    result.packet["healing_results"] = await land(
        profile,
        caster,
        recipients,
        caster_row=caster_row,
        synergy=for_cast(
            caster_row,
            spell.id,
            terrain=result.terrain,
            first_stay=result.first_stay,
            facts=state.encounter_facts,
            round_number=state.round_number,
        ),
        packet=result.packet,
        conn=conn,
        resonance_updates=resonance_updates,
    )
    for pid, total in resonance_updates.items():
        combat_hollow_resonance.stage_total(state, pid, total)


async def _land_components(
    player_id: str,
    components: list[HealComponent],
    *,
    player_recipient: bool,
    resonance_updates: dict[str, int] | None,
    conn,
) -> list[HealComponent]:
    landed: list[HealComponent] = []
    for component in components:
        if "bonus" in component:
            landed.append(component)
        elif player_recipient:
            if resonance_updates is None:
                raise RuntimeError("Cleansing Touch requires staged Resonance totals")
            removed, total = await db_mutations_resonance.remove_player_resonance(
                player_id, component["resonance_removed"], conn=conn
            )
            if removed:
                resonance_updates[player_id] = total
                landed.append({"id": component["id"], "resonance_removed": removed})
    return landed


async def land_exploration(
    profile: HealProfile,
    caster: dict,
    recipients: dict[str, dict],
    *,
    caster_id: str,
    synergy: HealSynergy | None,
    packet: dict,
    conn,
    dice_mod,
    resonance_updates: dict[str, int] | None = None,
) -> list[HealingResult]:
    roll = shared_roll(profile["dice"], dice_mod.roll)
    modifier = _healing_modifier(profile, caster.get("attributes", {}))
    caster_current = caster["hp"]["current"]
    results = []
    for pid, row in recipients.items():
        current = row["hp"]["current"]
        maximum = patron_passives.effective_hp(row)["max"]
        maximized = maximum_healing(row.get("conditions") or [])
        rolled = roll(maximized)
        base_heal = rolled + modifier
        components = synergy(pid, current, base_heal, maximized) if synergy is not None else []
        ticks = profile.get("regeneration_rounds", 0)
        initial = base_heal + sum(c["bonus"] for c in components if "bonus" in c)
        amount = initial + ticks
        if amount > 0 and current < maximum:
            roll_facts = await ability_roll_registry.player_roll_facts(row, conn=conn)
            amount += ability_roll_registry.healing_bonus(roll_facts, ticks + int(initial > 0))
        hp = healed_hp(current, maximum, amount)
        if hp != current:
            await db_mutations.update_player_hp(pid, hp, conn=conn)
        landed = await _land_components(
            pid, components, player_recipient=True, resonance_updates=resonance_updates, conn=conn
        )
        results.append(_receipt(pid, current, hp, maximum, rolled, modifier, landed))
        if pid == caster_id:
            caster_current = hp
    gift = _gift_receipt(caster_id, caster, caster_current, patron_passives.effective_hp(caster)["max"], results)
    if gift is not None:
        await db_mutations.update_player_hp(caster_id, gift["hp_current"], conn=conn)
        packet["gift_triggered"] = gift
    return results
