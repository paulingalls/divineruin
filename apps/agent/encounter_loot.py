"""Pure loot & currency overlay for the 5-role encounter system (M4.7, story-002).

Loot generation combines authored drops, encounter role and the party's best skill tiers.
Currency uses the enemy's category, tier and role. Both are pure and use the caller's RNG;
enemy_pockets rolls items at entry and combat_rewards rolls currency at victory.

The Loot Modifier Table and Currency Drop Rules in
docs/game_mechanics/game_mechanics_encounter_roles.md define the role modifiers.
Minions carry no coin (D79).

Honest scope notes:
- The Boss "bonus item from a context loot pool" is authored per-encounter location/quest
  content, not a creature-table drop — out of scope here. generate_loot scales the creature's
  own table; the context-pool item is a future content concern.
- Named currency is "set per creature" (bespoke) in the spec; with no per-creature authored
  currency yet, Named resolves to the category base (identity), same as Standard. When bespoke
  Named currency content lands it overrides at the content layer, not here.
"""

import math
import random
from collections.abc import Mapping

from dice import roll
from encounter_roles import EncounterRole
from rules_engine import SKILL_TIER_ORDER, SkillTier

# Enemy creature categories (catalog-derived runtime `category`). The currency-bearing
# ones roll coin per the Currency Drop Rules; the rest carry none ("animals don't carry coin").
_CURRENCY_CATEGORIES = frozenset({"humanoid", "hollow_rend", "hollow_wrack", "undead"})
_NO_CURRENCY_CATEGORIES = frozenset({"beast", "hollow_drift", "construct", "elemental", "named"})
_VALID_CATEGORIES = _CURRENCY_CATEGORIES | _NO_CURRENCY_CATEGORIES

_VALID_ROLES = frozenset(r.value for r in EncounterRole)

# Boss guaranteed currency bonus by encounter tier (silver), L152-159. Added on top of 2x base.
_BOSS_CURRENCY_BONUS = {1: 5, 2: 15, 3: 40, 4: 100}

# Multi-PC party reward bonus (M18 story-003, customer decision). A party splits the enemy haul,
# but a multiplier on the total rewards grouping so the party's take exceeds a solo's single roll
# without letting a full party farm N x per fight. 0.5 -> a 2-PC party earns 1.5x the base
# (0.75x each). Solo (N=1) resolves to 1.0x — byte-identical to pre-M18.
PARTY_REWARD_BONUS = 0.5


def party_reward_multiplier(party_size: int) -> float:
    """The shared party-reward multiplier for ``party_size`` members: ``1 + BONUS*(N-1)``.

    Applied to the TOTAL before the even split, so the party's summed reward is a diminishing-return
    bonus over a solo haul. Governs BOTH the enemy silver and the encounter XP (decision
    91967897c88c) — the two rewards a party splits — so grouping never pays differently for coin
    than it does for progression. N=1 is exactly 1.0 (no float drift), keeping a solo party
    identical to the pre-M18 single-roll path. Fails loud on an empty party — a zero/negative size
    is a caller error, not a silent nerf."""
    if party_size < 1:
        raise ValueError(f"party_size must be >= 1, got {party_size}")
    return 1.0 + PARTY_REWARD_BONUS * (party_size - 1)


def _validate_category(category: str) -> None:
    if category not in _VALID_CATEGORIES:
        raise ValueError(f"Unknown creature category {category!r}; valid categories are {sorted(_VALID_CATEGORIES)}")


def _validate_role(role: str) -> None:
    if role not in _VALID_ROLES:
        raise ValueError(f"Unknown encounter role {role!r}; valid roles are {sorted(_VALID_ROLES)}")


def _base_currency(category: str, tier: int, rng: random.Random) -> int:
    """The category's pre-role base currency roll in silver (Currency Drop Rules, L142-150).

    Humanoids always carry coin; Hollow-Rend+ (15%) and Undead (25%) sometimes do; beasts,
    drifts, constructs and named carry none. The chance gate is rolled first, then the dice, so
    the RNG consumption is deterministic for a given seed."""
    if category == "humanoid":
        return tier * roll("1d6", rng=rng).total
    if category in ("hollow_rend", "hollow_wrack"):
        if rng.random() < 0.15:
            return tier * roll("2d6", rng=rng).total
        return 0
    if category == "undead":
        if rng.random() < 0.25:
            return tier * roll("1d4", rng=rng).total
        return 0
    return 0


def calculate_currency_drop(category: str, tier: int, role: str, rng: random.Random) -> int:
    """Silver dropped by one defeated enemy: the category base roll modified by encounter role.

    Minions drop nothing (D79). No-currency categories drop nothing regardless of role (a beast
    Boss still carries no coin). Otherwise: Standard/Named = base, Elite = ceil(1.5x base), Boss =
    2x base + the guaranteed tier bonus (so a Boss always yields its bonus even when the base roll
    or its chance gate came up empty). Pure: all randomness flows through ``rng``."""
    _validate_category(category)
    _validate_role(role)

    if role == EncounterRole.MINION:
        return 0  # D79: Minions drop no currency.
    if category not in _CURRENCY_CATEGORIES:
        return 0  # Beasts, drifts, constructs, named: no coin (boss bonus included).

    base = _base_currency(category, tier, rng)
    if role == EncounterRole.ELITE:
        return math.ceil(base * 1.5)
    if role == EncounterRole.BOSS:
        return base * 2 + _BOSS_CURRENCY_BONUS[tier]
    return base  # Standard, Named.


def _role_drop_chance(chance: float, role: str) -> float:
    """Apply the role drop-chance modifier (Loot Modifier Table, L130-136).

    Minion x0.5 (floor 5%), Elite +25% (cap 100%), Boss guaranteed (100%),
    Standard/Named as written."""
    if role == EncounterRole.MINION:
        return max(0.05, chance * 0.5)
    if role == EncounterRole.ELITE:
        return min(1.0, chance + 0.25)
    if role == EncounterRole.BOSS:
        return 1.0
    return chance  # Standard, Named.


def _role_quantity(quantity: int, role: str) -> int:
    """Apply the role quantity modifier (Loot Modifier Table, L130-136).

    Minion -1 per entry (floor 1), Elite +1 per entry, Boss +50% (round up),
    Standard/Named as written."""
    if role == EncounterRole.MINION:
        return max(1, quantity - 1)
    if role == EncounterRole.ELITE:
        return quantity + 1
    if role == EncounterRole.BOSS:
        return math.ceil(quantity * 1.5)
    return quantity  # Standard, Named.


def generate_loot(loot_table: dict, role: str, party_tiers: Mapping[str, SkillTier], rng: random.Random) -> list[dict]:
    """Roll an enemy's carried items from its loot table, scaled by encounter role.

    Every authored requirement must meet the party's best tier per skill before any roll.
    Authored chance >= 1 skips the chance roll; quantity dice still roll before role scaling.
    Other chances use the role modifier. Returns drops with any authored stolen mark in table order without
    mutating the input. Unknown skills or tiers fail loudly."""
    _validate_role(role)
    drops: list[dict] = []
    for entry in loot_table.get("drops", []):
        if not all(
            SKILL_TIER_ORDER.index(party_tiers[requirement["skill"]]) >= SKILL_TIER_ORDER.index(requirement["tier"])
            for requirement in entry.get("requires", [])
        ):
            continue
        chance = _role_drop_chance(entry["chance"], role)
        if entry["chance"] >= 1 or rng.random() < chance:
            authored = entry["quantity"]
            quantity = roll(authored, rng=rng).total if isinstance(authored, str) else int(authored)
            drop = {"item_id": entry["item_id"], "quantity": _role_quantity(quantity, role)}
            if "stolen_from" in entry:
                drop["stolen_from"] = entry["stolen_from"]
            drops.append(drop)
    return drops
