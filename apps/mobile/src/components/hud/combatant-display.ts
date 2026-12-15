import type { CharacterSummary } from "@/stores/character-store";
import type { Combatant } from "@/stores/hud-store";

export function getCombatantDisplay({ name, hpCurrent, hpMax, tempHp }: Combatant) {
  return { name, hpCurrent, hpMax, tempHp };
}

export function getPersistentHpDisplay(character: CharacterSummary | null) {
  if (!character) return null;
  const { name, hpCurrent, hpMax, tempHp } = character;
  return { name, hpCurrent, hpMax, tempHp };
}
