import { catalogCell } from "./release-context.ts";
import type { Item } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

const items = catalogCell<ReadonlyMap<string, Item>>("items", new Map());

export function getItem(id: string): Item | undefined {
  return items.get().get(id);
}

export function listItems(): Item[] {
  return Array.from(items.get().values());
}

export function setItems(map: ReadonlyMap<string, Item>): void {
  items.set(map);
}

export async function parseItemRow(id: string, raw: unknown): Promise<Item> {
  const data = await validateContentRow<Item>("items", "items.json", id, raw);
  const item: Item = {
    id,
    name: data.name,
    tier: data.tier,
    type: data.type,
    rarity: data.rarity,
    tags: data.tags,
    weight: data.weight,
    effects: data.effects,
    value_base: data.value_base,
  };
  if (data.description !== undefined) item.description = data.description;
  if (data.lore !== undefined) item.lore = data.lore;
  if (data.found_in !== undefined) item.found_in = data.found_in;
  if (data.value_modifiers !== undefined) item.value_modifiers = data.value_modifiers;
  if (data.durability_tier !== undefined) item.durability_tier = data.durability_tier;
  if (data.current_hits !== undefined) item.current_hits = data.current_hits;
  if (data.damage_dice !== undefined) item.damage_dice = data.damage_dice;
  if (data.damage_bonus !== undefined) item.damage_bonus = data.damage_bonus;
  if (data.properties !== undefined) item.properties = data.properties;
  if (data.ac !== undefined) item.ac = data.ac;
  if (data.armor_properties !== undefined) item.armor_properties = data.armor_properties;
  if (data.audio_cue !== undefined) item.audio_cue = data.audio_cue;
  if (data.quest_only !== undefined) item.quest_only = data.quest_only;
  if (item.type === "weapon") {
    item.weapon_category = data.weapon_category;
    item.weapon_range = data.weapon_range;
    item.weapon_kind = data.weapon_kind;
  } else if (data.subtype !== undefined) {
    item.subtype = data.subtype;
  }
  if (data.attunement !== undefined) {
    const attunement = data.attunement;
    item.attunement =
      attunement.kind === "class"
        ? { kind: "class", class: attunement.class }
        : { kind: attunement.kind };
  }
  if (data.art_template !== undefined) {
    const { template_id, vars, asset_id } = data.art_template;
    item.art_template =
      asset_id === undefined ? { template_id, vars } : { template_id, vars, asset_id };
  }
  return item;
}

export async function loadItems(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM items
  `;
  const map = new Map<string, Item>();
  for (const row of rows) {
    map.set(row.id, await parseItemRow(row.id, row.data));
  }
  items.set(map);
  console.log(`Loaded ${map.size} items`);
}
