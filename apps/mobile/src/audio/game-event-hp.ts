import type { CombatUiUpdate, HpChanged } from "@divineruin/shared/wire/game_event";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import { sessionStore } from "@/stores/session-store";

export function handleHpChanged(event: HpChanged): void {
  characterStore.getState().updateHp(event.current, event.max, event.temp_hp);
}

export function handleCombatHud(event: CombatUiUpdate): void {
  const { round, combatants } = event;
  hudStore.getState().setCombatState({ round, combatants });
  sessionStore.getState().setCombat(true);

  const character = characterStore.getState();
  if (!character.character) return;
  const playerId = character.character.playerId;
  const local = combatants.find((row) => row.id === playerId && row.isAlly);
  if (local) character.updateHp(local.hpCurrent, local.hpMax, local.tempHp);
}
