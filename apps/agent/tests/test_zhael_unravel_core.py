import pytest

from zhael_unravel_core import GIFT, opening_refusal, plan_restore, previous_opening, restore_refusal

UNTOUCHED = "Use Unravel Fate at an untouched declaration beat."
HELD = "Finish held work before using Unravel Fate."


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"beat": "resolution", "open_window": {}}, UNTOUCHED),
        ({"open_window": {}, "held_actions": [{}]}, "Close the reaction window before using Unravel Fate."),
        ({"held_actions": [{}]}, HELD),
        ({"ally_continuation": {}}, HELD),
        ({"wrap_continuation": {}}, HELD),
        ({"legendary_continuation": {}}, HELD),
        ({"inner_fire_continuation": {}}, HELD),
    ],
)
def test_opening_refusals(changed: dict, reason: str) -> None:
    facts = {
        "outcome": None,
        "beat": "declaration",
        "open_window": None,
        "held_actions": [],
        "ally_continuation": None,
        "wrap_continuation": None,
        "legendary_continuation": None,
        "inner_fire_continuation": None,
    }
    assert opening_refusal(**(facts | changed)) == reason


def test_previous_opening_refuses_a_pair_ending_before_the_current_round() -> None:
    history = [{"round_number": number, "players": {"caster": {}}} for number in (2, 3)]
    assert previous_opening(4, history, {"caster"}) == (
        "Unravel Fate has no restorable checkpoint for the previous round."
    )


@pytest.mark.parametrize(
    ("current_row", "inventory", "reactions"),
    [
        ({"patron_gifts": {"other": {"spent": True}}}, [], {}),
        ({}, [{"item_id": "fang", "tainted": True, "data": {"quantity": 1}}], {}),
        ({}, [], {"caster": {"used": True}}),
    ],
    ids=["other-gift", "inventory", "used-reaction"],
)
def test_restore_refuses_a_touched_opening(current_row: dict, inventory: list[dict], reactions: dict) -> None:
    image = {"reactions_available": {}, "participants": []}
    reason = restore_refusal(
        committed={**image, "reactions_available": reactions},
        opening=image,
        saved_party={"caster": {"data": {}, "inventory": []}},
        current_party={"caster": {"data": current_row, "inventory": inventory}},
        unspent={"used": False},
        previous=image,
        excluded_players=set(),
    )
    assert reason == UNTOUCHED


def test_partial_rewind_ignores_empty_and_non_enemy_pockets() -> None:
    drop = [{"item_id": "fang", "tainted": True, "quantity": 1}]
    opening = {
        "reactions_available": {},
        "participants": [
            {"id": "enemy", "type": "enemy", "carried_items": []},
            {"id": "ally", "type": "player", "carried_items": drop},
        ],
    }
    previous = {
        "participants": [
            {"id": "enemy", "type": "enemy", "carried_items": None},
            {"id": "ally", "type": "player", "carried_items": None},
        ],
    }
    reason = restore_refusal(
        committed=opening,
        opening=opening,
        saved_party={},
        current_party={},
        unspent={},
        previous=previous,
        excluded_players={"former_member"},
    )
    assert reason is None


@pytest.mark.parametrize(
    ("saved", "current", "fields"),
    [
        ({}, {"patron_gifts": {GIFT: {"spent": True}}}, {"patron_gifts": {GIFT: {"spent": True}}}),
        ({"patron_gifts": {GIFT: {"spent": True}}}, {}, {"patron_gifts": {}}),
        ({"flags": {"concealed": True}}, {}, {"flags": {"concealed": True}}),
        ({}, {}, {}),
    ],
)
def test_restore_distinguishes_absent_gifts_and_flags(saved: dict, current: dict, fields: dict) -> None:
    combat = {"participants": [{"id": "caster"}]}
    plan = plan_restore(
        actor="caster",
        roster={"caster"},
        combat=combat,
        saved={"caster": {"data": saved, "inventory": [], "session_flags": {}}},
        current={"caster": current},
        inventory={"caster": []},
        spends={"caster": {"spent": bool(current)}},
        restore_keys={"patron_gifts"},
        restore_flags={"concealed"},
    )
    assert plan.combat == combat and plan.combat is not combat
    assert plan.players["caster"].fields == fields
    assert plan.resonance_total == 8


def test_a_rejoined_actor_keeps_the_current_resonance_as_the_restore_base() -> None:
    plan = plan_restore(
        actor="rejoined",
        roster=set(),
        combat={},
        saved={},
        current={"rejoined": {"resonance": {"current": 14}}},
        inventory={},
        spends={},
        restore_keys={"resonance"},
        restore_flags=set(),
    )
    assert plan.players == {} and plan.resonance_total == 22
