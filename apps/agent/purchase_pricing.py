from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Literal

from inventory_pools import InventoryPool
from merchant_purse import MerchantState

MAX_PURCHASE_MULTIPLIER = 3

PurchaseRefusal = Literal["not_sold_here", "out_of_stock", "insufficient_funds"]


@dataclass(frozen=True)
class PurchaseQuote:
    total_price_sp: int
    stock_count: int | None
    premium_sp: int = 0


def _half_up(amount: Fraction) -> int:
    return int(amount + Fraction(1, 2))


def purchase_price(
    base_sp: int,
    quantity: int,
    disposition: str,
    traits: tuple[str, ...],
    *,
    pricing: dict,
    market_multiplier: Fraction = Fraction(1),
) -> int:
    if type(base_sp) is not int or not 1 <= base_sp <= 2**53 - 1:
        raise ValueError("Purchase value_base must be a positive safe integer")
    if type(quantity) is not int or quantity < 1:
        raise ValueError("Purchase quantity must be a positive integer")
    multiplier = Fraction(str(pricing["purchase_disposition_multipliers"][disposition]))
    if "frontier" in traits:
        multiplier *= Fraction(str(pricing["purchase_frontier_multiplier"]))
    multiplier = min(Fraction(MAX_PURCHASE_MULTIPLIER), max(Fraction(1, 2), multiplier * market_multiplier))
    return _half_up(base_sp * quantity * multiplier)


def attempt_purchase(
    merchant: MerchantState,
    pool: InventoryPool,
    item: dict,
    quantity: int,
    disposition: str,
    traits: tuple[str, ...],
    *,
    balance_sp: Decimal,
    pricing: dict,
    traveling: bool = False,
    market_multiplier: Fraction = Fraction(1),
) -> PurchaseQuote | PurchaseRefusal:
    item_id = item["id"]
    unlimited = item_id in pool["tier_1_items"]
    finite = any(entry["item_id"] == item_id for entry in (*pool["tier_2_items"], *pool["tier_3_items"]))
    if not (unlimited or finite):
        return "not_sold_here"
    stock_count = None if unlimited else merchant["current_inventory"].get(item_id, 0)
    if stock_count is not None and stock_count < quantity:
        return "out_of_stock"
    base = item["value_base"]
    price = purchase_price(base, quantity, disposition, traits, pricing=pricing, market_multiplier=market_multiplier)
    charge = min(_half_up(Fraction(price * 11, 10)), MAX_PURCHASE_MULTIPLIER * base * quantity) if traveling else price
    if balance_sp < charge:
        return "insufficient_funds"
    return PurchaseQuote(charge, stock_count, charge - price)
