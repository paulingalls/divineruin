import { beforeEach, expect, test } from "bun:test";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { getCombatantDisplay, getPersistentHpDisplay } from "@/components/hud/combatant-display";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import wire from "../../../../packages/shared/fixtures/event_wire.json";
import { encode, resetStores, SAMPLE_CHARACTER } from "./use-game-events.helpers";

beforeEach(resetStores);

test.each([
  ["missing name", { name: undefined }],
  ["empty name", { name: "" }],
  ["non-number current HP", { hpCurrent: "11" }],
  ["non-number max HP", { hpMax: "11" }],
] as const)("the HUD shows ordinary HP for Wild Shape with %s", (_case, invalidField) => {
  const event = wire.events.wild_shape_combat;
  const [druid] = event.combatants;
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, name: druid.name });

  const malformed = { ...druid, wildShape: { ...druid.wildShape, ...invalidField } };
  handleGameEventMessage({
    payload: encode({ ...event, combatants: [malformed] }),
    from: { isAgent: true },
  } as Parameters<typeof handleGameEventMessage>[0]);

  const combat = hudStore.getState().combatState!;
  const [row] = combat.combatants;
  expect(row.id).toBe(druid.id);
  expect(row).not.toHaveProperty("wildShape");
  expect(getCombatantDisplay(row)).toEqual({ name: "Druid", hpCurrent: 18, hpMax: 30, tempHp: 2 });
  expect(getPersistentHpDisplay(characterStore.getState().character, combat)).toEqual({
    hpCurrent: 18,
    hpMax: 30,
    tempHp: 2,
  });
});
