import type { CharacterSummary } from "@/stores/character-store";
import type { Combatant, CombatTrackerState } from "@/stores/hud-store";

export function getCombatantDisplay(combatant: Combatant) {
  const { name, hpCurrent, hpMax } = combatant.wildShape ?? combatant;
  return { name, hpCurrent, hpMax, tempHp: combatant.tempHp };
}

export function getPersistentHpDisplay(
  character: CharacterSummary | null,
  combatState: CombatTrackerState | null,
) {
  if (!character) return null;
  const { playerId, tempHp } = character;
  const local = combatState?.combatants.find((row) => row.id === playerId && row.isAlly);
  if (local?.wildShape) {
    const { name, hpCurrent, hpMax } = getCombatantDisplay(local);
    return { formName: name, hpCurrent, hpMax, tempHp };
  }
  return { hpCurrent: character.hpCurrent, hpMax: character.hpMax, tempHp };
}
