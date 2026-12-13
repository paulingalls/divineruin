from copy import deepcopy

import pytest
from sample_fixtures import make_context

import _gods_content
from kaelen_gift import trigger_iron_resolve
from session_data import CombatParticipant

# The shipped kaelen gift gift or named engine policy.
pytestmark = pytest.mark.pack_acceptance


def player(pid="player_1", hp=4, kind="player"):
    return CombatParticipant(id=pid, name=pid, type=kind, initiative=15, hp_current=hp, hp_max=20, ac=14)


def setup(patron="kaelen"):
    ctx = make_context(party_member_ids=["player_2"])
    ctx.userdata.party.primary.patron_id = patron
    return ctx.userdata


@pytest.mark.parametrize(
    "patron,kind,before,after,fires",
    [
        ("kaelen", "player", 5, 4, True),
        ("kaelen", "player", 10, 5, False),
        ("kaelen", "player", 4, 4, False),
        ("aelora", "player", 10, 4, False),
        ("none", "player", 10, 4, False),
        ("kaelen", "companion", 10, 4, False),
        ("kaelen", "enemy", 10, 4, False),
    ],
)
def test_crossing_eligibility_boundaries(patron, kind, before, after, fires):
    target = player(hp=after, kind=kind)
    assert (
        bool(
            trigger_iron_resolve(setup(patron), target, before, {"class": "bard", "divine_favor": {"patron": "kaelen"}})
        )
        == fires
    )
    assert target.iron_resolve_spent == fires
    assert bool(target.conditions) == fires


@pytest.mark.parametrize("host,guest,fires", [("kaelen", "none", False), ("none", "kaelen", True)])
def test_target_member_controls_binding(host, guest, fires):
    session = setup(host)
    session.party.member("player_2").patron_id = guest
    assert (
        bool(
            trigger_iron_resolve(
                session, player("player_2"), 10, {"class": "bard", "divine_favor": {"patron": "kaelen"}}
            )
        )
        == fires
    )


def test_missing_player_member_fails_loud():
    with pytest.raises(ValueError, match="party member"):
        trigger_iron_resolve(setup(), player("missing"), 10, {"class": "bard", "divine_favor": {"patron": "kaelen"}})


@pytest.mark.parametrize("amount", [2, 3])
def test_attack_and_save_use_authored_amount(amount, rolls):
    from dataclasses import asdict

    from check_resolution_attack import resolve_attack
    from check_resolution_save import resolve_saving_throw

    original = _gods_content.load_gods()
    rows = deepcopy(original)
    roster = _gods_content.archetype_ids()
    registry = _gods_content.engine_implementations()
    next(row for row in rows if row["god_id"] == "kaelen")["layer_1_gift"]["mechanics"]["amount"] = amount
    _gods_content.install_gods(rows, roster, registry)
    try:
        target = player()
        assert trigger_iron_resolve(setup(), target, 10, {"class": "bard", "divine_favor": {"patron": "kaelen"}})
        boosted = asdict(target)
        clean = {**boosted, "conditions": []}
        weapon = {"name": "Sword", "damage": "1d8", "damage_type": "slashing", "properties": []}
        with rolls({20: [10, 10, 10, 10], 8: 4}):
            attack = resolve_attack(clean, weapon, 5, 100)
            boosted_attack = resolve_attack(boosted, weapon, 5, 100)
            save = resolve_saving_throw(clean, "wisdom", 12, "fear")
            boosted_save = resolve_saving_throw(boosted, "wisdom", 12, "fear")
        assert boosted_attack.attack_total - attack.attack_total == amount
        assert boosted_attack.damage == attack.damage
        assert boosted_save.total - save.total == amount
    finally:
        _gods_content.install_gods(original, roster, registry)
