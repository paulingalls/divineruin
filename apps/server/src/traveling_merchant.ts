import type { InventoryPool } from "@divineruin/shared";
import clock from "../../../content/world_clock.json";
import { ECONOMY_SIZES } from "./economy-settlement.ts";
import { asRecord, parseString } from "./parse-helpers.ts";

function parseFeatureIds(raw: unknown, field: string): Set<string> {
  if (!Array.isArray(raw) || raw.length < 2) {
    throw new Error(`${field} must contain at least two entries`);
  }
  const seen = new Set<string>();
  for (const [index, value] of raw.entries()) {
    const ctx = `${field}[${index}]`;
    const entry = asRecord(value, ctx);
    if (Object.keys(entry).length !== 2 || !("item_id" in entry) || !("road_story" in entry)) {
      throw new Error(`${ctx} must contain only item_id and road_story`);
    }
    const itemId = parseString(entry.item_id, `${ctx}.item_id`);
    const story = parseString(entry.road_story, `${ctx}.road_story`);
    if (!itemId.trim()) throw new Error(`${ctx}.item_id must be nonblank`);
    // eslint-disable-next-line no-control-regex -- Match Python's str.splitlines() boundaries.
    if (!story.trim() || /[\r\n\v\f\u001c-\u001e\u0085\u2028\u2029]/u.test(story)) {
      throw new Error(`${ctx}.road_story must be a nonblank single line`);
    }
    if (seen.has(itemId)) throw new Error(`${field} repeats item '${itemId}'`);
    seen.add(itemId);
  }
  return seen;
}

export function validateItinerary(
  npcId: string,
  npc: Record<string, unknown>,
  locations: ReadonlyMap<string, unknown>,
  itemIds: ReadonlySet<string>,
  pools: ReadonlyMap<string, InventoryPool>,
): void {
  if (!("itinerary" in npc)) return;
  const field = `npcs[${npcId}].itinerary`;
  const raw = asRecord(npc.itinerary, field);
  if (
    Object.keys(raw).length !== 2 ||
    !("arrival_weekdays" in raw) ||
    !("feature_rotation" in raw)
  ) {
    throw new Error(`${field} must contain only arrival_weekdays and feature_rotation`);
  }
  const days = raw.arrival_weekdays;
  if (!Array.isArray(days) || days.length !== 2 || !days.every(Number.isInteger)) {
    throw new Error(`${field}.arrival_weekdays must be two integers`);
  }
  const [first, second] = days as [number, number];
  const gap = second - first;
  if (first < 0 || second > 5 || gap < 3 || gap > 4) {
    throw new Error(
      `${field}.arrival_weekdays must fit two visits with an absent day between them`,
    );
  }
  if (npc.role_archetype !== "merchant_traveling" || npc.inventory_pool !== "general_supplies") {
    throw new Error(`${field} requires the traveling role and general_supplies pool`);
  }
  const slots = Object.entries(asRecord(npc.schedule, `${field} schedule`));
  if (slots.length !== 1) throw new Error(`${field} requires one schedule slot`);
  const [slot, locationId] = slots[0]!;
  const match = /^([0-9]{2}):([0-5][0-9])-([0-9]{2}):([0-5][0-9])$/.exec(slot);
  if (!match || typeof locationId !== "string" || !locationId) {
    throw new Error(`${field} requires an HH:MM-HH:MM schedule and location`);
  }
  const start = Number(match[1]) * 60 + Number(match[2]);
  const end = Number(match[3]) * 60 + Number(match[4]);
  if (start < clock.day_start_hour * 60 || start >= end || end > 24 * 60) {
    throw new Error(`${field} requires a daytime schedule from dawn through midnight`);
  }
  const ctx = `${field} schedule location ${locationId}`;
  const location = asRecord(locations.get(locationId), ctx);
  if (!ECONOMY_SIZES.some((size) => size === location.settlement_tier)) {
    throw new Error(`${ctx} must be a settlement`);
  }
  const rotationField = `${field}.feature_rotation`;
  const featureIds = parseFeatureIds(raw.feature_rotation, rotationField);
  const general = pools.get("general_supplies")!;
  const exotics = pools.get("exotic_goods")!;
  const ordinaryStock = new Set([
    ...general.tier_1_items,
    ...general.tier_2_items.map(({ item_id }) => item_id),
    ...exotics.tier_2_items.map(({ item_id }) => item_id),
  ]);
  for (const itemId of featureIds) {
    if (!itemIds.has(itemId))
      throw new Error(`${rotationField} references unknown item '${itemId}'`);
    if (ordinaryStock.has(itemId)) {
      throw new Error(`${rotationField} item '${itemId}' overlaps ordinary cart stock`);
    }
  }
}
