import type { LocationChanged } from "@divineruin/shared/wire/game_event";
import type { MapNode, MapPosition } from "@/stores/panel-store";

export function parseMapLocations(raw: unknown): Map<string, MapPosition> {
  const positions = new Map<string, MapPosition>();
  if (!Array.isArray(raw)) return positions;
  for (const entry of raw as unknown[]) {
    if (!entry || typeof entry !== "object") continue;
    const { location_id: id, x, y, label, region } = entry as Record<string, unknown>;
    if (
      typeof id === "string" &&
      typeof x === "number" &&
      typeof y === "number" &&
      typeof label === "string" &&
      typeof region === "string"
    ) {
      positions.set(id, { x, y, label, region });
    }
  }
  return positions;
}

export function parseMapProgress(raw: unknown): MapNode[] {
  const nodes = new Map<string, MapNode>();
  if (!Array.isArray(raw)) return [];
  for (const entry of raw as unknown[]) {
    if (!entry || typeof entry !== "object") continue;
    const { location_id: id, connections: rawConnections } = entry as Record<string, unknown>;
    if (typeof id !== "string") continue;
    const connections = Array.isArray(rawConnections)
      ? (rawConnections as unknown[]).filter((connection) => typeof connection === "string")
      : [];
    nodes.set(id, { locationId: id, visited: true, connections });
    for (const connection of connections) {
      if (!nodes.has(connection)) {
        nodes.set(connection, { locationId: connection, visited: false, connections: [] });
      }
    }
  }
  return [...nodes.values()];
}

export function mapAdmittedLocations(
  rows: LocationChanged["map_locations"],
): Map<string, MapPosition> {
  return new Map(
    rows.map(({ location_id, x, y, label, region }) => [location_id, { x, y, label, region }]),
  );
}
