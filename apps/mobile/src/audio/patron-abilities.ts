import validate, {
  schemaSource,
  type PatronSnapshot,
} from "@divineruin/shared/wire/patron_snapshot";
import { wireIssue } from "@/audio/wire-diagnostic";
import type { DataChannelEvent } from "./game-event-parsing";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";

export function parsePatronSnapshot(value: unknown): PatronSnapshot {
  if (!validate(value)) {
    throw new Error(wireIssue(schemaSource, validate));
  }
  return value;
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
