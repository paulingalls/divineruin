import { shippedPackPendingFile } from "../../../packages/shared/fixtures/pack-file";
shippedPackPendingFile();

import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe, afterAll } from "bun:test";
import { parseItemRow, getItem, listItems, setItems } from "./items.ts";
import { TRACKED_IMAGE_DIR } from "./image-dir.ts";
import type { Item, ItemArtTemplate } from "@divineruin/shared";

const ITEMS_PATH = packFile("items.json");

async function loadItemsJson(): Promise<Record<string, unknown>[]> {
  const raw: unknown = await Bun.file(ITEMS_PATH).json();
  if (!Array.isArray(raw)) throw new Error("items.json is not an array");
  return raw as Record<string, unknown>[];
}

describe("items.json — parseItemRow conformance", () => {
  test("every entry parses and retains its authored art and tracked image", async () => {
    const items = await loadItemsJson();
    expect(items.length).toBeGreaterThan(0);
    for (const item of items) {
      const id = typeof item.id === "string" ? item.id : "<no-id>";
      const parsed = await parseItemRow(id, item);
      const art = item.art_template as ItemArtTemplate | undefined;
      expect(parsed.art_template, id).toEqual(art);
      if (!art) continue;
      if (art.asset_id) {
        expect(await Bun.file(`${TRACKED_IMAGE_DIR}/${art.asset_id}.png`).exists(), id).toBe(true);
      }
    }
  });

  test("every authored healing item preserves its amount", async () => {
    const rows = await loadItemsJson();
    for (const row of rows) {
      const id = row.id as string;
      const effects = row.effects as { type: string; amount?: string }[];
      if (effects.some((effect) => effect.type === "heal")) {
        expect((await parseItemRow(id, row)).effects).toEqual(effects);
      }
    }
  });

  test("the veil fragment carries quest-only metadata and zero value", async () => {
    const rows = await loadItemsJson();
    const row = rows.find((r) => r.id === "greyvale_veil_fragment");
    expect(row).toBeDefined();
    const item = await parseItemRow("greyvale_veil_fragment", row!);
    expect(item.type).toBe("quest_item");
    expect(item.tags).toContain("quest");
    expect(item.value_base).toBe(0);
    expect(item.quest_only).toBe(true);
  });

  test("first protection slice retains exact structured arrays", async () => {
    const rows = await loadItemsJson();
    const parsed = new Map(
      await Promise.all(
        rows.map(
          async (row) => [row.id as string, await parseItemRow(row.id as string, row)] as const,
        ),
      ),
    );
    expect(parsed.get("cloak_steppe_winds")?.effects[0]?.advantage_vs).toEqual(["prone", "push"]);
    expect(parsed.get("choirs_silence")?.effects[0]?.condition_immunities).toEqual([
      "charmed",
      "frightened",
    ]);
    expect(parsed.get("stillheart")?.effects[0]?.condition_immunities).toEqual(["charmed"]);
    expect(parsed.get("stillheart")?.effects[0]?.save_advantages).toEqual(["wisdom"]);
  });

  test("magic items have an audio cue and Thornridge is quest only", async () => {
    const items = await loadItemsJson();
    const magic = (await Promise.all(items.map((i) => parseItemRow(i.id as string, i)))).filter(
      (i) => i.tags.includes("magic"),
    );
    for (const m of magic) {
      expect(
        m.audio_cue,
        `magic item ${m.id} missing audio_cue (audio-first invariant)`,
      ).toBeTruthy();
    }
    const thornridge = magic.find((m) => m.id === "thornridges_stand");
    expect(thornridge?.quest_only).toBe(true);
  });

  test("no effects[] entry duplicates a structured damage_dice/ac (legacy copies stripped)", async () => {
    // Structured damage_dice (weapons) and ac (armor/shield) are the SSOT; a legacy
    // `damage`/`ac_bonus` copy inside effects[] would silently drift (debt 07e23821109d,
    // concern 60ea16c19dfc). A consumable's genuine effect.damage (no damage_dice, e.g.
    // holy_water) is NOT a duplication and is exempt — the invariant only forbids copying
    // a structured field's value into effects[].
    const items = await loadItemsJson();
    const offenders: string[] = [];
    for (const item of items) {
      const parsed = await parseItemRow(item.id as string, item);
      const effects = Array.isArray(item.effects)
        ? (item.effects as Record<string, unknown>[])
        : [];
      for (const eff of effects) {
        if ("damage" in eff && parsed.damage_dice !== undefined) {
          offenders.push(`${parsed.id}.effects[].damage`);
        }
        if ("ac_bonus" in eff && parsed.ac !== undefined) {
          offenders.push(`${parsed.id}.effects[].ac_bonus`);
        }
      }
    }
    expect(offenders, `legacy effect copies still present: ${offenders.join(", ")}`).toEqual([]);
  });
});

describe("items accessors — loadItems consumer chain", () => {
  async function loadParsedMap(): Promise<Map<string, Item>> {
    const items = await loadItemsJson();
    const map = new Map<string, Item>();
    for (const item of items)
      map.set(item.id as string, await parseItemRow(item.id as string, item));
    return map;
  }

  // items.ts is a process-shared cached module in Bun (test files run in one
  // process). Restore the default empty registry so a later no-DB test importing
  // getItem/listItems sees the startup state, not this catalog — no order coupling.
  afterAll(() => setItems(new Map()));

  test("getItem returns a populated item and listItems matches the loaded set", async () => {
    const map = await loadParsedMap();
    setItems(map);
    const sword = getItem("shortsword_basic");
    expect(sword).toBeDefined();
    expect(sword!.id).toBe("shortsword_basic");
    expect(sword!.type).toBe("weapon");
    expect(sword!.damage_dice).toBeDefined();
    expect(listItems()).toHaveLength(map.size);
    expect(new Set(listItems().map((i) => i.id))).toEqual(new Set(map.keys()));
  });

  test("getItem returns undefined for an unknown id", async () => {
    setItems(await loadParsedMap());
    expect(getItem("no_such_item_xyz")).toBeUndefined();
  });
});

test("weapon rows preserve their authored profile in the reader", async () => {
  const weapons = (await loadItemsJson()).filter((item) => item.type === "weapon");
  expect(weapons.length).toBeGreaterThan(0);
  for (const row of weapons) {
    const parsed = await parseItemRow(String(row.id), row);
    expect(parsed.weapon_category).toEqual(row.weapon_category as typeof parsed.weapon_category);
    expect(parsed.weapon_range).toEqual(row.weapon_range as typeof parsed.weapon_range);
    expect(parsed.weapon_kind).toEqual(row.weapon_kind as typeof parsed.weapon_kind);
    expect(parsed.damage_dice).toEqual(row.damage_dice as typeof parsed.damage_dice);
  }
});
