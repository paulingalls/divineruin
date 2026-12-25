# proof-family: catalog-seeding
"""Registered combat entry refuses a corrupt creature without starting a fight."""

from contextlib import AsyncExitStack

import pytest
from acceptance.catalog_row_corruption import corrupt_row
from acceptance.gnasher_harness import GnasherHarness
from creature_combat_helpers import family_row, row
from sample_fixtures import published_payloads

import event_types as E
from architect_registration import ENTOMB
from encounter_registry import family_template_ids

pytestmark = [pytest.mark.asyncio, pytest.mark.pack_acceptance]


@pytest.mark.parametrize(
    "case",
    [
        "unknown field",
        "kindless structured passive",
        "kindless Choir passive",
        "kindless Still passive",
        "familyless duration",
        "unrelated family duration",
        "renamed active",
        "different condition",
        "foreign legendary",
        "wrong legendary kind",
        "wrong legendary id",
        "missing bound active",
        "duplicate bound active",
        "unsupported reaction",
        "non-reaction recharge",
    ],
)
async def test_combat_entry_refuses_invalid_seeded_creature(reset_db_pool: str, case: str) -> None:
    source, patches, diagnostic = _invalid_admission(case)
    creature_id = source["id"]
    family = source.get("encounter_family")
    encounter_id = family_template_ids(family)[0] if family else creature_id
    h = GnasherHarness()
    try:
        await h.prepare(companion=None)
        count = await h.pool.fetchval("SELECT count(*) FROM combat_instances")
        async with AsyncExitStack() as stack:
            for pointer, patch in patches.items():
                await stack.enter_async_context(corrupt_row(reset_db_pool, "creatures", creature_id, pointer, patch))
            refusal = await h.command("enter_mode", {"mode": "combat", "encounter_id": encounter_id}, error=True)
            assert creature_id in refusal and diagnostic in refusal, refusal
            assert h.sd.combat_state is None and not h.sd.in_combat
            assert await h.pool.fetchval("SELECT count(*) FROM combat_instances") == count
            assert all(
                event["type"] not in (E.COMBAT_UI_UPDATE, E.COMBAT_STARTED) for event in published_payloads(h.sd.room)
            )
    finally:
        await h.close()


def _invalid_admission(case: str) -> tuple[dict, dict[str, object], str]:
    architect = family_row("architect")
    wisp = row("hollow_wisp")
    entomb_index, entomb = next(
        (i, active) for i, active in enumerate(architect["actives"]) if active["name"] == ENTOMB
    )
    if case == "unknown field":
        return wisp, {"/schema_typo": True}, "/schema_typo"
    kindless_fields = {
        "kindless structured passive": {"resolution": "save"},
        "kindless Choir passive": {"rounds": 1},
        "kindless Still passive": {"auto_hit": True},
    }
    if case in kindless_fields:
        passive = {**family_row("choir")["passives"][0], **kindless_fields[case]}
        return wisp, {"/passives": [passive]}, "passives[0].kind: required"
    if case in ("familyless duration", "unrelated family duration"):
        source = wisp if case == "familyless duration" else family_row("choir")
        return (
            source,
            {"/actives": [*source["actives"], entomb]},
            f"actives[{len(source['actives'])}].duration: invalid",
        )
    duration = f"actives[{entomb_index}].duration: invalid"
    if case == "renamed active":
        return architect, {f"/actives/{entomb_index}/name": "Sealed Chamber"}, duration
    if case == "different condition":
        return architect, {f"/actives/{entomb_index}/applies_condition": "stunned"}, duration

    if case == "unsupported reaction":
        return wisp, {"/reactions": [{**entomb, "recharge": None}]}, "reactions[0].kind: invalid"
    if case == "non-reaction recharge":
        reaction = {key: value for key, value in entomb.items() if key != "recharge"}
        return wisp, {"/reactions": [reaction]}, "reactions[0].recharge: required"

    non_attacks = [
        (i, action) for i, action in enumerate(architect["legendary"]["actions"]) if action["kind"] != "attack"
    ]
    (index, legendary), (_, other) = non_attacks
    identifier = legendary["id"]
    binding = f"legendary.actions[{index}].id: no matching legendary action binding"
    if case == "foreign legendary":
        # Keep the matching active so the family registration is the only missing fact.
        active = next(active for active in architect["actives"] if active["name"] == identifier)
        patches = {"/actives": [active], "/legendary": {"points": legendary["cost"], "actions": [legendary]}}
        return wisp, patches, "legendary.actions[0].id: no matching legendary action binding"
    if case == "wrong legendary kind":
        return architect, {f"/legendary/actions/{index}/kind": other["kind"]}, binding
    if case == "wrong legendary id":
        return architect, {f"/legendary/actions/{index}/id": ENTOMB}, binding
    actives = architect["actives"]
    if case == "missing bound active":
        return architect, {"/actives": [active for active in actives if active["name"] != identifier]}, binding
    assert case == "duplicate bound active"
    active = next(active for active in actives if active["name"] == identifier)
    return architect, {"/actives": [*actives, active]}, binding
