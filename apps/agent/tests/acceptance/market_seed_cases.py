"""Invalid market rows share one seed transaction with the boundary-value rows."""

from pathlib import Path

from acceptance.content_plan_state import read_catalog, write_catalog

PARENT = "fixture_market_bandits"
CHILD = "fixture_market_road"


def author_market_errors(content: Path) -> set[str]:
    events = read_catalog(content, "events")
    parent = next(row for row in events if row["id"] == PARENT)
    scripted = next(row for row in events if row["id"] == "fixture_bell_event")

    def event(identity: str, **market: object) -> dict:
        return {**parent, "id": identity, "market": {**parent["market"], **market}}

    missing_market = {key: value for key, value in parent.items() if key != "market"}
    missing_field = event("missing_field")
    del missing_field["market"]["recovery_line"]
    events.extend(
        [
            event("non_economic_parent", during=scripted["id"]),
            event("missing_parent", during="absent"),
            {**event("retired_parent"), "retired": {}},
            event("live_child", during="retired_parent"),
            event("self_cycle", during="self_cycle"),
            event("cycle_a", during="cycle_b"),
            event("cycle_b", during="cycle_a"),
            event("missing_region", regions=["absent"]),
            event("reversed_days", active_min_days=4, active_max_days=3),
            event("unknown_tag", multipliers={"unlisted": 1}),
            event("low_multiplier", multipliers={"travel": 0.49}),
            event("high_multiplier", multipliers={"travel": 3.01}),
            {**event("wrong_trigger"), "trigger": "scripted"},
            {**missing_market, "id": "missing_market"},
            {**scripted, "id": "scripted_market", "market": parent["market"]},
            {**event("bad_retirement"), "retired": True},
            missing_field,
            event("empty_regions", regions=[]),
            event("duplicate_regions", regions=["fixture_isle", "fixture_isle"]),
            event("empty_seasons", seasons=[]),
            event("duplicate_seasons", seasons=["winter", "winter"]),
            event("empty_parent", during=" "),
            event("extra_field", recovery=2),
            event("empty_multipliers", multipliers={}),
            event("low_chance", daily_chance=-0.01),
            event("high_chance", daily_chance=1.01),
            event("zero_min_days", active_min_days=0),
            event("zero_max_days", active_max_days=0),
            event("short_recovery", recovery_days=1),
            event("negative_cooldown", cooldown_days=-1),
            event("unknown_season", seasons=["monsoon"]),
            event("blank_line", active_line=" "),
            event("numbered_line", recovery_line="We've had 3 carts through."),
            event("low_boundary", daily_chance=0, multipliers={"travel": 0.5}, active_min_days=2, active_max_days=2),
            event("high_boundary", daily_chance=1, multipliers={"travel": 3}, active_min_days=2, active_max_days=2),
        ]
    )
    write_catalog(content, "events", events)
    items = read_catalog(content, "items")
    pools = read_catalog(content, "inventory_pools")
    stocked = {
        identity
        for pool in pools
        for identity in (
            *pool["tier_1_items"],
            *(row["item_id"] for tier in ("tier_2_items", "tier_3_items") for row in pool[tier]),
        )
    }
    item = next(row for row in items if row["id"] not in stocked)
    items.extend(
        [
            {**item, "id": "bad_market_item", "economic_tags": ["unlisted"]},
            {**item, "id": "empty_market_tags", "economic_tags": []},
            {**item, "id": "duplicate_market_tags", "economic_tags": ["travel", "travel"]},
        ]
    )
    write_catalog(content, "items", items)
    return EXPECTED_ERRORS | {
        f"events.json: scripted_market: /market: {parent['market']!r} should not be valid under {{}}"
    }


def assert_market_errors(output: str, expected: set[str]) -> None:
    diagnostics = [
        line.removeprefix("Validation FAILED: ")
        for line in output.splitlines()
        if line.removeprefix("Validation FAILED: ").startswith(("events.json: ", "items.json: "))
    ]
    assert sorted(diagnostics) == sorted(expected)


TAG_ENUM = (
    "'unlisted' is not one of ['healing', 'anti-hollow', 'divine', 'weapons', 'armor', 'food', "
    "'travel', 'luxury', 'crafting_material', 'imported', 'military']"
)
LINE_PATTERN = repr(r"^(?=.*\S)[^0-9\r\n]+$")
EXPECTED_ERRORS = {
    "items.json: bad_market_item: /economic_tags/0: " + TAG_ENUM,
    "items.json: empty_market_tags: /economic_tags: [] should be non-empty",
    "items.json: duplicate_market_tags: /economic_tags: ['travel', 'travel'] has non-unique elements",
    "events.json: unknown_tag: /market/multipliers: " + TAG_ENUM,
    "events.json: non_economic_parent: /market/during: event 'fixture_bell_event' is not economic",
    "events.json: missing_parent: /market/during: unknown events reference 'absent'",
    "events.json: live_child: /market/during: retired events reference 'retired_parent'",
    "events.json: self_cycle: /market/during: cyclic market dependency",
    "events.json: cycle_a: /market/during: cyclic market dependency",
    "events.json: cycle_b: /market/during: cyclic market dependency",
    "events.json: missing_region: /market/regions/0: unknown regions reference 'absent'",
    "events.json: reversed_days: /market/active_min_days: minimum active days exceeds maximum",
    "events.json: low_multiplier: /market/multipliers/travel: 0.49 is less than the minimum of 0.5",
    "events.json: high_multiplier: /market/multipliers/travel: 3.01 is greater than the maximum of 3",
    "events.json: wrong_trigger: /trigger: 'world_tick' was expected",
    "events.json: missing_market: /market: required property is missing",
    "events.json: bad_retirement: /retired: True is not of type 'object'",
    "events.json: missing_field: /market/recovery_line: required property is missing",
    "events.json: empty_regions: /market/regions: [] should be non-empty",
    "events.json: duplicate_regions: /market/regions: ['fixture_isle', 'fixture_isle'] has non-unique elements",
    "events.json: empty_seasons: /market/seasons: [] should be non-empty",
    "events.json: duplicate_seasons: /market/seasons: ['winter', 'winter'] has non-unique elements",
    "events.json: empty_parent: /market/during: ' ' does not match " + repr(r"\S"),
    "events.json: extra_field: /market/recovery: unknown property",
    "events.json: empty_multipliers: /market/multipliers: {} should be non-empty",
    "events.json: low_chance: /market/daily_chance: -0.01 is less than the minimum of 0",
    "events.json: high_chance: /market/daily_chance: 1.01 is greater than the maximum of 1",
    "events.json: zero_min_days: /market/active_min_days: 0 is less than the minimum of 1",
    "events.json: zero_max_days: /market/active_max_days: 0 is less than the minimum of 1",
    "events.json: short_recovery: /market/recovery_days: 1 is less than the minimum of 2",
    "events.json: negative_cooldown: /market/cooldown_days: -1 is less than the minimum of 0",
    "events.json: unknown_season: /market/seasons/0: unknown season 'monsoon'",
    "events.json: blank_line: /market/active_line: ' ' does not match " + LINE_PATTERN,
    'events.json: numbered_line: /market/recovery_line: "We\'ve had 3 carts through." does not match ' + LINE_PATTERN,
}
