import type { CombatUiUpdate, HpChanged } from "@divineruin/shared/wire/game_event";
import { characterStore } from "@/stores/character-store";
import { hudStore, type Combatant } from "@/stores/hud-store";
import { sessionStore } from "@/stores/session-store";
import { parseCombatant } from "./game-event-parsing";

export function handleHpChanged(event: HpChanged): void {
  characterStore.getState().updateHp(event.current, event.max, event.temp_hp);
}

export function handleCombatHud(event: CombatUiUpdate): void {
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
