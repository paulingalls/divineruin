import validate from "@divineruin/shared/wire/inventory_snapshot";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";
import { parseInventoryItems } from "./game-event-parsing";

type InventorySnapshot = {
  player_id: string;
  inventory_revision: string;
  inventory: Record<string, unknown>[];
};

export function applyValidatedInventory(
  snapshot: InventorySnapshot,
  store: typeof panelStore = panelStore,
): void {
  store
    .getState()
    .acceptInventory(
      snapshot.player_id,
      snapshot.inventory_revision,
      parseInventoryItems(snapshot.inventory),
    );
}

export function admitRoomInventory(
  value: unknown,
  localPlayerId: string | null | undefined,
  eventType: string,
): InventorySnapshot | null {
  try {
    const snapshot = parseInventorySnapshot(value);
    return snapshot.player_id === localPlayerId ? snapshot : null;
  } catch (error) {
    console.error(
      `[game-events] Invalid ${eventType}:`,
      error instanceof Error ? error.message : error,
    );
    return null;
  }
}

export function applyInventorySnapshot(
  event: unknown,
  localPlayerId = authStore.getState().playerId ?? characterStore.getState().character?.playerId,
  store: typeof panelStore = panelStore,
): void {
  const snapshot = admitRoomInventory(event, localPlayerId, "inventory_updated");
  if (snapshot) applyValidatedInventory(snapshot, store);
}

let authGeneration = 0;
authStore.subscribe((state, previous) => {
  if (
    state.playerId !== previous.playerId ||
    state.token !== previous.token ||
    state.phase !== previous.phase
  )
    authGeneration++;
});

export function inventoryRequestContext() {
  const { playerId, token } = authStore.getState();
  return { playerId, token, authGeneration, generation: panelStore.getState().inventoryGeneration };
}

export function isInventoryRequestCurrent(
  context: ReturnType<typeof inventoryRequestContext>,
): boolean {
  return context.authGeneration === authGeneration;
}

function parseInventorySnapshot(value: unknown): InventorySnapshot {
  if (!validate(value)) {
    const issue = validate.errors?.[0];
    throw new Error(
      `wire/inventory_snapshot.schema.json: ${issue?.instancePath || "/"}: ${issue?.message ?? "Invalid inventory snapshot"}`,
    );
  }
  return value as InventorySnapshot;
}

export function parseHttpInventory(
  value: unknown,
  playerId: string | null | undefined,
): InventorySnapshot {
  const snapshot = parseInventorySnapshot(value);
  if (snapshot.player_id !== playerId)
    throw new Error("Inventory snapshot owner does not match local player");
  return snapshot;
}

export function applyMutationInventory(
  value: unknown,
  context: ReturnType<typeof inventoryRequestContext>,
  required = false,
): void {
  if (!isInventoryRequestCurrent(context)) return;
  const data = value as Record<string, unknown>;
  if (!("inventory" in data)) {
    if (required) throw new Error("Missing committed inventory snapshot");
    return;
  }
  const snapshot = parseHttpInventory(data, context.playerId);
  const before = panelStore.getState().inventoryGeneration;
  applyValidatedInventory(snapshot);
  if (before !== context.generation && panelStore.getState().inventoryGeneration === before)
    panelStore.getState().requestInventoryRefresh();
  panelStore.getState().setInventoryRefreshError(null);
}
