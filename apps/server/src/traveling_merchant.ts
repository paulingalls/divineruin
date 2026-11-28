import clock from "../../../content/world_clock.json";
import { ECONOMY_SIZES } from "./economy-settlement.ts";
import { asRecord } from "./parse-helpers.ts";

export function validateItinerary(
  npcId: string,
  npc: Record<string, unknown>,
  locations: ReadonlyMap<string, unknown>,
): void {
  if (!("itinerary" in npc)) return;
  const field = `npcs[${npcId}].itinerary`;
  const raw = asRecord(npc.itinerary, field);
  if (Object.keys(raw).length !== 1 || !("arrival_weekdays" in raw)) {
    throw new Error(`${field} must contain only arrival_weekdays`);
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
  if (!match || match[0] !== slot || typeof locationId !== "string" || !locationId) {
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
}
