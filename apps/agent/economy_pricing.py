"""Economy precision policy for runtime reads and transactional reseeds."""

import math

from sale_pricing import SALE_DISPOSITIONS
from world_schema import validate_world_row


def _validate_multiplier(raw: int | float, ctx: str, *, positive: bool = False) -> float:
    try:
        scaled = float(raw) * 10_000
    except OverflowError:
        scaled = math.inf
    if not math.isfinite(scaled):
        raise ValueError(f"{ctx} must be finite at basis-point precision")
    if (positive and scaled < 0.5) or abs(scaled - round(scaled)) >= 1e-9:
        raise ValueError(f"{ctx} must have at most 4 decimal places")
    return float(raw)


def parse_economy_pricing(data: dict) -> dict:
    validate_world_row("pricing", "pricing.json", "economy", data)
    ctx = "pricing[economy]"
    for field in ("silver_per_gold", "sale_rate", "crafted_sale_rate", "purchase_frontier_multiplier"):
        _validate_multiplier(data[field], f"{ctx}.{field}", positive=True)
    for field in ("disposition_multipliers", "purchase_disposition_multipliers"):
        for key, value in data[field].items():
            _validate_multiplier(value, f"{ctx}.{field}.{key}", positive=field == "purchase_disposition_multipliers")
    for disposition in SALE_DISPOSITIONS:
        field = f"{ctx}.sale_disposition_multipliers.{disposition}"
        multiplier = _validate_multiplier(data["sale_disposition_multipliers"][disposition], field, positive=True)
        # Both rounding implementations need the composed rate on a whole basis point.
        composed = data["sale_rate"] * multiplier
        validate_world_row(
            "pricing",
            "pricing.json",
            "economy",
            composed,
            definition="positiveRate",
            prefix=("sale_disposition_multipliers", disposition),
        )
        _validate_multiplier(composed, f"{field} * sale_rate", positive=True)
    for trait, value in data["merchant_gold_personality_multipliers"].items():
        field = f"{ctx}.merchant_gold_personality_multipliers.{trait}"
        if trait == "military":
            for kind, multiplier in value.items():
                _validate_multiplier(multiplier, f"{field}.{kind}", positive=True)
        else:
            _validate_multiplier(value, field, positive=True)
    for trait, row in data["stock_modifiers"].items():
        field = f"{ctx}.stock_modifiers.{trait}"
        quantity = row["quantity_multiplier"]
        if trait == "military":
            for pool, multiplier in quantity.items():
                _validate_multiplier(multiplier, f"{field}.quantity_multiplier.{pool}", positive=True)
        else:
            _validate_multiplier(quantity, f"{field}.quantity_multiplier", positive=True)
        _validate_multiplier(row["tier_3_chance_bonus"], f"{field}.tier_3_chance_bonus")
    return {**data, "repair_cost_sp": {rarity: int(cost) for rarity, cost in data["repair_cost_sp"].items()}}
