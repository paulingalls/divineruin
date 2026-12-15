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

test("dice_result pushes overlay to hudStore", () => {
  handleGameEvent({ type: "dice_result", roll: 14, modifier: 2, total: 16, success: true });
  const overlays = hudStore.getState().overlays;
  expect(overlays).toHaveLength(1);
  expect(overlays[0].type).toBe("dice_result");
  expect(overlays[0].payload.roll).toBe(14);
  expect(overlays[0].payload.success).toBe(true);
});

test("combat_ui_update sets combat state in hudStore", () => {
  handleGameEvent({
    type: "combat_ui_update",
    round: 2,
    combatants: [
      {
        id: "c1",
        name: "Kael",
        isAlly: true,
        hpCurrent: 20,
        hpMax: 30,
        tempHp: 0,
        conditions: [],
        isActive: true,
      },
    ],
  });
  const combat = hudStore.getState().combatState;
  expect(combat).not.toBeNull();
  expect(combat!.round).toBe(2);
  expect(combat!.combatants).toHaveLength(1);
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
  expect(combat.combatants[0].wildShape).toEqual({ name: "Grey Wolf", hpCurrent: 11, hpMax: 11 });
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

test("combat_ended clears hudStore combat state", () => {
  hudStore.getState().setCombatState({ round: 1, combatants: [] });
  handleGameEvent({ type: "combat_ended" });
  expect(hudStore.getState().combatState).toBeNull();
});

test("combat_ui_update filters out malformed combatants", () => {
  handleGameEvent({
    type: "combat_ui_update",
    round: 1,
    combatants: [
      {
        id: "c1",
        name: "Kael",
        isAlly: true,
        hpCurrent: 20,
        hpMax: 30,
        tempHp: 0,
        conditions: [],
        isActive: true,
      },
      null,
      { notAnId: true },
      "string",
    ],
  });
  const combat = hudStore.getState().combatState;
  expect(combat).not.toBeNull();
  expect(combat!.combatants).toHaveLength(1);
  expect(combat!.combatants[0].id).toBe("c1");
});

test("combat_ui_update preserves producer-shaped conditions through parseCombatant", () => {
  handleGameEvent({
    type: "combat_ui_update",
    round: 2,
    combatants: [
      {
        id: "player_1",
        name: "Kael",
        isAlly: true,
        hpCurrent: 25,
        hpMax: 25,
        tempHp: 0,
        conditions: [
          { type: "blessed", stacks: 1, source: "divine_bless" },
          { type: "frightened", stacks: 1, source: "shaman_aura" },
        ],
        isActive: true,
      },
    ],
  });
  const combat = hudStore.getState().combatState;
  expect(combat).not.toBeNull();
  expect(combat!.round).toBe(2);
  expect(combat!.combatants).toHaveLength(1);
  const conds = combat!.combatants[0].conditions;
  expect(conds).toHaveLength(2);
  expect(conds[0]).toEqual({ type: "blessed", stacks: 1, source: "divine_bless" });
  expect(conds[1]).toEqual({ type: "frightened", stacks: 1, source: "shaman_aura" });
});

test("combat_ui_update parseCombatant fails soft when isAlly is missing", () => {
  handleGameEvent({
    type: "combat_ui_update",
    round: 1,
    combatants: [
      {
        id: "goblin_1",
        name: "Goblin",
        // isAlly intentionally omitted
        hpCurrent: 7,
        hpMax: 7,
        tempHp: 0,
        conditions: [],
        isActive: false,
      },
    ],
  });
  const combat = hudStore.getState().combatState;
  expect(combat).not.toBeNull();
  expect(combat!.combatants).toHaveLength(1);
  const c = combat!.combatants[0];
  expect(c.id).toBe("goblin_1");
  expect(c.isAlly).toBe(false);
  expect(c.yielded).toBe(false);
  expect(c.hpCurrent).toBe(7);
});

test("item_acquired pushes overlay to hudStore", () => {
  handleGameEvent({
    type: "item_acquired",
    name: "Rusty Sword",
    description: "A worn blade",
    rarity: "common",
  });
  const overlays = hudStore.getState().overlays;
  expect(overlays).toHaveLength(1);
  expect(overlays[0].type).toBe("item_acquired");
  expect(overlays[0].payload.name).toBe("Rusty Sword");
  expect(overlays[0].payload.rarity).toBe("common");
});

test("item_acquired passes stats through to overlay payload", () => {
  handleGameEvent({
    type: "item_acquired",
    name: "Iron Shield",
    description: "Sturdy defense",
    rarity: "uncommon",
    stats: { defense: 5, weight: 3 },
  });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.payload.stats).toEqual({ defense: 5, weight: 3 });
});

test("item_acquired passes image_url through to overlay payload", () => {
  handleGameEvent({
    type: "item_acquired",
    name: "Shortsword",
    description: "A simple blade",
    rarity: "common",
    image_url: "/api/assets/images/img_abc123",
  });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.payload.image_url).toBe("/api/assets/images/img_abc123");
});

test("item_acquired without image_url has undefined image_url in payload", () => {
  handleGameEvent({
    type: "item_acquired",
    name: "Rations",
    description: "Food",
    rarity: "common",
  });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.payload.image_url).toBeUndefined();
});

test("item_acquired for the local player's own player_id fires the overlay", () => {
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "p1" });
  handleGameEvent({
    type: "item_acquired",
    name: "Rusty Sword",
    description: "A worn blade",
    rarity: "common",
    player_id: "p1",
  });
  expect(hudStore.getState().overlays).toHaveLength(1);
});

test("item_acquired for a different party member's player_id suppresses the overlay", () => {
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "p1" });
  handleGameEvent({
    type: "item_acquired",
    name: "Rusty Sword",
    description: "A worn blade",
    rarity: "common",
    player_id: "p2",
  });
  expect(hudStore.getState().overlays).toHaveLength(0);
});

test("item_acquired with no player_id fires the overlay (back-compat: solo / non-combat rewards)", () => {
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: "p1" });
  handleGameEvent({
    type: "item_acquired",
    name: "Rations",
    description: "Food",
    rarity: "common",
  });
  expect(hudStore.getState().overlays).toHaveLength(1);
});

test("quest_update pushes overlay and sets active objective", () => {
  handleGameEvent({
    type: "quest_update",
    quest_name: "Guild Initiation",
    objective: "Find the cartographer",
    status: "active",
  });
  const overlays = hudStore.getState().overlays;
  expect(overlays).toHaveLength(1);
  expect(overlays[0].type).toBe("quest_update");
  const obj = hudStore.getState().activeObjective;
  expect(obj).not.toBeNull();
  expect(obj!.questName).toBe("Guild Initiation");
  expect(obj!.objective).toBe("Find the cartographer");
});

test("quest_updated also pushes overlay (backward compat)", () => {
  handleGameEvent({
    type: "quest_updated",
    quest_name: "Old Quest",
    objective: "Do something",
  });
  expect(hudStore.getState().overlays).toHaveLength(1);
  expect(hudStore.getState().overlays[0].type).toBe("quest_update");
});

test("quest_update passes stageName through to overlay payload", () => {
  handleGameEvent({
    type: "quest_update",
    quest_name: "Guild Initiation",
    objective: "Find the cartographer",
    status: "active",
    stage_name: "Discovery",
  });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.payload.stageName).toBe("Discovery");
});

test("xp_awarded without a level-up pushes xp_toast overlay", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  handleGameEvent({ type: "xp_awarded", new_xp: 525, new_level: 3, amount: 75 });
  const overlays = hudStore.getState().overlays;
  expect(overlays).toHaveLength(1);
  expect(overlays[0].type).toBe("xp_toast");
  expect(overlays[0].payload.xpGained).toBe(75);
});

test("xp_awarded with leveled_up pushes level_up overlay", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  handleGameEvent({
    type: "xp_awarded",
    new_xp: 600,
    new_level: 4,
    amount: 150,
    leveled_up: true,
  });
  const overlays = hudStore.getState().overlays;
  expect(overlays).toHaveLength(1);
  expect(overlays[0].type).toBe("level_up");
  expect(overlays[0].payload.newLevel).toBe(4);
});

test("xp_awarded with leveled_up passes className from character store", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  handleGameEvent({
    type: "xp_awarded",
    new_xp: 600,
    new_level: 4,
    amount: 150,
    leveled_up: true,
  });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.payload.className).toBe("warrior");
});

test("dice_result schedules success stinger after delay", () => {
  const timers = captureTimers(() =>
    handleGameEvent({ type: "dice_result", roll: 14, total: 16, success: true }),
  );
  const stingerTimer = timers.find((t) => t.delay === DICE_STINGER_DELAY_MS);
  expect(stingerTimer).toBeDefined();
});

test("dice_result schedules fail stinger for failure", () => {
  const timers = captureTimers(() =>
    handleGameEvent({ type: "dice_result", roll: 3, total: 5, success: false }),
  );
  const stingerTimer = timers.find((t) => t.delay === DICE_STINGER_DELAY_MS);
  expect(stingerTimer).toBeDefined();
});

test("dice roll overlay TTL exceeds stinger delay", () => {
  expect(DICE_ROLL_TTL_MS).toBeGreaterThan(DICE_STINGER_DELAY_MS);
});

test("dice_result uses DICE_ROLL_TTL_MS", () => {
  handleGameEvent({ type: "dice_result", roll: 14, total: 16, success: true });
  const overlay = hudStore.getState().overlays[0];
  expect(overlay.ttl).toBe(DICE_ROLL_TTL_MS);
});

test("status_effect add creates status effect in hudStore", () => {
  handleGameEvent({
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
  handleGameEvent({ type: "status_effect", action: "remove", effect_id: "curse-1" });
  expect(hudStore.getState().statusEffects).toHaveLength(0);
});

test("divine_favor_changed pushes divine_favor overlay", () => {
  handleGameEvent({
    type: "divine_favor_changed",
    new_level: 25,
    max: 100,
    amount: 10,
    patron_id: "solwyn",
  });
  const overlays = hudStore.getState().overlays;
  expect(overlays).toHaveLength(1);
  expect(overlays[0].type).toBe("divine_favor");
  expect(overlays[0].payload.amount).toBe(10);
  expect(overlays[0].payload.patronId).toBe("solwyn");
});

test("divine_favor_changed with negative amount pushes divine_favor overlay", () => {
  handleGameEvent({
    type: "divine_favor_changed",
    new_level: 20,
    amount: -5,
  });
  const overlays = hudStore.getState().overlays;
  expect(overlays).toHaveLength(1);
  expect(overlays[0].type).toBe("divine_favor");
  expect(overlays[0].payload.amount).toBe(-5);
});

test("divine_favor_changed with zero amount does not push overlay", () => {
  handleGameEvent({
    type: "divine_favor_changed",
    new_level: 25,
    max: 100,
    amount: 0,
  });
  expect(hudStore.getState().overlays).toHaveLength(0);
});
