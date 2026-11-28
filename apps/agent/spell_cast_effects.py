"""Cast packets, conditions, and deferred client events."""

from livekit.agents.llm import ToolError

import combat_spell_heal
import event_types as E
import hp_changed_payload
import patron_echo_choice
import spell_item_resolution
import unbound_tools
from game_events import publish_game_event
from party_state import PartyMember
from patron_location import is_coastal_location
from patron_synergy import has_engine_synergy
from patron_synergy_combat import (
    NYTHERA_SALTWIND_CASTING,
    VALDRIS_ABSOLUTE_AUTHORITY,
    saltwind_casting_bonus,
    spell_damage_type_override,
    turn_undead_dc_bonus,
)
from patron_synergy_heal import for_cast, grant_mage_warding, mage_warding_spell
from session_data import SessionData
from spell_cast_core import CastCost, CastEffectFacts, cast_effects, echo_roll_count
from spell_cast_result import CastResult
from spell_condition_cleanse import Cleanse
from spells import Spell


async def _finish_cast(
    *,
    session: SessionData,
    spell_id: str,
    spell: Spell,
    player: dict,
    caster: PartyMember,
    target_id: str | None,
    target_ids: list[str] | None,
    conn,
    cost: CastCost,
    ward_active: bool,
    patron: str | None,
    patron_rows: list[dict],
    race: str | None,
    terrain: str | None,
    first_stay: bool,
    wrongdoing,
    patron_resonance,
    concealment_packet,
    purified,
    locked_rows,
    heal_rows,
    cleanse: Cleanse | None,
    revalidate_actor: bool,
    suppress_resonance_changed: bool,
    resonance_events_mod,
    dice_mod,
    racial_mod,
    vaelti_warning_mod,
    echo_events_mod,
    leveling_mod,
    condition_produce_mod,
    queries_mod,
    conditions_mod,
    conditions_mutations_mod,
) -> CastResult:
    """Build the cast result, condition writes, and callbacks for post-commit publication."""
    player_id = caster.player_id

    riders: dict[str, str | dict] = {}
    if damage_type := spell_damage_type_override(player, spell_id):
        riders["damage_type_override"] = damage_type
    if bonus := turn_undead_dc_bonus(player, spell_id):
        riders["turn_undead_dc_bonus"] = {
            "id": VALDRIS_ABSOLUTE_AUTHORITY,
            "name": "Absolute Authority",
            "bonus": bonus,
        }
    if session.in_combat and (spell.combat_damage or {}).get("resolution") == "attack" and first_stay:
        coastal = await is_coastal_location(session.location_id, conn=conn)
        if bonus := saltwind_casting_bonus(player, coastal=coastal):
            riders["spell_attack_bonus"] = {"id": NYTHERA_SALTWIND_CASTING, "name": "Saltwind Casting", "bonus": bonus}

    facts = CastEffectFacts(
        ward_active=ward_active,
        patron_rows=patron_rows,
        vaelti_advantage=race == "vaelti"
        and bool(racial_mod.get_racial_resonance_modifier("vaelti", "echo_save_advantage")),
        simplest_mysteries=has_engine_synergy(player, "veythar_simplest_mysteries"),
        suppress_resonance_changed=suppress_resonance_changed,
        cantrip_dice=leveling_mod.cantrip_damage_dice(player.get("level", 1))
        if spell.spell_tier == "cantrip"
        else None,
        riders=riders,
    )
    rolls = tuple(dice_mod.roll("d20").total for _ in range(echo_roll_count(cost, facts)))
    effects = cast_effects(cost, spell, facts, rolls)
    packet = effects.packet

    events: list = []
    for kind in effects.event_kinds:
        if kind == E.PLAY_SOUND:
            events.append(
                lambda: publish_game_event(
                    session.room, E.PLAY_SOUND, effects.sound_payload, event_bus=session.event_bus
                )
            )
        elif kind == E.RESONANCE_CHANGED:
            events.append(
                lambda: resonance_events_mod.publish_resonance_changed(
                    session, resonance_track=caster.resonance, caster_id=caster.player_id
                )
            )

    if cleanse is not None:
        if revalidate_actor:
            session.validate_acting_player(player_id)
        packet.update(await cleanse.land(conn=conn, queries=queries_mod))
        packet["effect"] = packet["narration_cue"]
    if wrongdoing is not None:
        packet["wrongdoing"] = wrongdoing
    if concealment_packet is not None:
        packet["concealment"] = concealment_packet
    if patron_resonance is not None:
        packet["patron_resonance"] = patron_resonance
    spell_item_resolution.defer_inventory(session, purified, packet, events)
    if spell.creates_item is not None:
        packet["created_items"] = [
            await spell_item_resolution.create_item(
                session, player_id, spell.creates_item, events, conn=conn, revalidate_actor=revalidate_actor
            )
        ]
    if target_id is not None:
        packet["target_id"] = target_id
    mastery_spent = False
    for kind in effects.event_kinds:
        if kind == E.VAELTI_ECHO_WARNING:
            events.append(lambda: vaelti_warning_mod.publish_vaelti_echo_warning(session))
        elif kind == E.HOLLOW_ECHO_RESULT:
            autonomy_tier = (
                unbound_tools.read_autonomy(player.get("unbound_autonomy"))["tier"]
                if unbound_tools.is_unbound(patron)
                else None
            )
            echo, mastery_spent = unbound_tools.veil_mastery(effects.echo_candidates[0], patron, caster, autonomy_tier)
            if mastery_spent:
                packet["hollow_echo"] = {
                    "band": echo.band,
                    "name": echo.name,
                    "effect": echo.effect,
                    "veil_mastery": True,
                }
            events.append(lambda settled=echo: echo_events_mod.publish_hollow_echo(session, settled))
    if len(effects.echo_candidates) == 2:
        if revalidate_actor:
            session.validate_acting_player(player_id)
        packet["pending_choice"] = await patron_echo_choice.create(player_id, effects.echo_candidates, conn=conn)

    # Combat applies conditions on its working participant state; OOC must write
    # them here, within the caller's transaction after resource and echo handling.
    voiced: list[str] = []
    if spell.applies_condition is not None:
        if session.in_combat:
            packet["condition_applied"] = spell.applies_condition
        else:
            try:
                voiced = await condition_produce_mod.produce_ooc_condition(
                    spell.applies_condition,
                    spell_id,
                    target_id=target_id,
                    target_ids=target_ids,
                    caster_row=player,
                    caster_id=player_id,
                    party_member_ids=session.party.member_ids,
                    companion_id=(session.companion.id if session.companion and session.companion.is_present else None),
                    conn=conn,
                    queries_mod=queries_mod,
                    conditions_mod=conditions_mod,
                    conditions_mutations_mod=conditions_mutations_mod,
                    locked_rows=locked_rows,
                    sustaining_caster_id=player_id if spell.concentration else None,
                )
            except ValueError as e:
                raise ToolError(str(e)) from e
            if voiced:
                packet["condition_applied"] = spell.applies_condition
                if target_ids is not None:
                    packet["condition_targets"] = voiced

    resonance_updates: dict[str, int] = {}
    if heal_rows is not None:
        assert spell.heal is not None
        if revalidate_actor:
            session.validate_acting_player(player_id)
        packet["healing_results"] = await combat_spell_heal.land_exploration(
            spell.heal,
            player,
            heal_rows,
            caster_id=player_id,
            synergy=for_cast(player, spell_id, terrain=terrain, first_stay=first_stay, dice_mod=dice_mod),
            packet=packet,
            conn=conn,
            dice_mod=dice_mod,
            resonance_updates=resonance_updates,
        )
        for recipient_id in resonance_updates:
            events.append(
                lambda pid=recipient_id: resonance_events_mod.publish_resonance_changed(
                    session, resonance_track=session.member_state(pid).resonance, caster_id=pid
                )
            )
        # Out of combat no WRAP push follows, so each healed recipient's own HUD needs the new HP.
        for recipient_id, hp in combat_spell_heal.hp_updates(player_id, packet).items():
            recipient = player if recipient_id == player_id else heal_rows[recipient_id]
            health = hp_changed_payload.from_player(recipient, current=hp["hp_current"])
            events.append(
                lambda pid=recipient_id, payload=health: publish_game_event(
                    session.room,
                    E.HP_CHANGED,
                    payload,
                    event_bus=session.event_bus,
                    destination_identities=[pid],
                )
            )

    if not session.in_combat and mage_warding_spell(spell):
        recipients = voiced if spell.applies_condition is not None else [target_id or player_id]
        recipient_ids = [pid for pid in recipients if pid in session.party.member_ids]
        assert locked_rows is not None
        if ward := await grant_mage_warding(player, recipient_ids, rows=locked_rows, conn=conn):
            packet["mage_warding"] = ward
            for result in ward["recipients"]:
                pid = result["recipient_id"]
                health = hp_changed_payload.from_player(locked_rows[pid], temporary=result["temp_hp"])
                events.append(
                    lambda pid=pid, payload=health: publish_game_event(
                        session.room, E.HP_CHANGED, payload, event_bus=session.event_bus, destination_identities=[pid]
                    )
                )

    return CastResult(
        packet=packet,
        new_resonance=cost.new_resonance,
        concentration_update=cost.concentration,
        generated=cost.generated,
        events=events,
        unbound_veil_mastery_spent=mastery_spent,
        terrain=terrain,
        first_stay=first_stay,
        resonance_updates=resonance_updates,
    )
