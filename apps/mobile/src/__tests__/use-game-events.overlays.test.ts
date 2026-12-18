import { test, expect, beforeEach } from "bun:test";
import {
  handleGameEvent,
  handleGameEventMessage,
  DICE_STINGER_DELAY_MS,
  DICE_ROLL_TTL_MS,
} from "@/audio/game-event-handler";
import { getCombatantDisplay, getPersistentHpDisplay } from "@/components/hud/combatant-display";
import { getYieldDisplay } from "@/components/hud/yield-display";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import wire from "../../../../packages/shared/fixtures/event_wire.json";
import { SAMPLE_CHARACTER, captureTimers, encode, resetStores } from "./use-game-events.helpers";

beforeEach(resetStores);

const sendAgentEvent = (packet: object) =>
  handleGameEventMessage({
    payload: encode(packet),
    from: { isAgent: true },
  } as Parameters<typeof handleGameEventMessage>[0]);

test("dice_roll pushes overlay to hudStore", () => {
  handleGameEvent({
    type: "dice_roll",
    roll_type: "attack",
    roll: 14,
    modifier: 2,
    total: 16,
    success: true,
  });
  const overlays = hudStore.getState().overlays;
  expect(overlays).toHaveLength(1);
  expect(overlays[0].type).toBe("dice_result");
  expect(overlays[0].payload.roll).toBe(14);
  expect(overlays[0].payload.success).toBe(true);
});

test("the HUD reflects party yield and its end", () => {
  const event = wire.events.party_yield_combat;
  const [ally] = event.combatants;
  sendAgentEvent(event);
  const yielded = hudStore.getState().combatState!.combatants[0];
  expect(yielded.yielded).toBe(true);
  expect(getYieldDisplay(yielded)).toEqual({ label: "Yielded", icon: "flag-outline" });
  sendAgentEvent({ ...event, combatants: [{ ...ally, yielded: false }] });
  const standing = hudStore.getState().combatState!.combatants[0];
  expect(standing.yielded).toBe(false);
  expect(getYieldDisplay(standing)).toBeNull();
});

test("the HUD follows local Wild Shape HP until the form ends", () => {
  const event = wire.events.wild_shape_combat;
  const [{ wildShape, ...druid }] = event.combatants;
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, name: druid.name });

  sendAgentEvent(event);
  const combat = hudStore.getState().combatState!;
  const character = characterStore.getState().character!;
  expect(getCombatantDisplay(combat.combatants[0])).toEqual({
    name: "Grey Wolf",
    hpCurrent: 11,
    hpMax: 11,
    tempHp: 2,
  });
  expect(combat.combatants[0].wildShape).toEqual(wildShape);
  expect(getPersistentHpDisplay(character, combat)).toEqual({
    formName: "Grey Wolf",
    hpCurrent: 11,
    hpMax: 11,
    tempHp: 2,
  });
  expect(character).toMatchObject({ name: "Druid", hpCurrent: 18, hpMax: 30, tempHp: 2 });

  sendAgentEvent({
    ...event,
    combatants: [{ ...druid, wildShape: { ...wildShape, hpCurrent: 3 } }],
  });
  const damaged = hudStore.getState().combatState!;
  const shapedCharacter = characterStore.getState().character!;
  expect(getCombatantDisplay(damaged.combatants[0])).toEqual({
    name: "Grey Wolf",
    hpCurrent: 3,
    hpMax: 11,
    tempHp: 2,
  });
  expect(getPersistentHpDisplay(shapedCharacter, damaged)).toEqual({
    formName: "Grey Wolf",
    hpCurrent: 3,
    hpMax: 11,
    tempHp: 2,
  });
  expect(shapedCharacter).toMatchObject({ name: "Druid", hpCurrent: 18, hpMax: 30, tempHp: 2 });

  sendAgentEvent({ ...event, combatants: [{ ...druid, hpCurrent: 16 }] });
  const restored = hudStore.getState().combatState!;
  const restoredCharacter = characterStore.getState().character!;
  expect(getCombatantDisplay(restored.combatants[0])).toEqual({
    name: "Druid",
    hpCurrent: 16,
    hpMax: 30,
    tempHp: 2,
  });
  expect(getPersistentHpDisplay(restoredCharacter, restored)).toEqual({
    hpCurrent: 16,
    hpMax: 30,
    tempHp: 2,
  });
  expect(restoredCharacter).toMatchObject({ name: "Druid", hpCurrent: 16, hpMax: 30, tempHp: 2 });
});

test("persistent Wild Shape HP follows only the local allied row", () => {
  const event = wire.events.wild_shape_combat;
  const [druid] = event.combatants;
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);

  const ally = {
    ...druid,
    id: "other-druid",
    wildShape: { formId: "wild_boar", name: "Wild Boar", hpCurrent: 5, hpMax: 12 },
  };
  const enemy = {
    ...druid,
    isAlly: false,
    wildShape: { formId: "dire_bear", name: "Dire Bear", hpCurrent: 30, hpMax: 60 },
  };
  sendAgentEvent({ ...event, combatants: [ally, enemy, druid] });

  const combat = hudStore.getState().combatState!;
  expect(getPersistentHpDisplay(characterStore.getState().character, combat)).toEqual({
    formName: "Grey Wolf",
    hpCurrent: 11,
    hpMax: 11,
    tempHp: 2,
  });
  expect(getCombatantDisplay(combat.combatants[0])).toEqual({
    name: "Wild Boar",
    hpCurrent: 5,
    hpMax: 12,
    tempHp: 2,
  });
});

test("dice_roll schedules success stinger after delay", () => {
  const timers = captureTimers(() =>
    handleGameEvent({
      type: "dice_roll",
      roll_type: "attack",
      roll: 14,
      modifier: 2,
      total: 16,
      success: true,
    }),
  );
  const stingerTimer = timers.find((t) => t.delay === DICE_STINGER_DELAY_MS);
  expect(stingerTimer).toBeDefined();
});

test("dice_roll schedules fail stinger for failure", () => {
  const timers = captureTimers(() =>
    handleGameEvent({
      type: "dice_roll",
      roll_type: "attack",
      roll: 3,
      modifier: 2,
      total: 5,
      success: false,
    }),
  );
  const stingerTimer = timers.find((t) => t.delay === DICE_STINGER_DELAY_MS);
  expect(stingerTimer).toBeDefined();
});

test("dice roll overlay TTL exceeds stinger delay", () => {
  expect(DICE_ROLL_TTL_MS).toBeGreaterThan(DICE_STINGER_DELAY_MS);
});

test("dice_roll uses DICE_ROLL_TTL_MS", () => {
  handleGameEvent({
    type: "dice_roll",
    roll_type: "attack",
    roll: 14,
    modifier: 2,
    total: 16,
    success: true,
  });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.ttl).toBe(DICE_ROLL_TTL_MS);
});

test("status_effect add creates status effect in hudStore", () => {
  sendAgentEvent({
    type: "status_effect",
    action: "add",
    effect_id: "blessed-1",
    name: "Blessed",
    category: "buff",
  });
  expect(hudStore.getState().statusEffects).toHaveLength(1);
  expect(hudStore.getState().statusEffects[0].name).toBe("Blessed");
  expect(hudStore.getState().statusEffects[0].category).toBe("buff");
});

test("status_effect remove removes from hudStore", () => {
  hudStore.getState().addStatusEffect({ id: "curse-1", name: "Cursed", category: "debuff" });
  sendAgentEvent({ type: "status_effect", action: "remove", effect_id: "curse-1" });
  expect(hudStore.getState().statusEffects).toHaveLength(0);
});

test("divine_favor_changed with zero amount does not push overlay", () => {
  handleGameEvent({
    type: "divine_favor_changed",
    new_level: 25,
    max: 100,
    amount: 0,
    patron_id: "solwyn",
  });
  expect(hudStore.getState().overlays).toHaveLength(0);
});
