# proof-family: combat
"""Shipped content coverage for enemy pockets."""

from random import Random

import pytest
from _kismet_unravel_fixtures import favor
from acceptance.test_enemy_pockets import (
    DROPS,
    assert_payout,
    assert_pockets_private,
    defend,
    enemy_rows,
    forbid_rolls,
    load_legacy,
    pockets,
    raw_row,
)
from acceptance.test_enemy_pockets import fixture_pocket_fight as fixture_pocket_fight
from acceptance.test_enemy_pockets import mock_combat_agent_factory as mock_combat_agent_factory

pytestmark = pytest.mark.pack_acceptance


async def test_legacy_reload_rewind_and_natural_victory(pocket_fight) -> None:
    async with pocket_fight() as (h, ids, generate):
        state = await h.reload()
        assert pockets(state.to_dict()) == DROPS
        assert generate.call_count == len(ids)
        await favor(h, h.players[0])
        image = await raw_row(h)
        current = enemy_rows(image)
        opening = enemy_rows(image["round_checkpoints"][0]["combat"])
        current[0]["carried_items"] = []
        opening[0].pop("carried_items")
        current[1].pop("carried_items")
        opening[1].pop("carried_items")
        opening[2]["carried_items"] = []
        opening[3].pop("carried_items")
        removed = current[3]["id"]
        image["participants"].remove(current[3])
        image["initiative_order"].remove(removed)
        for key in ("positions", "speeds"):
            del image["spatial"][key][removed]
        await load_legacy(h, image)
        assert pockets(h.sd.combat_state.to_dict()) == [[], None, DROPS[2]]
        generate.reset_mock()
        await defend(h)
        await h.drain()
        assert [c.args[0]["id"] for c in generate.call_args_list] == [ids[1], ids[3]]
        live = [[], DROPS[1], DROPS[2]]
        rewound = [[], DROPS[1], [], DROPS[3]]
        saved = await raw_row(h)
        assert pockets(saved) == live
        forbid_rolls(generate)
        await h.command("activate", {"id": "kismet_unravel_fate"})
        restored_state = await h.reload()
        restored = pockets(restored_state.to_dict())
        assert all(p.carried_items is None for p in restored_state.participants if p.type != "enemy")
        await defend(h)
        await h.drain()
        assert restored == pockets((await h.reload()).to_dict()) == rewound
        assert [pockets(c["combat"]) for c in saved["round_checkpoints"]] == [rewound, live]
        assert_pockets_private(h)
        await h.victory(Random(1))
        await assert_payout(h, [*DROPS[1], *DROPS[3]])
        assert generate.call_count == 0
