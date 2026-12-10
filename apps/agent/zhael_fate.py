"""Session-held d20 choices and durable Zhael spends."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeVar
from uuid import uuid4

from livekit.agents.llm import ToolError

import db
import db_queries
from _gods_content import engine_implementations, load_gods
from patron_ability_tools import lucky_ready, spend
from patron_synergy import has_engine_synergy
from zhael_fate_core import FATE as FATE
from zhael_fate_core import LUCKY as LUCKY
from zhael_fate_core import ROLL_ABILITIES as ROLL_ABILITIES
from zhael_fate_core import TWICE_WOVEN as TWICE_WOVEN
from zhael_fate_core import Candidates as Candidates
from zhael_fate_core import Keep as Keep
from zhael_fate_core import OfferFacts, admit_choice, admit_reroll, follows_zhael, offer_refusal
from zhael_fate_core import availability as core_availability
from zhael_fate_core import uses_spent as uses_spent

if TYPE_CHECKING:
    from session_data import SessionData


@dataclass(frozen=True)
class Resumed:
    facts: dict
    paused: bool = False
    handoff: tuple | None = None

    def tool_result(self) -> str | tuple:
        return self.handoff if self.handoff is not None else json.dumps(self.facts)


@dataclass
class FateOffer:
    id: str
    kind: str
    roller_id: str
    die: int
    total: int
    abilities: dict[str, tuple[str, ...]]
    reroll: Callable[[], tuple[int, int, Callable[[], Awaitable[Resumed]]]]
    original: Callable[[], Awaitable[Resumed]]
    flip: Callable[[int], Callable[[], Awaitable[Resumed]]]
    accepted_flip: Callable[[], Awaitable[Resumed]] | None = None
    accepted_by: str | None = None
    rerolled: tuple[int, int, Callable[[], Awaitable[Resumed]]] | None = None

    def response(self) -> dict:
        followers = tuple(dict.fromkeys(actor for actors in self.abilities.values() for actor in actors))
        return {
            "fate_offer": {
                "offer_id": self.id,
                "roll_kind": self.kind,
                "roller_id": self.roller_id,
                "die": self.die,
                "total": self.total,
                "eligible_followers": followers,
                "abilities": [
                    {"id": ability_id, "eligible_followers": actors} for ability_id, actors in self.abilities.items()
                ],
            },
            "dm_cue": (
                "Tell the eligible followers the die and total. Voice the listed choices and wait for their answer. "
                "Any other tool call, including query_info, lets the original stand."
            ),
        }


def availability(player: dict, gift: dict) -> dict:
    return core_availability(player, gift, twice_woven=has_engine_synergy(player, TWICE_WOVEN))


async def candidates(
    session: SessionData, *, queries=db_queries, conn=None, roller: tuple[str, dict] | None = None
) -> Candidates:
    if not session.fate_lock.locked():
        return Candidates()
    if FATE not in engine_implementations():
        return Candidates()
    patron = next(god for god in load_gods() if god["god_id"] == "zhael")
    lucky = patron["layer_3_tier_abilities"]["acknowledged"]
    fate_followers = []
    lucky_followers = []
    for player_id in session.present_member_ids:
        if roller is not None and player_id == roller[0]:
            player = roller[1]
        else:
            player = await (queries.get_player(player_id) if conn is None else queries.get_player(player_id, conn=conn))
        if follows_zhael(player):
            if availability(player, patron["layer_1_gift"])["available"]:
                fate_followers.append(player_id)
            if lucky_ready(player, lucky):
                lucky_followers.append(player_id)
    return Candidates(tuple(fate_followers), tuple(lucky_followers))


T = TypeVar("T")


def make_offer(
    kind: str,
    roller_id: str,
    original: T,
    candidates: Candidates,
    *,
    numbers: Callable[[T], tuple[int, int]],
    reroll: Callable[[], T],
    flip: Callable[[int], T],
    resume: Callable[[T], Awaitable[Resumed]],
) -> FateOffer | None:
    die, total = numbers(original)
    abilities = candidates.choices(roller_id, die)
    if not abilities:
        return None

    def show_reroll():
        rolled = reroll()
        die, total = numbers(rolled)
        return die, total, lambda: resume(rolled)

    def replace_face(face: int):
        result = flip(face)
        return lambda: resume(result)

    return FateOffer(
        uuid4().hex, kind, roller_id, die, total, abilities, show_reroll, lambda: resume(original), replace_face
    )


def effects_committed(session: SessionData) -> None:
    """Retire the executing offer before post-commit publication can fail."""
    session.fate_offer = None


def cancel(session: SessionData, reason: str) -> Resumed:
    effects_committed(session)
    return Resumed({"outcome": "cancelled", "reason": reason})


async def settle(session: SessionData, keep: Keep = "original") -> Resumed:
    offer = session.fate_offer
    assert offer is not None
    apply = offer.accepted_flip or offer.original
    if keep == "reroll":
        assert offer.rerolled is not None
        apply = offer.rerolled[2]
    result = await apply()
    if session.fate_offer is offer:
        session.fate_offer = None
    return result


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
        twice_woven = follows_zhael(player) and has_engine_synergy(player, TWICE_WOVEN)
        gift = next(god["layer_1_gift"] for god in load_gods() if god["god_id"] == "zhael")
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


async def _activate_lucky(session: SessionData, actor: str, offer: FateOffer) -> str | tuple:
    from patron_ability_events import publish_patron_abilities

    flipped = offer.flip(21 - offer.die)
    await spend(session, actor, LUCKY)
    offer.accepted_by, offer.accepted_flip = actor, flipped
    await publish_patron_abilities(session.room, actor, session.event_bus)
    return (await settle(session)).tool_result()
