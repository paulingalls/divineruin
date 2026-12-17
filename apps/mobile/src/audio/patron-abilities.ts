import validate, {
  type Tier,
  type Recharge,
  type Status,
  type State,
} from "@divineruin/shared/wire/patron_snapshot";
import type { DataChannelEvent } from "./game-event-parsing";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";

export interface PatronAbility {
  id: string;
  name: string;
  tier: Tier;
  recharge: Recharge;
  status: Status;
  eligible: boolean;
  available: boolean;
  spent: boolean;
  reason: string | null;
  state: State;
}
export interface PatronSnapshot {
  patron_revision: number;
  player_id: string;
  divine_favor: { patron: string; level: number; max: number } | null;
  abilities: PatronAbility[];
}
export function parsePatronSnapshot(value: unknown): PatronSnapshot {
  if (!validate(value)) {
    const issue = validate.errors?.[0];
    throw new Error(
      `wire/patron_snapshot.schema.json: ${issue?.instancePath || "/"}: ${issue?.message ?? "Invalid snapshot"}`,
    );
  }
  return value as PatronSnapshot;
}

export function acceptPatronSnapshot(value: unknown, eventType: string): PatronSnapshot | null {
  try {
    return parsePatronSnapshot(value);
  } catch (error) {
    console.error(
      `[game-events] Invalid ${eventType}:`,
      error instanceof Error ? error.message : error,
    );
    return null;
  }
}

export function rememberPatronSnapshot(snapshot: PatronSnapshot): PatronSnapshot {
  const previous = panelStore.getState().patronSnapshot;
  if (
    previous?.player_id === snapshot.player_id &&
    previous.patron_revision >= snapshot.patron_revision
  )
    return previous;
  panelStore.setState({ patronSnapshot: snapshot });
  return snapshot;
}

export function handlePatronAbilitiesUpdated(event: DataChannelEvent): void {
  const snapshot = acceptPatronSnapshot(event, event.type);
  const local = authStore.getState().playerId ?? characterStore.getState().character?.playerId;
  if (!snapshot || !local || snapshot.player_id !== local) return;
  const latest = rememberPatronSnapshot(snapshot);
  const detail = panelStore.getState().characterDetail;
  if (detail)
    panelStore.getState().setCharacterDetail({
      ...detail,
      divineFavor: latest.divine_favor,
      abilities: latest.abilities,
    });
}
