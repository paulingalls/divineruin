import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { beforeEach, describe, expect, mock, test } from "bun:test";

let mockCallHandler: (strings: TemplateStringsArray, ...values: unknown[]) => Promise<unknown[]>;
let lastQueryValues: unknown[] = [];

void mock.module("./db.ts", () => {
  const mockSql = Object.assign(
    (strings: TemplateStringsArray, ...values: unknown[]) => {
      lastQueryValues = values;
      return mockCallHandler(strings, ...values);
    },
    { close: () => Promise.resolve() },
  );
  return { sql: mockSql };
});

function setMockResults(...results: unknown[][]) {
  let callIndex = 0;
  mockCallHandler = () => {
    const result = results[callIndex] ?? [];
    callIndex++;
    return Promise.resolve(result);
  };
}

// items.ts is intentionally NOT mock.module'd: that mock is process-global in Bun
// and would leak a partial module (only getItem, no parseItemRow) into
// items-load.test.ts run in the same process. handleRepairQuote takes an injected
// getItemFn instead, so these tests control the item without touching the registry.
import type { Item } from "@divineruin/shared";

import { parsePricingRow, setPricing } from "./pricing.ts";

const pricingRows = (await Bun.file(packFile("pricing.json")).json()) as ({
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

let mockItem: Partial<Item> | undefined;
const stubGetItem = (_id: string): Item | undefined => mockItem as Item | undefined;

const { handleRepairQuote, repairQuote, resolveDisposition } = await import("./repair.ts");

// Seed the pricing singleton from the real pricing.json via the real
// parser, so this test and the Python parity test (test_pricing_queries.py) both
// derive from ONE source — no independently-hardcoded mirror to drift (story-011).
const ECONOMY_ROW = (pricingRows as { id: string }[]).find((r) => r.id === "economy");

function repairReq(itemId: string, npc?: string): Request {
  const q = npc === undefined ? "" : `?npc=${npc}`;
  return new Request(`http://localhost/api/repair/${itemId}${q}`);
}

beforeEach(async () => {
  setMockResults();
  mockItem = undefined;
  setPricing(await parsePricingRow(ECONOMY_ROW));
});

// repairQuote mirrors the Python durability.calculate_repair_cost +
// workspace.compute_rental_price so the REST quote == the agent tool's charge.
describe("repairQuote", () => {
  test("neutral pays the flat rarity sp value", () => {
    expect(repairQuote("common", "neutral")).toEqual({ available: true, priceSp: 2, reason: "" });
    expect(repairQuote("rare", "neutral").priceSp).toBe(50);
    expect(repairQuote("legendary", "neutral").priceSp).toBe(200);
  });

  test("friendly uncommon repair is exactly 8sp", () => {
    expect(repairQuote("uncommon", "friendly").priceSp).toBe(8);
  });

  test("friendly discount rounds away for common repair", () => {
    expect(repairQuote("common", "friendly").priceSp).toBe(2);
  });

  test("trusted common repair rounds to one silver", () => {
    expect(repairQuote("common", "trusted").priceSp).toBe(1);
  });

  test("legacy wary/cautious dispositions are retired (throw, non-canonical)", () => {
    expect(() => repairQuote("common", "cautious")).toThrow();
    expect(() => repairQuote("rare", "wary")).toThrow();
  });

  test("disposition is case-insensitive (mirrors Python .lower())", () => {
    expect(repairQuote("uncommon", "Friendly").priceSp).toBe(8);
    expect(repairQuote("rare", "NEUTRAL").priceSp).toBe(50);
    expect(repairQuote("rare", "UNFRIENDLY").available).toBe(false);
  });

  test("below Neutral refuses (unavailable, no charge)", () => {
    for (const disposition of ["unfriendly", "hostile"]) {
      const q = repairQuote("rare", disposition);
      expect(q.available).toBe(false);
      expect(q.priceSp).toBe(0);
      expect(q.reason).toBeTruthy();
    }
  });

  test("throws on unknown rarity or disposition", () => {
    expect(() => repairQuote("mythic", "neutral")).toThrow();
    expect(() => repairQuote("common", "smitten")).toThrow();
  });
});

describe("resolveDisposition", () => {
  test("returns the per-player standing when present", async () => {
    setMockResults([{ data: JSON.stringify({ disposition: "friendly" }) }]);
    expect(await resolveDisposition("grimjaw", "player_1")).toBe("friendly");
    expect(lastQueryValues).toEqual(["grimjaw", "player_1"]);
  });

  test("falls back to the NPC's default_disposition when no standing", async () => {
    setMockResults([], [{ data: { default_disposition: "unfriendly" } }]);
    expect(await resolveDisposition("grimjaw", "player_1")).toBe("unfriendly");
  });

  test("falls back to neutral when neither exists", async () => {
    setMockResults([], []);
    expect(await resolveDisposition("grimjaw", "player_1")).toBe("neutral");
  });
});

describe("handleRepairQuote", () => {
  test("prices a rare item at a neutral blacksmith (priceSp 50)", async () => {
    mockItem = { id: "blade_rare", rarity: "rare", durability_tier: "reinforced" };
    setMockResults([{ data: JSON.stringify({ disposition: "neutral" }) }]);
    const resp = await handleRepairQuote(
      repairReq("blade_rare", "grimjaw"),
      "player_1",
      "blade_rare",
      stubGetItem,
    );
    expect(resp.status).toBe(200);
    expect(await resp.json()).toEqual({
      itemId: "blade_rare",
      rarity: "rare",
      disposition: "neutral",
      available: true,
      priceSp: 50,
      reason: "",
    });
  });

  test("below-Neutral blacksmith refuses (available:false)", async () => {
    mockItem = { id: "blade_rare", rarity: "rare", durability_tier: "reinforced" };
    setMockResults([{ data: JSON.stringify({ disposition: "unfriendly" }) }]);
    const body = (await (
      await handleRepairQuote(
        repairReq("blade_rare", "grimjaw"),
        "player_1",
        "blade_rare",
        stubGetItem,
      )
    ).json()) as {
      available: boolean;
      priceSp: number;
    };
    expect(body.available).toBe(false);
    expect(body.priceSp).toBe(0);
  });

  test("404 on an unknown item", async () => {
    mockItem = undefined;
    const resp = await handleRepairQuote(
      repairReq("ghost", "grimjaw"),
      "player_1",
      "ghost",
      stubGetItem,
    );
    expect(resp.status).toBe(404);
  });

  test("400 on a non-durable item", async () => {
    mockItem = { id: "potion", rarity: "common" }; // no durability_tier
    const resp = await handleRepairQuote(
      repairReq("potion", "grimjaw"),
      "player_1",
      "potion",
      stubGetItem,
    );
    expect(resp.status).toBe(400);
  });

  test("400 when the npc query param is missing", async () => {
    mockItem = { id: "blade_rare", rarity: "rare", durability_tier: "reinforced" };
    const resp = await handleRepairQuote(
      repairReq("blade_rare"),
      "player_1",
      "blade_rare",
      stubGetItem,
    );
    expect(resp.status).toBe(400);
  });
});
