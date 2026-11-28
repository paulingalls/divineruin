"""Deterministic admission and spend decisions for Zhael's roll offers."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal, TypeGuard

FATE = "zhael_fates_thread"
LUCKY = "zhael_lucky"
TWICE_WOVEN = "zhael_twice_woven"
ROLL_ABILITIES = (FATE, LUCKY)
# LiveKit folds a nullable multi-value Literal into an enum containing null, which strict schemas reject.
Keep = Literal["original"] | Literal["reroll"]


@dataclass(frozen=True)
class Candidates:
    fate: tuple[str, ...] = ()
    lucky: tuple[str, ...] = ()

    def choices(self, roller_id: str, die: int | None = None) -> dict[str, tuple[str, ...]]:
        abilities = {}
        if self.fate:
            abilities[FATE] = self.fate
        if roller_id in self.lucky and (die is None or die in (1, 20)):
            abilities[LUCKY] = (roller_id,)
        return abilities


@dataclass(frozen=True)
class OfferFacts:
    id: str
    abilities: Mapping[str, tuple[str, ...]]
    accepted_by: str | None
    has_reroll: bool
    has_flip: bool


@dataclass(frozen=True)
class Choice:
    action: Literal["reroll", "keep", "lucky"]
    keep: Keep | None = None


@dataclass(frozen=True)
class RerollSpend:
    count: int
    usage: dict


def offer_refusal(live_offer_id: str | None, offer_id: str | None) -> str | None:
    if not offer_id or offer_id != live_offer_id:
        return "Supply the current Fate's Thread offer_id."
    return None


def admit_choice(
    offer: OfferFacts, actor: str, present_members: Collection[str], ability_id: str, keep: str | None
) -> Choice | str:
    if offer.accepted_by is not None and (
        offer.has_flip or ability_id == LUCKY or actor != offer.accepted_by or keep is None
    ):
        return f"This roll offer was taken by {offer.accepted_by}."
    if actor not in offer.abilities.get(ability_id, ()) or actor not in present_members:
        return "This player is ineligible for that Fate's Thread offer choice."
    if ability_id == LUCKY:
        if keep is not None:
            return "Lucky resolves immediately and does not take keep."
        return Choice("lucky")
    if keep is None:
        return Choice("reroll")
    if keep not in ("original", "reroll"):
        return "Keep must be original or reroll."
    if keep == "reroll" and not offer.has_reroll:
        return "Fate's Thread has not rolled a second die."
    return Choice("keep", keep)


def follows_zhael(player: dict | None) -> TypeGuard[dict]:
    return player is not None and (player.get("divine_favor") or {}).get("patron") == "zhael"


def uses_spent(player: dict) -> int:
    namespace = player.get("patron_gifts", {})
    if not isinstance(namespace, dict):
        raise ValueError("Malformed patron_gifts")
    state = namespace.get(FATE, {"uses_spent": 0})
    if isinstance(state, dict):
        if state.keys() == {"spent"} and type(state["spent"]) is bool:
            return int(state["spent"])
        if state.keys() == {"uses_spent"}:
            count = state["uses_spent"]
            if type(count) is int and 0 <= count <= 2:
                return count
    raise ValueError(f"Malformed patron ability state: {FATE}")


def usage(count: int, *, twice_woven: bool) -> dict:
    limit = 2 if twice_woven else 1
    return {
        "remaining_uses": max(0, limit - count),
        "use_limit": limit,
        "clause_id": TWICE_WOVEN if twice_woven else None,
    }


def _gift_active(gift: dict) -> bool:
    return gift["status"] == "active" and gift.get("resolution") == "engine"


def availability(player: dict, gift: dict, *, twice_woven: bool) -> dict:
    uses = usage(uses_spent(player), twice_woven=twice_woven)
    spent = uses["remaining_uses"] == 0
    return {**uses, "available": _gift_active(gift) and not spent, "spent": spent}


def admit_reroll(player: dict | None, gift: dict, *, twice_woven: bool) -> RerollSpend | str:
    unavailable = "Fate's Thread is unavailable or spent."
    if not follows_zhael(player):
        return unavailable
    count = uses_spent(player)
    if not _gift_active(gift) or usage(count, twice_woven=twice_woven)["remaining_uses"] == 0:
        return unavailable
    return RerollSpend(count + 1, usage(count + 1, twice_woven=twice_woven))
