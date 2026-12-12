import random

import pytest
from combat.test_enemy_action_kinds import _content_actions

import check_resolution_attack

# Every authored attack must reach the shipped resolver.
pytestmark = pytest.mark.pack_acceptance


def test_no_authored_attack_crashes_the_real_resolver_on_a_hit():
    zero_damage_attacks = [
        action["name"]
        for _, _, action in _content_actions()
        if str(action.get("damage")) in ("0", "")
        and not action.get("applies_condition")
        and action.get("kind", "attack") == "attack"
    ]
    assert zero_damage_attacks == []

    seed = next(s for s in range(100) if random.Random(s).randint(1, 20) > 1)
    for _, _, action in _content_actions():
        if action.get("kind", "attack") == "attack" and not action.get("applies_condition"):
            check_resolution_attack.resolve_attack(
                {"attributes": {}, "level": 1}, action, target_ac=1, target_hp=10, rng=random.Random(seed)
            )
