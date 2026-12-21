import type { LocationChanged, SessionInit } from "@divineruin/shared/wire/game_event";
import type { MapNode, MapPosition } from "@/stores/panel-store";

export function mapSessionProgress(rows: SessionInit["map_progress"]): MapNode[] {
  const nodes = new Map<string, MapNode>();
  for (const { location_id: id, connections } of rows) {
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
