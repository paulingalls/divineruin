import validate, {
  eventSchemaSources,
  schemaSource,
  type GameEvent,
} from "@divineruin/shared/wire/game_event";
import type { ErrorObject } from "ajv";
import { wireIssue } from "./wire-diagnostic";
import type { InventorySnapshot } from "@divineruin/shared/wire/inventory_snapshot";
import type { InventoryItem } from "@/stores/panel-store";

export type DataChannelEvent = GameEvent;

const decoder = new TextDecoder();

export function parseInventoryItems(rawItems: InventorySnapshot["inventory"]): InventoryItem[] {
  return rawItems.map((raw) => ({
    id: raw.id,
    name: raw.name,
    type: raw.type,
    rarity: raw.rarity ?? "common",
    description: raw.description ?? "",
    weight: raw.weight ?? 0,
    effects: raw.effects ?? [],
    lore: raw.lore ?? "",
    value_base: raw.value_base ?? 0,
    quantity: raw.slot_info.quantity ?? 1,
    equipped: raw.slot_info.equipped ?? false,
    tainted: raw.tainted,
    stolen_from: raw.stolen_from,
    ...(raw.image_url !== undefined ? { imageUrl: raw.image_url } : {}),
  }));
}

export function extractExitConnections(exits: Record<string, unknown>): string[] {
  const connections: string[] = [];
  for (const exitData of Object.values(exits)) {
    if (typeof exitData === "string") {
      if (exitData) connections.push(exitData);
    } else if (exitData && typeof exitData === "object") {
      const dest = (exitData as Record<string, unknown>).destination;
      if (typeof dest === "string" && dest) connections.push(dest);
    }
  }
  return connections;
}

/** Maximum payload size for data channel messages (1 MB). */
export const MAX_EVENT_PAYLOAD_BYTES = 1_048_576;

function diagnosticSource(type: string, issue: ErrorObject): string {
  if (issue.schemaPath === "#/unevaluatedProperties") return schemaSource;
  let path = issue.instancePath;
  if (issue.keyword === "required" && typeof issue.params.missingProperty === "string") {
    path += `/${issue.params.missingProperty.replaceAll("~", "~0").replaceAll("/", "~1")}`;
  }
  const sources = Object.hasOwn(eventSchemaSources, type) ? eventSchemaSources[type] : undefined;
  return (
    sources?.find(([prefix]) => path === prefix || path.startsWith(`${prefix}/`))?.[1] ??
    schemaSource
  );
}

export function parseGameEvent(payload: Uint8Array): DataChannelEvent | null {
  if (payload.length > MAX_EVENT_PAYLOAD_BYTES) return null;
  let data: unknown;
  try {
    data = JSON.parse(decoder.decode(payload));
  } catch {
    console.warn("[game-events] Failed to parse message");
    return null;
  }
  if (validate(data)) return data;

  const discriminator = data && typeof data === "object" && "type" in data ? data.type : undefined;
  const type =
    typeof discriminator === "string" || discriminator === undefined
      ? String(discriminator)
      : JSON.stringify(discriminator);
  const errors = validate.errors ?? [];
  // A referenced payload explains a failed union more precisely than its envelope alternatives.
  const issue = errors.some((error) => error.keyword === "anyOf")
    ? (errors.find(
        (error) => error.keyword !== "anyOf" && diagnosticSource(type, error) !== schemaSource,
      ) ?? errors.at(0))
    : errors.at(0);
  const source = issue ? diagnosticSource(type, issue) : schemaSource;
  console.error(
    `[game-events] Invalid ${type}:`,
    wireIssue(source, { errors: issue ? [issue] : [] }),
  );
  return null;
}
