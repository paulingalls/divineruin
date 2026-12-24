import pytest

from kismet_fate_core import FATE, OfferFacts, admit_choice, admit_reroll, uses_spent


def test_refuses_keep_after_accepted_flip() -> None:
    offer = OfferFacts("offer", {FATE: ("follower",)}, accepted_by="follower", has_reroll=False, has_flip=True)
    assert admit_choice(offer, "follower", ("follower",), FATE, "original") == "This roll offer was taken by follower."


def test_refuses_absent_follower() -> None:
    offer = OfferFacts("offer", {FATE: ("follower",)}, accepted_by=None, has_reroll=False, has_flip=False)
    assert (
        admit_choice(offer, "follower", (), FATE, None)
        == "This player is ineligible for that Fate's Thread offer choice."
    )


@pytest.mark.parametrize("status,resolution", [("inactive", "engine"), ("active", "narrated")])
def test_reroll_requires_active_engine_gift(status: str, resolution: str) -> None:
    player = {"divine_favor": {"patron": "kismet"}}
    gift = {"status": status, "resolution": resolution}
    assert admit_reroll(player, gift, twice_woven=False) == "Fate's Thread is unavailable or spent."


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
    ],
)
def test_malformed_state(state: dict) -> None:
    with pytest.raises(ValueError, match=f"^Malformed patron ability state: {FATE}$"):
        uses_spent({"patron_gifts": {FATE: state}})
