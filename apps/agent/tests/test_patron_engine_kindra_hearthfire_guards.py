"""The production combat loader must reject unusable owned zone records."""

from types import SimpleNamespace

import pytest
from _kindra_hearthfire_fixtures import GIFT, hearth
from _mortaen_threshold_fixtures import FOE, active
from _unbound_path_fixtures import world as world
from test_patron_engine_valdris import reload_state

import db_mutations

pytestmark = pytest.mark.pack_acceptance


@pytest.mark.parametrize(
    "path, bad, diagnostic",
    [
        (("ability_records",), None, "ability_records must be an object"),
        (("ability_records", "unknown"), {}, "Unregistered combat ability record 'unknown'"),
        (("ability_records", GIFT), None, "combat ability record.*must be an object"),
        (("zones",), {"wrong": {}}, "zones must be a nonempty list"),
        (("zones",), [], "zones must be a nonempty list"),
        (("zones", 0), None, "zone must be an object"),
        (("center",), {"x": 5, "y": 0}, "point requires x, y, z"),
        (("radius_ft",), 0, "radius_ft must be positive"),
        (("rounds_remaining",), True, "rounds_remaining must be a positive integer"),
        (("rounds_remaining",), 0, "rounds_remaining must be a positive integer"),
        (("admitted_ids",), {}, "admitted_ids must be a list"),
        (("admitted_ids",), [" "], "admitted_ids must be a list"),
        (("failed_rounds",), [], "failed_rounds: expected map"),
        (("failed_rounds",), {FOE: True}, "failed_rounds must contain positive integer rounds"),
        (("failed_rounds",), {FOE: 0}, "failed_rounds must contain positive integer rounds"),
        (("source_id",), [], "source_id must be a nonblank ID"),
        (("source_id",), FOE, "unknown player source"),
    ],
)
async def test_reload_refuses_unusable_zone_record(world: SimpleNamespace, path: tuple, bad, diagnostic: str) -> None:
    async with hearth(world) as call:
        await call("activate", id=GIFT)
        state = active(world)
        image = state.to_dict()
        if path[0] == "ability_records":
            target = image
        else:
            record = image["ability_records"][GIFT]
            target = record if path[0] == "zones" else record["zones"][0]
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = bad
        await db_mutations.save_combat_state(state.combat_id, image, conn=world.pool)
        with pytest.raises(ValueError, match=f"(?i){diagnostic}"):
            await reload_state(world)
