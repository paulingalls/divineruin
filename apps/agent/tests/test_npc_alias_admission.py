"""NPC alias admission at the runtime catalog boundary (`npcs.set_npcs`).

Each case is one operand of `world_effect_targets.disposition_aliases`. Admitting any
of these shapes would silently route a quest's `<alias>_disposition` effect to the
wrong target, so each rejection is pinned here once (constraint 3).
"""

import copy

import pytest
from npcs_config_fixture import load_fixture_config

import npcs

pytestmark = pytest.mark.shipped_pack_pending

COMPANION_IDS = ("companion_kael",)


def _with_alias(npc_id: str, alias: str) -> dict[str, dict]:
    config = copy.deepcopy(load_fixture_config())
    config[npc_id]["effect_shorthand"] = alias
    return config


@pytest.mark.parametrize(
    ("npc_id", "alias", "message"),
    [
        # Reserved: the companion branch runs first, so the NPC alias would never fire.
        ("innkeeper_maren", "companion", "is reserved"),
        # Duplicate: the later NPC would silently take Yanna's disposition effects.
        ("innkeeper_maren", "yanna", "duplicate effect_shorthand"),
        # Companion id: the effect would move the companion instead of the NPC.
        ("innkeeper_maren", "companion_kael", "collides with a direct target id"),
        # Another NPC's own id: elder_yanna's disposition would move Torin.
        ("guildmaster_torin", "elder_yanna", "collides with a direct target id"),
    ],
)
def test_set_npcs_refuses_an_alias_that_would_misroute_dispositions(npc_id: str, alias: str, message: str) -> None:
    npcs.set_npcs(load_fixture_config(), companion_ids=COMPANION_IDS)

    with pytest.raises(ValueError, match=message):
        npcs.set_npcs(_with_alias(npc_id, alias), companion_ids=COMPANION_IDS)

    assert npcs.disposition_npc_id("yanna") == "elder_yanna"
