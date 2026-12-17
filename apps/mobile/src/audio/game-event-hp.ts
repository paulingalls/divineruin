import validate from "@divineruin/shared/wire/hp_changed";
import { characterStore } from "@/stores/character-store";
import { hudStore, type Combatant } from "@/stores/hud-store";
import { sessionStore } from "@/stores/session-store";
import { parseCombatant, type DataChannelEvent } from "./game-event-parsing";

export function handleHpChanged(event: DataChannelEvent): void {
  if (!validate(event)) {
    const issue = validate.errors?.[0];
    console.error(
      "[game-events] Invalid hp_changed:",
      `wire/hp_changed.schema.json: ${issue?.instancePath || "/"}: ${issue?.message ?? "Invalid HP update"}`,
    );
    return;
  }
  characterStore
    .getState()
    .updateHp(event.current as number, event.max as number, event.temp_hp as number);
}

export function handleCombatHud(event: DataChannelEvent): void {
  const rawCombatants = Array.isArray(event.combatants) ? (event.combatants as unknown[]) : [];
  const combatants = rawCombatants
    .map(parseCombatant)
    .filter((row): row is Combatant => row !== null);
  hudStore.getState().setCombatState({
    round: typeof event.round === "number" ? event.round : 1,
    combatants,
  });
  sessionStore.getState().setCombat(true);

  const character = characterStore.getState();
  if (!character.character) return;
  const playerId = character.character.playerId;
  const local = combatants.find((row) => row.id === playerId && row.isAlly);
  if (local) character.updateHp(local.hpCurrent, local.hpMax, local.tempHp);
}
