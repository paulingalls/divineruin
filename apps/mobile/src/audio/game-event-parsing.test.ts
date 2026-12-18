import { test, expect } from "bun:test";
import { parseInventoryItems, parseRarity } from "./game-event-parsing";

test("parseInventoryItems shapes raw items with defaults", () => {
  const items = parseInventoryItems([
    {
      id: "i1",
      name: "Sword",
      type: "weapon",
      rarity: "rare",
      slot_info: { quantity: 2, equipped: true },
    },
  ]);
  expect(items).toHaveLength(1);
  expect(items[0].id).toBe("i1");
  expect(items[0].rarity).toBe("rare");
  expect(items[0].quantity).toBe(2);
  expect(items[0].equipped).toBe(true);
});

test("parseRarity falls back to common for unknown values", () => {
  expect(parseRarity("legendary")).toBe("legendary");
  expect(parseRarity("mythic")).toBe("common");
  expect(parseRarity(undefined)).toBe("common");
});
