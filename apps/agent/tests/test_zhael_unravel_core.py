from copy import deepcopy
from typing import Any

import pytest

from zhael_unravel_core import GIFT, opening_refusal, plan_restore, previous_opening, restore_refusal

UNTOUCHED = "Use Unravel Fate at an untouched declaration beat."
HELD = "Finish held work before using Unravel Fate."
NO_CHECKPOINT = "Unravel Fate has no restorable checkpoint for the previous round."
POCKET = (
    "Unravel Fate cannot rewind this round. The enemy pockets changed and some fighters' inventory would stay as it is."
)


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"outcome": "victory", "beat": "resolution"}, "Unravel Fate requires an active fight."),
        ({"beat": "resolution", "open_window": {}}, UNTOUCHED),
        ({"open_window": {}, "held_actions": [{}]}, "Close the reaction window before using Unravel Fate."),
        ({"held_actions": [{}]}, HELD),
        ({"ally_continuation": {}}, HELD),
        ({"wrap_continuation": {}}, HELD),
        ({"legendary_continuation": {}}, HELD),
        ({"inner_fire_continuation": {}}, HELD),
        ({}, None),
    ],
)
def test_opening_refusals(changed: dict, reason: str | None) -> None:
    facts: dict[str, Any] = dict.fromkeys(
        (
            "outcome",
            "open_window",
            "ally_continuation",
            "wrap_continuation",
            "legendary_continuation",
            "inner_fire_continuation",
        )
    )
    assert opening_refusal(**(facts | {"beat": "declaration", "held_actions": []} | changed)) == reason


@pytest.mark.parametrize("rounds", [[], [3], [2, 3], [4, 3], [3, 5], [3, 4, 5]])
def test_previous_opening_requires_the_exact_pair(rounds: list[int]) -> None:
    history = [{"round_number": number, "players": {"caster": {}}} for number in rounds]
    assert previous_opening(4, history, {"caster"}) == NO_CHECKPOINT


def test_previous_opening_refuses_a_joiner() -> None:
    previous = {"round_number": 3, "players": {"caster": {}}}
    history = [previous, {"round_number": 4, "players": {"caster": {}, "joiner": {}}}]
    assert previous_opening(4, history, {"caster"}) == previous
    assert previous_opening(4, history, {"caster", "joiner"}) == (
        "Unravel Fate cannot rewind this round. Someone joined the fight after it began."
    )


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("none", None),
        ("combat", UNTOUCHED),
        ("unspent_reaction", None),
        ("spent_reaction", UNTOUCHED),
        ("hp", UNTOUCHED),
        ("inventory", UNTOUCHED),
        ("unravel_spend", None),
        ("other_spend", UNTOUCHED),
        ("departed", None),
    ],
)
def test_untouched_opening(change: str, expected: str | None) -> None:
    opening = {"round_number": 4, "reactions_available": {}, "participants": []}
    party = {"caster": {"data": {"hp": 12, "patron_gifts": {"other": {"spent": False}}}, "inventory": []}}
    combat, rows = deepcopy((opening, party))
    unspent = {"used": False}
    if change == "combat":
        combat["round_number"] = 5
    if change.endswith("_reaction"):
        combat["reactions_available"] = {"caster": {"used": change == "spent_reaction"}}
    if change in {"hp", "departed"}:
        rows["caster"]["data"]["hp"] = 2
    if change == "inventory":
        rows["caster"]["inventory"] = [slot("fang")]
    if change in {"unravel_spend", "other_spend"}:
        rows["caster"]["data"]["patron_gifts"][GIFT if change == "unravel_spend" else "other"] = {"spent": True}
    assert (
        restore_refusal(
            committed=combat,
            opening=opening,
            saved_party=party,
            current_party={} if change == "departed" else rows,
            unspent=unspent,
            previous=opening,
            excluded_players=set(),
        )
        == expected
    )


def slot(item: str, tainted: bool = False, **data: int) -> dict:
    return {"item_id": item, "tainted": tainted, "data": {"quantity": 1, **data}}


@pytest.mark.parametrize(
    ("restore_owner", "change", "expected"),
    [(False, True, POCKET), (False, False, None), (True, True, None)],
)
def test_partial_roster_pocket_safety(restore_owner: bool, change: bool, expected: str | None) -> None:
    committed = {
        "reactions_available": {},
        "participants": [
            {"id": "enemy", "type": "enemy", "carried_items": [slot("fang")]},
            {"id": "other_enemy", "type": "enemy", "carried_items": []},
            {"id": "ally", "type": "player", "carried_items": [slot("stone")]},
        ],
    }
    previous = {
        "reactions_available": {},
        "participants": [
            {"id": "enemy", "type": "enemy", "carried_items": [] if change else [slot("fang")]},
            {"id": "other_enemy", "type": "enemy", "carried_items": None},
            {"id": "ally", "type": "player", "carried_items": []},
        ],
    }
    assert (
        restore_refusal(
            committed=committed,
            opening=committed,
            saved_party={},
            current_party={},
            unspent={"used": False},
            previous=previous,
            excluded_players=set() if restore_owner else {"owner"},
        )
        == expected
    )


@pytest.mark.parametrize(
    ("current_spend", "saved_spend"),
    [(True, False), (False, True), (None, True), (None, None)],
)
def test_restore_plan(current_spend: bool | None, saved_spend: bool | None) -> None:
    saved_fields = {
        "hp": {"current": 12},
        "stamina": {"current": 6},
        "focus": {"current": 3},
        "resonance": {"current": 9, "flickering_bonus": 2},
        "concentration": {"spell_id": "bless"},
        "patron_gifts": {"other": {"spent": False}},
        "flags": {"concealed": True},
    }
    current = {
        "hp": {"current": 1},
        "temp_hp": 5,
        "stamina": {},
        "focus": {},
        "resonance": {"current": 1},
        "concentration": None,
        "patron_gifts": {"other": {"spent": True}},
        "flags": {"met_oracle": True, "encounter_concealment": True},
        "name": "Caster",
    }
    if saved_spend is not None:
        saved_fields["patron_gifts"][GIFT] = {"spent": saved_spend}
    if current_spend is not None:
        current["patron_gifts"][GIFT] = {"spent": current_spend}
    saved = {
        "caster": {
            "data": saved_fields,
            "inventory": [slot("fang"), slot("fang", True, quantity=2, current_hits=4), slot("herb")],
            "session_flags": {"weapon_used": False},
        },
        "ally": {"data": {"temp_hp": 2}, "inventory": [], "session_flags": {}},
        "guard": {"data": {}, "inventory": [], "session_flags": {}},
        "scout": {"data": {"flags": {"concealed": True}}, "inventory": [], "session_flags": {}},
        "absent": {},
        "departed": {},
    }
    roster = {"caster", "ally", "guard", "scout"}
    combat = {"round_number": 3, "participants": [{"id": pid} for pid in sorted(roster)]}
    facts = {
        "actor": "caster",
        "roster": roster,
        "combat": combat,
        "saved": saved,
        "current": {
            "caster": current,
            "ally": {"patron_gifts": {GIFT: {"spent": True}}},
            "guard": {"flags": {"concealed": True}},
            "scout": {},
        },
        "inventory": {
            **{pid: [] for pid in roster - {"caster"}},
            "caster": [slot("fang"), slot("fang", True, current_hits=1), slot("ore")],
        },
        "spends": {
            **{pid: {"spent": False} for pid in roster - {"caster", "ally"}},
            "caster": {"spent": current_spend is True},
            "ally": {"spent": True},
        },
        "restore_keys": (saved_fields.keys() - {"flags"}) | {"temp_hp"},
        "restore_flags": {"concealed", "encounter_concealment"},
    }
    before = deepcopy(facts)
    plan = plan_restore(**facts)
    assert facts == before
    assert plan.combat == combat and plan.combat is not combat
    assert (plan.resonance_cost, plan.resonance_total) == (8, 17)
    assert list(plan.players) == ["ally", "caster", "guard", "scout"]
    caster = plan.players["caster"]
    expected = deepcopy(saved_fields)
    expected["patron_gifts"].pop(GIFT, None)
    if current_spend is not None:
        expected["patron_gifts"][GIFT] = {"spent": current_spend}
    expected["flags"]["met_oracle"] = True
    assert caster.fields == expected and caster.removed == ["temp_hp"]
    assert caster.data == {"name": "Caster", **expected}
    assert caster.session_flags == {"weapon_used": False}
    assert caster.inventory_removed == [("ore", False)]
    assert caster.inventory_changed == [slot("fang", True, quantity=2, current_hits=4), slot("herb")]
    assert plan.players["ally"].fields == {"temp_hp": 2, "patron_gifts": {GIFT: {"spent": True}}}
    assert plan.players["guard"].fields == {"flags": {}}
    assert plan.players["scout"].fields == {"flags": {"concealed": True}}


@pytest.mark.parametrize(("data", "total"), [({}, 8), ({"resonance": None}, 8), ({"resonance": {"current": 14}}, 22)])
def test_excluded_actor_pays_from_current_resonance(data: dict, total: int) -> None:
    plan = plan_restore(
        actor="caster",
        roster=set(),
        combat={},
        saved={},
        current={"caster": data},
        inventory={},
        spends={},
        restore_keys={"resonance"},
        restore_flags=set(),
    )
    assert plan.players == {} and plan.resonance_total == total
