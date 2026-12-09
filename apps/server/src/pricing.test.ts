import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { beforeEach, describe, expect, test } from "bun:test";

import {
  dispositionMultiplier,
  parsePricingRow,
  repairCostSp,
  setPricing,
  silverPerGold,
  wholeSilver,
} from "./pricing.ts";

const authoredPricing = (await Bun.file(packFile("pricing.json")).json()) as ({
  id: string;
  merchant_gold_personality_multipliers: Record<
    Exclude<
      (typeof import("@divineruin/shared").SETTLEMENT_PERSONALITY_VALUES)[number] | "trade_hub",
      "military"
    >,
    number
  > & { military: { arms: number; other: number } };
  stock_modifiers: Record<
    (typeof import("@divineruin/shared").SETTLEMENT_PERSONALITY_VALUES)[number] | "trade_hub",
    Record<string, unknown>
  >;
  merchant_gold_sp: Record<string, Record<string, number | null>> & { city: { general: number } };
} & Record<string, unknown>)[];

const { military, ...traits } = authoredPricing[0]!.merchant_gold_personality_multipliers;
const SALE = {
  stock_modifiers: authoredPricing[0]!.stock_modifiers,
  merchant_gold_sp: authoredPricing[0]!.merchant_gold_sp,
  merchant_gold_personality_multipliers: authoredPricing[0]!.merchant_gold_personality_multipliers,
  sale_rate: 0.5,
  crafted_sale_rate: 0.8,
  sale_disposition_multipliers: { unfriendly: 0.9, neutral: 1, friendly: 1.1, trusted: 1.2 },
};
const PURCHASE = {
  purchase_disposition_multipliers: {
    hostile: 1.2,
    unfriendly: 1.1,
    neutral: 1,
    friendly: 0.9,
    trusted: 0.8,
  },
  purchase_frontier_multiplier: 1.25,
};
const BASE = {
  ...PURCHASE,
  repair_cost_sp: { common: 2, uncommon: 10, rare: 50, legendary: 200 },
  disposition_multipliers: { friendly: 0.8, trusted: 0.6 },
  silver_per_gold: 10,
};

describe("economy pricing projection", () => {
  test("parses the authored economy row", async () => {
    expect(await parsePricingRow(authoredPricing[0])).toEqual({
      repairCostSp: BASE.repair_cost_sp,
      purchaseDispositionMultipliers: PURCHASE.purchase_disposition_multipliers,
      purchaseFrontierMultiplier: PURCHASE.purchase_frontier_multiplier,
      dispositionMultipliers: BASE.disposition_multipliers,
      silverPerGold: BASE.silver_per_gold,
      merchantGoldSp: SALE.merchant_gold_sp,
      merchantGoldPersonalityMultipliers: traits,
      militaryMerchantGoldMultipliers: military,
      saleRate: SALE.sale_rate,
      craftedSaleRate: SALE.crafted_sale_rate,
      saleDispositionMultipliers: SALE.sale_disposition_multipliers,
    });
  });
});

describe("wholeSilver", () => {
  test.each([
    [5, 0.9, 5, "rounds_half_up_5_times_0_9"],
    [45, 0.7, 32, "rounds_half_up_45_times_0_7"],
    [12, 0.8, 10, "rounds_half_up_12_times_0_8"],
    [2, 0.8, 2, "rounds_half_up_2_times_0_8"],
    [2, 0.6, 1, "rounds_half_up_2_times_0_6"],
  ])("rounds half up to whole silver: %s × %s -> %s (%s)", (baseSp, multiplier, expected) => {
    expect(wholeSilver(baseSp, multiplier)).toBe(expected);
  });

  test("rounds multiplier to basis points before pricing", () => {
    expect(wholeSilver(10_000, 0.89999999999995)).toBe(9_000);
  });

  test.each([-1, 2.5])("rejects invalid base %s", (baseSp) => {
    expect(() => wholeSilver(baseSp, 1)).toThrow("base_sp must be a non-negative integer");
  });

  test("rejects result above a safe integer", () => {
    expect(() => wholeSilver(Number.MAX_SAFE_INTEGER, 2)).toThrow(
      "whole-silver result exceeds Number.MAX_SAFE_INTEGER",
    );
  });
});

describe("getters", () => {
  beforeEach(async () => setPricing(await parsePricingRow(authoredPricing[0])));

  test("repairCostSp returns the rarity cost, undefined for unknown", () => {
    expect(repairCostSp("common")).toBe(2);
    expect(repairCostSp("legendary")).toBe(200);
    expect(repairCostSp("mythic")).toBeUndefined();
  });

  test("dispositionMultiplier: known value, 1.0 default, case-insensitive", () => {
    expect(dispositionMultiplier("friendly")).toBe(0.8);
    expect(dispositionMultiplier("trusted")).toBe(0.6);
    expect(dispositionMultiplier("Friendly")).toBe(0.8); // mirrors Python .lower()
    expect(dispositionMultiplier("neutral")).toBe(1.0); // absent => full price
  });

  test("silverPerGold returns the conversion rate", () => {
    expect(silverPerGold()).toBe(10);
  });
});
