"""Eligibility and durable spends for Kismet's held-roll choices."""

import json
from typing import TYPE_CHECKING

from livekit.agents.llm import ToolError

import db
import db_queries
from _gods_content import engine_implementations, load_gods
from kismet_fate_core import FATE as FATE
from kismet_fate_core import LUCKY as LUCKY
from kismet_fate_core import ROLL_ABILITIES as ROLL_ABILITIES
from kismet_fate_core import TWICE_WOVEN as TWICE_WOVEN
from kismet_fate_core import Candidates, OfferFacts, admit_choice, admit_reroll, follows_kismet, offer_refusal
from kismet_fate_core import availability as core_availability
from kismet_fate_core import uses_spent as uses_spent
from patron_ability_tools import blocking_reason, spend, spent_state
from patron_favor import get_patron_tier
from patron_synergy import has_engine_synergy
from roll_interventions import Keep, settle

if TYPE_CHECKING:
    from roll_interventions import FateOffer
    from session_data import SessionData


def _lucky_ready(player: dict, ability: dict) -> bool:
    favor = player.get("divine_favor") or {}
    return (
        ability["id"] == LUCKY
        and favor.get("patron") == "kismet"
        and blocking_reason(ability, get_patron_tier(favor), "Acknowledged", spent_state(player, LUCKY)["spent"])
        is None
    )


def availability(player: dict, gift: dict) -> dict:
    return core_availability(player, gift, twice_woven=has_engine_synergy(player, TWICE_WOVEN))


async def candidates(
    session: SessionData, *, queries=db_queries, conn=None, roller: tuple[str, dict] | None = None
) -> Candidates:
    if not session.fate_lock.locked():
        return Candidates()
    if FATE not in engine_implementations():
        return Candidates()
    patron = next(god for god in load_gods() if god["god_id"] == "kismet")
    lucky = patron["layer_3_tier_abilities"]["acknowledged"]
    fate_followers = []
    lucky_followers = []
    for player_id in session.present_member_ids:
        if roller is not None and player_id == roller[0]:
            player = roller[1]
        else:
            player = await (queries.get_player(player_id) if conn is None else queries.get_player(player_id, conn=conn))
        if follows_kismet(player):
            if availability(player, patron["layer_1_gift"])["available"]:
                fate_followers.append(player_id)
            if _lucky_ready(player, lucky):
                lucky_followers.append(player_id)
    return Candidates(tuple(fate_followers), tuple(lucky_followers))


async def activate(session: SessionData, ability_id: str, offer_id: str | None, keep: Keep | None) -> str | tuple:
    offer = session.fate_offer
    facts = (
        OfferFacts(
            offer.id, offer.abilities, offer.accepted_by, offer.rerolled is not None, offer.accepted_flip is not None
        )
        if offer is not None
        else None
    )
    if reason := offer_refusal(facts.id if facts is not None else None, offer_id):
        raise ToolError(reason)
    assert offer is not None and facts is not None
    try:
        actor = (
            session.acting_player_id
            if session.multiplayer_owner is None
            else session.require_reaction_actor().player_id
        )
    except (RuntimeError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    choice = admit_choice(facts, actor, session.present_member_ids, ability_id, keep)
    if isinstance(choice, str):
        raise ToolError(choice)
    if choice.action == "lucky":
        return await _activate_lucky(session, actor, offer)
    if choice.action == "keep":
        assert choice.keep is not None
        return (await settle(session, choice.keep)).tool_result()

    from patron_gift_tools import write_state

    async with db.transaction() as conn:
        player = await db_queries.get_player(actor, conn=conn, for_update=True)
        twice_woven = follows_kismet(player) and has_engine_synergy(player, TWICE_WOVEN)
        gift = next(god["layer_1_gift"] for god in load_gods() if god["god_id"] == "kismet")
        spend_decision = admit_reroll(player, gift, twice_woven=twice_woven)
        if isinstance(spend_decision, str):
            raise ToolError(spend_decision)
        try:
            session.validate_acting_player(actor)
        except (RuntimeError, ValueError) as exc:
            raise ToolError(str(exc)) from exc
        candidate = offer.reroll()
        await write_state(actor, {"uses_spent": spend_decision.count}, gift_id=FATE, conn=conn)
    offer.accepted_by, offer.rerolled = actor, candidate
    return json.dumps(
        {
            "offer_id": offer.id,
            "original": {"die": offer.die, "total": offer.total},
            "reroll": {"die": candidate[0], "total": candidate[1]},
            **spend_decision.usage,
            "dm_cue": "Voice both Fate's Thread results and wait for the follower to keep one. "
            "Any other tool call lets the original stand. This use is spent. The receipt gives the uses left.",
        }
    )


async def _activate_lucky(session: SessionData, actor: str, offer: "FateOffer") -> str | tuple:
    from patron_ability_events import publish_patron_abilities

    flipped = offer.flip(21 - offer.die)
    await spend(session, actor, LUCKY)
    offer.accepted_by, offer.accepted_flip = actor, flipped
    await publish_patron_abilities(session.room, actor, session.event_bus)
    return (await settle(session)).tool_result()
