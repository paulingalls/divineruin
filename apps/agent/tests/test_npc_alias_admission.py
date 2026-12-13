"""NPC alias admission at the runtime catalog boundary (`npcs.set_npcs`).

Each case is one operand of `world_effect_targets.disposition_aliases`. Admitting any
of these shapes would silently route a quest's `<alias>_disposition` effect to the
wrong target, so each rejection is pinned here once (constraint 3).
"""

import copy

import pytest
from companion_profiles_config_fixture import load_fixture_config as load_companions
from npcs_config_fixture import load_fixture_config

import npcs

COMPANION_IDS = tuple(load_companions())


def _with_alias(npc_id: str, alias: str) -> dict[str, dict]:
    config = copy.deepcopy(load_fixture_config())
    config["fixture_guide"]["effect_shorthand"] = "beacon_guide"
    config[npc_id]["effect_shorthand"] = alias
    return config


@pytest.mark.parametrize(
    ("npc_id", "alias", "message"),
    [
        # Reserved: the companion branch runs first, so the NPC alias would never fire.
        ("fixture_artisan", "companion", "is reserved"),
        # Duplicate: the NPC would silently take the guide's disposition effects.
        ("fixture_artisan", "beacon_guide", "duplicate effect_shorthand"),
        # Companion id: the effect would move the companion instead of the NPC.
        ("fixture_artisan", "fixture_rook", "collides with a direct target id"),
        # Another NPC's own id: the guide's disposition would move the mentor.
        ("fixture_mentor", "fixture_guide", "collides with a direct target id"),
    ],
)
def test_set_npcs_refuses_an_alias_that_would_misroute_dispositions(npc_id: str, alias: str, message: str) -> None:
    npcs.set_npcs(_with_alias("fixture_guide", "beacon_guide"), companion_ids=COMPANION_IDS)

    with pytest.raises(ValueError, match=message):
        npcs.set_npcs(_with_alias(npc_id, alias), companion_ids=COMPANION_IDS)

    assert npcs.disposition_npc_id("beacon_guide") == "fixture_guide"
