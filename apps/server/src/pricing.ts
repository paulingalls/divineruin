import type { Disposition } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

export interface EconomyPricing {
  repairCostSp: Record<string, number>;
  dispositionMultipliers: Record<string, number>;
  silverPerGold: number;
  saleRate: number;
  saleDispositionMultipliers: Record<SaleDisposition, number>;
  craftedSaleRate: number;
  purchaseDispositionMultipliers: Record<Disposition, number>;
  purchaseFrontierMultiplier: number;
  merchantGoldSp: Record<string, Record<string, number | null>>;
  merchantGoldPersonalityMultipliers: Record<string, number>;
  militaryMerchantGoldMultipliers: { arms: number; other: number };
}

export const SALE_DISPOSITIONS = ["unfriendly", "neutral", "friendly", "trusted"] as const;
type SaleDisposition = (typeof SALE_DISPOSITIONS)[number];

// Runtime-loaded singleton (populated by loadPricing at startup).
let pricing: EconomyPricing | undefined;

function getPricing(): EconomyPricing {
  if (pricing === undefined) {
    throw new Error("pricing not loaded — call loadPricing() at startup");
  }
  return pricing;
}

export function setPricing(p: EconomyPricing): void {
  pricing = p;
}

/** Base repair cost (silver) for an item rarity, or undefined if the rarity is unknown. */
export function repairCostSp(rarity: string): number | undefined {
  return getPricing().repairCostSp[rarity];
}

/** Disposition price multiplier (case-insensitive); absent => full price (1.0x). */
export function dispositionMultiplier(disposition: string): number {
  return getPricing().dispositionMultipliers[disposition.toLowerCase()] ?? 1.0;
}

/** Silver pieces per gold piece (currency conversion). */
export function silverPerGold(): number {
  return getPricing().silverPerGold;
}

export function wholeSilver(baseSp: number, multiplier: number, ...additional: number[]): number {
  if (!Number.isInteger(baseSp)) {
    throw new Error("base_sp must be a non-negative integer");
  }
  if (baseSp < 0) {
    throw new Error("base_sp must be a non-negative integer");
  }
  let basisPoints = BigInt(Math.round(multiplier * 10_000));
  let scale = 10_000n;
  for (const extra of additional) {
    basisPoints *= BigInt(Math.round(extra * 10_000));
    scale *= 10_000n;
  }
  const result = (2n * BigInt(baseSp) * basisPoints + scale) / (2n * scale);
  if (result > BigInt(Number.MAX_SAFE_INTEGER)) {
    throw new Error("whole-silver result exceeds Number.MAX_SAFE_INTEGER");
  }
  return Number(result);
}

interface PricingRow {
  repair_cost_sp: EconomyPricing["repairCostSp"];
  disposition_multipliers: EconomyPricing["dispositionMultipliers"];
  silver_per_gold: EconomyPricing["silverPerGold"];
  sale_rate: EconomyPricing["saleRate"];
  sale_disposition_multipliers: EconomyPricing["saleDispositionMultipliers"];
  crafted_sale_rate: EconomyPricing["craftedSaleRate"];
  purchase_disposition_multipliers: EconomyPricing["purchaseDispositionMultipliers"];
  purchase_frontier_multiplier: EconomyPricing["purchaseFrontierMultiplier"];
  merchant_gold_sp: EconomyPricing["merchantGoldSp"];
  merchant_gold_personality_multipliers: Record<
    string,
    number | { arms: number; other: number }
  > & {
    military: { arms: number; other: number };
  };
}

export async function parsePricingRow(raw: unknown): Promise<EconomyPricing> {
  const data = await validateContentRow<PricingRow>("pricing", "pricing.json", "economy", raw);
  const { military, ...traits } = data.merchant_gold_personality_multipliers;
  return {
    repairCostSp: data.repair_cost_sp,
    dispositionMultipliers: data.disposition_multipliers,
    silverPerGold: data.silver_per_gold,
    saleRate: data.sale_rate,
    saleDispositionMultipliers: data.sale_disposition_multipliers,
    craftedSaleRate: data.crafted_sale_rate,
    purchaseDispositionMultipliers: data.purchase_disposition_multipliers,
    purchaseFrontierMultiplier: data.purchase_frontier_multiplier,
    merchantGoldSp: data.merchant_gold_sp,
    merchantGoldPersonalityMultipliers: traits as Record<string, number>,
    militaryMerchantGoldMultipliers: military,
  };
}

export async function loadPricing(): Promise<void> {
  const rows = await sql<{ data: unknown }[]>`SELECT data FROM pricing WHERE id = 'economy'`;
  if (rows.length === 0) throw new Error("pricing: no 'economy' row in the pricing table");
  pricing = await parsePricingRow(rows[0]!.data);
  console.log("Loaded economy pricing");
}
