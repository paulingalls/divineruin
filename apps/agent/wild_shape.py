"""Wild Shape catalog, eligibility and transformation shared by both activations."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, NamedTuple, TypedDict, cast

from livekit.agents.llm import ToolError

import ability_persistence
import patron_synergy
import temp_hp
from ability_participant_registry import AbilityRuntime
from condition_sources import DeliveryRefused
from creature_catalog import query_creature_by_id
from creature_combat import translate_creature
from creature_loot_catalog import loot_ids
from resource_costs import gate_pool
from wild_shape_profile import PRIMAL_SPELL, WildShapeProfile
from wild_shape_registration import DISMISS_ACTION as DISMISS_ACTION
from wild_shape_registration import DRUID_ABILITY as DRUID_ABILITY
from wild_shape_registration import KEY, spell_profile
from world_regions import region_ids

if TYPE_CHECKING:
    import asyncpg

    from abilities import Ability
    from combat_participant import CombatParticipant
    from declarations import Declaration
    from spells import Spell


END_KEY = "wild_shape_ended"


class WildShapeState(TypedDict):
    form_id: str
    name: str
    hp_current: int
    hp_max: int
    original_ac: int
    original_action_pool: list[dict]
    original_deferred_effects: list[dict]


class PreparedForm(NamedTuple):
    name: str
    hp: int
    ac: int
    attacks: list[dict]
    deferred_effects: list[dict]


def active_form(actor: CombatParticipant) -> WildShapeState | None:
    return cast(WildShapeState | None, actor.ability_states.get(KEY))


def validate_state(form: dict) -> None:
    for field in ("form_id", "name"):
        if not isinstance(form[field], str) or not form[field]:
            raise ValueError(f"{field} must be a nonempty string")
    for field in ("hp_current", "hp_max", "original_ac"):
        if type(form[field]) is not int:
            raise ValueError(f"{field} must be an integer")
    if not 0 < form["hp_current"] <= form["hp_max"]:
        raise ValueError("expected 0 < hp_current <= hp_max")
    for field in ("original_action_pool", "original_deferred_effects"):
        if not isinstance(form[field], list) or any(not isinstance(row, dict) for row in form[field]):
            raise ValueError(f"{field} must be an array of objects")


def require_casting(actor: CombatParticipant, spell: Spell) -> None:
    if active_form(actor) is None:
        return
    if actor.level < 10:
        raise DeliveryRefused("Wild Shape prevents casting spells until level 10.")
    if actor.level < 20 and spell.spell_tier != "cantrip":
        raise DeliveryRefused("Wild Shape allows only cantrips until level 20.")


def require_dismissal(actor: CombatParticipant) -> WildShapeState:
    if actor.type != "player" or (form := active_form(actor)) is None:
        raise DeliveryRefused("Only a player in Wild Shape can dismiss it.")
    return form


def dismiss(actor: CombatParticipant) -> dict:
    form = require_dismissal(actor)
    _restore(actor, form)
    return {END_KEY: [{"actor_id": actor.id, "form_id": form["form_id"], "reason": "dismissed"}]}


def _restore(actor: CombatParticipant, form: WildShapeState) -> None:
    actor.ac = form["original_ac"]
    actor.action_pool = form["original_action_pool"]
    actor.deferred_effects = form["original_deferred_effects"]
    del actor.ability_states[KEY]


def land_damage(actor: CombatParticipant, impact: temp_hp.Damage) -> dict:
    if not impact.beast_absorbed:
        return {}
    form = require_dismissal(actor)
    form["hp_current"] = impact.beast
    if impact.beast:
        return {}
    _restore(actor, form)
    return {
        END_KEY: [
            {
                "actor_id": actor.id,
                "form_id": form["form_id"],
                "reason": "beast_hp_depleted",
                "carryover_damage": impact.carryover,
            }
        ]
    }


def activation_refusal(in_combat: bool) -> str:
    if in_combat:
        return "Use declare_phase with a Wild Shape form id and empty targets."
    return "Wild Shape is combat-only."


def druid_profile() -> WildShapeProfile:
    from spells import get_spell

    return spell_profile(get_spell(PRIMAL_SPELL))


def require_selection(actor: CombatParticipant, decl: Declaration, profile: WildShapeProfile, *, level: int) -> str:
    if active_form(actor) is not None:
        raise ValueError(f"{actor.name} is already in a Wild Shape form.")
    if decl.target_id is not None or decl.target_ids:
        raise ValueError("Wild Shape affects only the caster. Leave targets empty.")
    for form in profile["forms"]:
        if form["creature_id"] == decl.argument_type:
            if level < form["min_level"]:
                raise ValueError(f"Wild Shape form {decl.argument_type} requires level {form['min_level']}.")
            return form["creature_id"]
    options = ", ".join(f"{form['creature_id']} (level {form['min_level']})" for form in profile["forms"])
    raise ValueError(f"Choose a Wild Shape form id. Got {decl.argument_type!r}. Forms are {options}.")


def gate(
    actor: CombatParticipant,
    decl: Declaration,
    player: dict,
    profile: WildShapeProfile,
    *,
    stamina_cost: int,
    focus_cost: int = 0,
) -> tuple[str, int | None, int | None]:
    try:
        form_id = require_selection(actor, decl, profile, level=player["level"])
    except ValueError as e:
        raise ToolError(str(e)) from e
    focus = gate_pool(player, "focus", focus_cost, label="Wild Shape")
    stamina = gate_pool(player, "stamina", stamina_cost, label="Wild Shape")
    return form_id, focus, stamina


async def prepare_form(form_id: str, conn: asyncpg.Connection) -> PreparedForm:
    beast = await query_creature_by_id(form_id, conn=conn)
    ctx = f"Wild Shape creature {form_id!r}"
    if beast.get("category") != "beast":
        raise ValueError(f"{ctx} must be a beast")
    translated = translate_creature(
        beast,
        encounter_id="wild_shape",
        enemy_id=form_id,
        role="standard",
        loot_ids=loot_ids(),
        regions_allowed=region_ids(),
    )
    return PreparedForm(
        translated["name"],
        translated["hp"],
        translated["ac"],
        translated["action_pool"][: len(beast["attacks"])],
        [effect for effect in translated["deferred_effects"] if effect["group"] == "attacks"],
    )


async def transform(
    actor: CombatParticipant,
    form_id: str,
    beast: PreparedForm,
    *,
    player: dict,
    focus: int | None,
    stamina: int | None,
    conn: asyncpg.Connection,
) -> dict:
    name, hp, ac, attacks, deferred_effects = beast
    await ability_persistence.update_player_resources(actor.id, focus=focus, stamina=stamina, conn=conn)
    actor.ability_states[KEY] = {
        "form_id": form_id,
        "name": name,
        "hp_current": hp,
        "hp_max": hp,
        "original_ac": actor.ac,
        "original_action_pool": actor.action_pool,
        "original_deferred_effects": actor.deferred_effects,
    }
    actor.ac = ac
    actor.action_pool = attacks
    actor.deferred_effects = deferred_effects
    receipt = {"wild_shape": {"form_id": form_id, "name": name, "hp_current": hp, "hp_max": hp}}
    if bonus := patron_synergy.wild_shape_bonus(player):
        before, after = await temp_hp.grant(actor.id, player, 5, participant=actor, conn=conn)
        receipt["wild_shape_synergy"] = {**bonus, "temp_hp": after, "granted": after - before}
    return receipt


def combat_end_facts(participants: Sequence[CombatParticipant], prior: Mapping) -> dict:
    ended = [
        *prior.get(END_KEY, ()),
        *(
            {"actor_id": participant.id, "form_id": form["form_id"], "reason": "combat_ended"}
            for participant in participants
            if (form := active_form(participant)) is not None
        ),
    ]
    return {END_KEY: ended} if ended else {}


def damage_pool(actor: CombatParticipant) -> int:
    form = active_form(actor) if actor.type == "player" else None
    return form["hp_current"] if form is not None else 0


def roster_facts(actor: CombatParticipant) -> dict:
    if (form := active_form(actor)) is None:
        return {}
    return {KEY: {field: form[field] for field in ("form_id", "name", "hp_current", "hp_max")}}


def ui_facts(actor: CombatParticipant) -> dict:
    if (form := active_form(actor)) is None:
        return {}
    return {
        "wildShape": {
            "formId": form["form_id"],
            "name": form["name"],
            "hpCurrent": form["hp_current"],
            "hpMax": form["hp_max"],
        }
    }


def hot_line(actor: CombatParticipant) -> str:
    if (form := active_form(actor)) is None:
        return ""
    return f"; {form['name']} {form['hp_current']}/{form['hp_max']}"


def normalize_declaration(actor: CombatParticipant, decl: dict) -> dict:
    if decl.get("type") == "attack" and decl.get("action") == "" and "healing_item" not in decl:
        return {**decl, "action": actor.action_pool[0]["name"]}
    return decl


def settlement_facts(packets: Sequence[dict]) -> dict:
    dismissed = [fact for packet in packets for fact in packet.get(END_KEY, ()) if fact["reason"] == "dismissed"]
    return {END_KEY: dismissed} if dismissed else {}


def _require_declaration_selection(actor: CombatParticipant, declaration: Declaration, spell: Spell | None) -> None:
    profile = druid_profile() if spell is None else spell_profile(spell)
    require_selection(actor, declaration, profile, level=actor.level)


def _gate_action(
    actor: CombatParticipant, declaration: Declaration, player: dict, action: Ability | Spell
) -> tuple[str, int | None, int | None]:
    from spells import Spell

    if isinstance(action, Spell):
        profile = spell_profile(action)
        return gate(actor, declaration, player, profile, stamina_cost=profile["stamina_cost"])
    return gate(
        actor, declaration, player, druid_profile(), focus_cost=action.cost.focus, stamina_cost=action.cost.stamina
    )


async def _transform_prepared(
    actor: CombatParticipant,
    selection: str,
    prepared: object,
    player: dict,
    focus: int | None,
    stamina: int | None,
    conn: asyncpg.Connection,
) -> dict:
    return await transform(
        actor, selection, cast(PreparedForm, prepared), player=player, focus=focus, stamina=stamina, conn=conn
    )


RUNTIME_HOOKS = AbilityRuntime(
    require_selection=_require_declaration_selection,
    gate=_gate_action,
    prepare=prepare_form,
    transform=_transform_prepared,
    require_casting=require_casting,
    activation_refusal=activation_refusal,
    require_dismissal=require_dismissal,
    validate=validate_state,
    damage_pool=damage_pool,
    land_damage=land_damage,
    roster=roster_facts,
    ui=ui_facts,
    hot_line=hot_line,
    normalize_declaration=normalize_declaration,
    dismiss=dismiss,
    settlement_facts=settlement_facts,
    end_facts=combat_end_facts,
)
