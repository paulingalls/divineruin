from copy import deepcopy

import pytest

from zhael_fate_core import (
    FATE,
    LUCKY,
    TWICE_WOVEN,
    Choice,
    OfferFacts,
    RerollSpend,
    admit_choice,
    admit_reroll,
    availability,
    offer_refusal,
    usage,
    uses_spent,
)

OFFER = "offer"
TAKEN = "This roll offer was taken by follower."
INELIGIBLE = "This player is ineligible for that Fate's Thread offer choice."
UNAVAILABLE = "Fate's Thread is unavailable or spent."
GIFT = {"status": "active", "resolution": "engine"}


ABILITIES = {FATE: ("follower", "other"), LUCKY: ("follower",)}
CURRENT_OFFER = "Supply the current Fate's Thread offer_id."
LUCKY_KEEP = "Lucky resolves immediately and does not take keep."


@pytest.mark.parametrize(
    "live, supplied, expected",
    [
        (None, OFFER, CURRENT_OFFER),
        (None, None, CURRENT_OFFER),
        (OFFER, None, CURRENT_OFFER),
        ("", "", CURRENT_OFFER),
        (OFFER, "stale", CURRENT_OFFER),
        (OFFER, OFFER, None),
    ],
)
def test_offer_id(live: str | None, supplied: str | None, expected: str | None) -> None:
    assert offer_refusal(live, supplied) == expected


@pytest.mark.parametrize(
    "actor, ability, keep, flipped, expected",
    [
        pytest.param("other", FATE, "original", False, TAKEN, id="different-taker"),
        pytest.param("follower", LUCKY, "original", False, TAKEN, id="lucky-after-reroll"),
        pytest.param("follower", FATE, None, False, TAKEN, id="repeat-reroll"),
        pytest.param("follower", FATE, "reroll", True, TAKEN, id="accepted-flip"),
        pytest.param("follower", FATE, "original", False, Choice("keep", "original"), id="keep-first"),
        pytest.param("follower", FATE, "reroll", False, Choice("keep", "reroll"), id="keep-second"),
    ],
)
def test_taken_offer(actor: str, ability: str, keep: str | None, flipped: bool, expected: Choice | str) -> None:
    offer = OfferFacts(OFFER, ABILITIES, accepted_by="follower", has_reroll=True, has_flip=flipped)
    assert admit_choice(offer, actor, ("follower", "other"), ability, keep) == expected


@pytest.mark.parametrize(
    "actor, ability, present",
    [
        pytest.param("other", LUCKY, ("other",), id="excluded-follower"),
        pytest.param("follower", "unknown", ("follower",), id="unknown-ability"),
        pytest.param("follower", FATE, (), id="absent-follower"),
    ],
)
def test_ineligible_offer(actor: str, ability: str, present: tuple[str, ...]) -> None:
    offer = OfferFacts(OFFER, ABILITIES, accepted_by=None, has_reroll=False, has_flip=False)
    assert admit_choice(offer, actor, present, ability, None) == INELIGIBLE


@pytest.mark.parametrize(
    "ability, keep, expected",
    [
        pytest.param(LUCKY, "original", LUCKY_KEEP, id="lucky-original"),
        pytest.param(LUCKY, "reroll", LUCKY_KEEP, id="lucky-reroll"),
        pytest.param(FATE, "random", "Keep must be original or reroll.", id="invalid-keep"),
        pytest.param(FATE, "reroll", "Fate's Thread has not rolled a second die.", id="no-second-die"),
        pytest.param(FATE, None, Choice("reroll"), id="reroll"),
        pytest.param(FATE, "original", Choice("keep", "original"), id="decline"),
        pytest.param(LUCKY, None, Choice("lucky"), id="lucky"),
    ],
)
def test_open_offer(ability: str, keep: str | None, expected: Choice | str) -> None:
    offer = OfferFacts(OFFER, ABILITIES, accepted_by=None, has_reroll=False, has_flip=False)
    assert admit_choice(offer, "follower", ("follower",), ability, keep) == expected


@pytest.mark.parametrize(
    "player",
    [None, {}, {"divine_favor": {"patron": "none"}}, {"divine_favor": {"patron": "aelora"}, "patron_gifts": None}],
)
def test_reroll_requires_current_patron(player: dict | None) -> None:
    assert admit_reroll(player, GIFT, twice_woven=True) == UNAVAILABLE


@pytest.mark.parametrize(
    "twice_woven, count, gift, expected",
    [
        pytest.param(False, 0, {"status": "inactive", "resolution": "engine"}, UNAVAILABLE, id="inactive"),
        pytest.param(False, 0, {"status": "active", "resolution": "narrated"}, UNAVAILABLE, id="non-engine"),
        pytest.param(False, 1, GIFT, UNAVAILABLE, id="normal-limit"),
        pytest.param(True, 2, GIFT, UNAVAILABLE, id="twice-woven-limit"),
        pytest.param(
            False, 0, GIFT, RerollSpend(1, {"remaining_uses": 0, "use_limit": 1, "clause_id": None}), id="normal-first"
        ),
        pytest.param(
            True,
            0,
            GIFT,
            RerollSpend(1, {"remaining_uses": 1, "use_limit": 2, "clause_id": TWICE_WOVEN}),
            id="twice-woven-first",
        ),
        pytest.param(
            True,
            1,
            GIFT,
            RerollSpend(2, {"remaining_uses": 0, "use_limit": 2, "clause_id": TWICE_WOVEN}),
            id="twice-woven-second",
        ),
    ],
)
def test_locked_spend(twice_woven: bool, count: int, gift: dict, expected: RerollSpend | str) -> None:
    player = {"divine_favor": {"patron": "zhael"}, "patron_gifts": {FATE: {"uses_spent": count}}}
    assert admit_reroll(player, gift, twice_woven=twice_woven) == expected


@pytest.mark.parametrize(
    "state",
    [
        pytest.param({}, id="empty"),
        pytest.param({"typo": 1}, id="unknown"),
        pytest.param({"uses_spent": 1, "spent": True}, id="mixed"),
        pytest.param({"spent": False, "extra": None}, id="legacy-extra"),
        pytest.param({"uses_spent": 1, "extra": None}, id="count-extra"),
        pytest.param({"spent": 1}, id="legacy-int"),
        pytest.param({"spent": "yes"}, id="legacy-string"),
        pytest.param({"uses_spent": True}, id="count-true"),
        pytest.param({"uses_spent": False}, id="count-false"),
        pytest.param({"uses_spent": 1.0}, id="count-float"),
        pytest.param({"uses_spent": -1}, id="count-negative"),
        pytest.param({"uses_spent": 3}, id="count-above-two"),
        pytest.param(None, id="not-an-object"),
    ],
)
def test_malformed_state(state: dict | None) -> None:
    with pytest.raises(ValueError, match=f"^Malformed patron ability state: {FATE}$"):
        uses_spent({"patron_gifts": {FATE: state}})


@pytest.mark.parametrize("namespace", [None, []])
def test_malformed_namespace(namespace: list | None) -> None:
    with pytest.raises(ValueError, match=r"^Malformed patron_gifts$"):
        uses_spent({"patron_gifts": namespace})


@pytest.mark.parametrize("player", [{}, {"patron_gifts": {}}])
def test_absent_state_is_unspent(player: dict) -> None:
    assert uses_spent(player) == 0


@pytest.mark.parametrize(
    "enhanced, count, limit, remaining, clause",
    [
        (False, 0, 1, 1, None),
        (False, 1, 1, 0, None),
        (False, 2, 1, 0, None),
        (True, 0, 2, 2, TWICE_WOVEN),
        (True, 1, 2, 1, TWICE_WOVEN),
        (True, 2, 2, 0, TWICE_WOVEN),
    ],
)
def test_usage(enhanced: bool, count: int, limit: int, remaining: int, clause: str | None) -> None:
    assert usage(count, twice_woven=enhanced) == {"remaining_uses": remaining, "use_limit": limit, "clause_id": clause}


@pytest.mark.parametrize(
    "count, gift, available, spent",
    [
        (0, GIFT, True, False),
        (1, GIFT, False, True),
        (2, GIFT, False, True),
        (0, {"status": "inactive", "resolution": "engine"}, False, False),
        (0, {"status": "active", "resolution": "narrated"}, False, False),
    ],
)
def test_availability_preserves_stored_count(count: int, gift: dict, available: bool, spent: bool) -> None:
    player = {"patron_gifts": {FATE: {"uses_spent": count}}}
    original = deepcopy(player)
    assert availability(player, gift, twice_woven=False) == {
        "remaining_uses": int(not spent),
        "use_limit": 1,
        "clause_id": None,
        "available": available,
        "spent": spent,
    }
    assert uses_spent(player) == count and player == original
