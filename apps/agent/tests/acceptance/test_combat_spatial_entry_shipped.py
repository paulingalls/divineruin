# proof-family: combat
"""Shipped content coverage for combat spatial entry."""

import json
from copy import deepcopy

import pytest
from acceptance._spatial_helpers import movement_area_encounters, pos
from acceptance._spatial_helpers import spatial_entry as spatial_entry
from pack_files import pack_file

import db_mutations
from combat_spatial import facts
from encounter_scene import validate_scene
from query_tools import _query_info_impl

pytestmark = pytest.mark.pack_acceptance


TEMPLATES = json.loads(pack_file("encounter_templates.json").read_text())


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda row: row["id"])
async def test_actual_catalog_entry_persists_placement_and_zone_ids(spatial_entry, template, mock_combat_agent_factory):
    assert any(row["scene_placement"]["zones"] for row in TEMPLATES)
    ctx, response = await spatial_entry(members=2, companion="companion_tam", encounter=template["id"])
    state = ctx.userdata.combat_state
    saved = await db_mutations.load_combat_state(state.combat_id)
    assert saved is not None and saved.spatial is not None
    assert saved.to_dict() == state.to_dict()
    scene = template["scene_placement"]
    assert set(saved.spatial["positions"]) == {p.id for p in state.participants}
    for pid in ctx.userdata.party.member_ids:
        assert saved.spatial["positions"][pid] == scene["party_start"]
    assert saved.spatial["positions"]["companion_tam"] == scene["companion_start"]
    assert saved.spatial["speeds"]["companion_tam"] == 35
    assert saved.spatial["locations"] == scene["locations"]
    assert saved.spatial["zones"] == scene["zones"]
    if template["id"] != "hollow_architect":
        assert saved.spatial.get("movement_areas") == scene.get("movement_areas")
    assert response["spatial"] == facts(saved, ctx.userdata.player_id)
    handoff = mock_combat_agent_factory.call_args.kwargs["chat_ctx"]
    assert any(
        json.dumps(response["spatial"]) in text
        for item in handoff.items
        for text in item.content
        if isinstance(text, str)
    )
    queried = json.loads(await _query_info_impl(ctx, "combat"))
    if template["id"] == "hollow_choir":
        choir = queried.pop("choir")
        assert choir["phase"] == "search"
        assert {row["action"] for row in choir["search_actions"]} == {"choir_search_perception", "choir_search_arcana"}
    if template["id"] == "hollow_still":
        assert queried.pop("still") == response["still"]
    if template["id"] == "hollow_architect":
        assert queried.pop("architect") == response["architect"]
    assert queried == {**response["spatial"], "oath_choice": None}


def test_authored_spatial_contract_has_nonempty_floor():
    assert TEMPLATES
    assert any(row["scene_placement"]["zones"] for row in TEMPLATES)
    template = next(row for row in TEMPLATES if row["id"] == "ruins_gnasher_pair")
    cases = movement_area_encounters(template)
    for row in TEMPLATES:
        cases.append((True, row))
        for mutate in (
            lambda s: s.pop("scene_placement"),
            lambda s: s["scene_placement"].pop("party_start"),
            lambda s: s["scene_placement"].update(extra=True),
            lambda s: s["scene_placement"]["actors"].clear(),
            lambda s: s["scene_placement"]["party_start"].update(x=True),
            lambda s: s["scene_placement"]["party_start"].update(x="1"),
            lambda s: s["scene_placement"]["zones"].update(z={"center_id": "missing", "radius_ft": 1}),
            lambda s: s["scene_placement"]["zones"].update(z={"center_id": s["enemies"][0]["id"], "radius_ft": -1}),
            lambda s: s["scene_placement"]["zones"].update(z={"center_id": s["enemies"][0]["id"], "radius_ft": True}),
            lambda s: s["scene_placement"]["locations"].update({s["enemies"][0]["id"]: pos()}),
            lambda s: s["scene_placement"]["locations"].update({" ": pos()}),
            lambda s: s["scene_placement"]["party_start"].update(x=1e308),
        ):
            bad = deepcopy(row)
            mutate(bad)
            if bad.get("scene_placement", {}).get("party_start", {}).get("x") == 1e308:
                bad["scene_placement"]["locations"] = {"left": pos(1e308), "right": pos(-1e308)}
            cases.append((False, bad))
    expected = [valid for valid, _ in cases]
    python = []
    for _, row in cases:
        try:
            validate_scene(row)
            python.append(True)
        except ValueError:
            python.append(False)
    assert python == expected
