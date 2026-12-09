import { authStore } from "@/stores/auth-store";
import { test, expect, beforeEach } from "bun:test";
import { handleGameEvent, handleGameEventMessage } from "@/audio/game-event-handler";
import { panelStore } from "@/stores/panel-store";
import { hudStore } from "@/stores/hud-store";
import { characterStore } from "@/stores/character-store";
import { SAMPLE_CHARACTER, encode, resetStores } from "./use-game-events.helpers";

beforeEach(() => {
  resetStores();
  authStore.setState({ playerId: null, phase: "unauthenticated", token: null });
});

test("quest_updated advances quest in panelStore", () => {
  panelStore.getState().setQuests([
    {
      questId: "greyvale_anomaly",
      questName: "The Greyvale Anomaly",
      type: "main",
      currentStage: 0,
      stages: [
        {
          id: "s0",
          name: "The Road North",
          objective: "Travel to Millhaven",
          completed: false,
          targetLocationId: "millhaven",
        },
        {
          id: "s1",
          name: "Something Wrong",
          objective: "Talk to residents",
          completed: false,
          targetLocationId: "millhaven",
        },
      ],
      hints: [],
      status: "active",
    },
  ]);

  handleGameEvent({
    type: "quest_updated",
    quest_id: "greyvale_anomaly",
    quest_name: "The Greyvale Anomaly",
    new_stage: 1,
    objective: "Talk to residents",
  });

  const quest = panelStore.getState().quests[0];
  expect(quest.currentStage).toBe(1);
  expect(quest.stages[0].completed).toBe(true);
  expect(quest.stages[1].completed).toBe(false);
});

test("quest_updated completion marks quest completed and clears the HUD objective", () => {
  panelStore.getState().setQuests([
    {
      questId: "greyvale_anomaly",
      questName: "The Greyvale Anomaly",
      type: "main",
      currentStage: 1,
      stages: [
        { id: "s0", name: "The Road North", objective: "Travel to Millhaven", completed: true },
        { id: "s1", name: "Confront the Anomaly", objective: "End it", completed: false },
      ],
      hints: [],
      status: "active",
    },
  ]);
  hudStore.getState().setActiveObjective({
    questName: "The Greyvale Anomaly",
    objective: "End it",
    updatedAt: 1,
  });

  // Completion payload: server sends completed:true (a 2-stage quest completes at new_stage=2)
  // with an empty objective — never a `status` field.
  handleGameEvent({
    type: "quest_updated",
    quest_id: "greyvale_anomaly",
    quest_name: "The Greyvale Anomaly",
    new_stage: 2,
    objective: "",
    completed: true,
  });

  const quest = panelStore.getState().quests[0];
  expect(quest.status).toBe("completed");
  expect(quest.currentStage).toBe(2);
  expect(quest.stages.every((s) => s.completed)).toBe(true);
  expect(hudStore.getState().activeObjective).toBeNull();
  expect(hudStore.getState().questObjectiveVisible).toBe(false);
});

test("inventory_updated does not crash without inventory array", () => {
  expect(() => handleGameEvent({ type: "inventory_updated" })).not.toThrow();
});

test("inventory_updated populates panelStore inventory", () => {
  handleGameEvent({
    type: "inventory_updated",
    inventory: [
      {
        id: "sword_1",
        name: "Steel Sword",
        type: "weapon",
        rarity: "common",
        description: "A blade",
        weight: 3,
        effects: [],
        lore: "",
        value_base: 25,
        slot_info: { quantity: 1, equipped: true },
      },
    ],
  });
  const inv = panelStore.getState().inventory;
  expect(inv).toHaveLength(1);
  expect(inv[0].name).toBe("Steel Sword");
  expect(inv[0].equipped).toBe(true);
});

test("session_init populates panelStore characterDetail", () => {
  handleGameEvent({
    type: "session_init",
    character: {
      player_id: "p1",
      name: "Kael",
      race: "Human",
      class: "warrior",
      level: 3,
      xp: 450,
      location_id: "guild",
      location_name: "Guild Hall",
      hp: { current: 25, max: 30 },
      attributes: {
        strength: 16,
        dexterity: 12,
        constitution: 14,
        intelligence: 10,
        wisdom: 11,
        charisma: 8,
      },
      ac: 18,
      proficiencies: ["athletics"],
      saving_throw_proficiencies: ["strength"],
      equipment: {
        main_hand: { name: "Sword" },
        armor: { name: "Chain Mail" },
        shield: null,
      },
      gold: 50,
    },
    location: { id: "guild", name: "Guild Hall", exits: { south: { destination: "market" } } },
    quests: [],
    inventory: [],
  });
  const detail = panelStore.getState().characterDetail;
  expect(detail).not.toBeNull();
  expect(detail!.race).toBe("Human");
  expect(detail!.attributes.strength).toBe(16);
  expect(detail!.ac).toBe(18);
  expect(detail!.proficiencies).toEqual(["athletics"]);
  expect(detail!.gold).toBe(50);
});

test("session_init populates panelStore characterDetail spells (top-level sibling)", () => {
  handleGameEvent({
    type: "session_init",
    character: { player_id: "p1", name: "Lyra", class: "mage" },
    // spells is a TOP-LEVEL sibling of character (flat-merged payload), not nested.
    spells: {
      core: [
        {
          spell_id: "arcane_bolt",
          name: "Arcane Bolt",
          spell_tier: "cantrip",
          focus_cost: 0,
          is_prepared: true,
        },
      ],
      learned: [
        {
          spell_id: "arcane_fireball",
          name: "Fireball",
          spell_tier: "major",
          focus_cost: 5,
          is_prepared: false,
        },
      ],
    },
    location: null,
    quests: [],
    inventory: [],
  });
  const detail = panelStore.getState().characterDetail;
  expect(detail).not.toBeNull();
  expect(detail!.spells?.core).toEqual([
    {
      spell_id: "arcane_bolt",
      name: "Arcane Bolt",
      spell_tier: "cantrip",
      focus_cost: 0,
      is_prepared: true,
    },
  ]);
  expect(detail!.spells?.learned[0].name).toBe("Fireball");
  expect(detail!.spells?.learned[0].is_prepared).toBe(false);
});

test("session_init without a spells sibling leaves spells undefined (no crash)", () => {
  handleGameEvent({
    type: "session_init",
    character: { player_id: "p1", name: "Kael" },
    location: null,
    quests: [],
    inventory: [],
  });
  expect(panelStore.getState().characterDetail!.spells).toBeUndefined();
});

test("session_init populates panelStore inventory", () => {
  handleGameEvent({
    type: "session_init",
    character: { player_id: "p1", name: "Kael" },
    location: null,
    quests: [],
    inventory: [
      {
        id: "item1",
        name: "Potion",
        type: "consumable",
        rarity: "common",
        description: "",
        weight: 1,
        effects: [],
        lore: "",
        value_base: 5,
        slot_info: { quantity: 3, equipped: false },
      },
    ],
  });
  const inv = panelStore.getState().inventory;
  expect(inv).toHaveLength(1);
  expect(inv[0].quantity).toBe(3);
  expect(inv[0].equipped).toBe(false);
});

test("session_init populates panelStore quests", () => {
  handleGameEvent({
    type: "session_init",
    character: { player_id: "p1", name: "Kael" },
    location: null,
    quests: [
      {
        quest_id: "q1",
        quest_name: "Guild Initiation",
        type: "main",
        current_stage: 1,
        stages: [
          { id: "s0", name: "Intro", objective: "Talk to NPC" },
          { id: "s1", name: "Discovery", objective: "Find item" },
        ],
        hints: ["Check the market", "Ask the barkeep"],
      },
    ],
    inventory: [],
  });
  const quests = panelStore.getState().quests;
  expect(quests).toHaveLength(1);
  expect(quests[0].questName).toBe("Guild Initiation");
  expect(quests[0].stages[0].completed).toBe(true);
  expect(quests[0].stages[1].completed).toBe(false);
  expect(quests[0].hints).toEqual(["Check the market", "Ask the barkeep"]);
});

test("session_init populates panelStore map from location exits", () => {
  handleGameEvent({
    type: "session_init",
    character: { player_id: "p1", name: "Kael" },
    location: {
      id: "guild",
      name: "Guild Hall",
      exits: { south: { destination: "market" }, east: { destination: "temple" } },
    },
    quests: [],
    inventory: [],
    map_progress: [],
  });
  const map = panelStore.getState().mapProgress;
  const guild = map.find((n) => n.locationId === "guild");
  expect(guild).toBeDefined();
  expect(guild!.visited).toBe(true);
  expect(guild!.connections).toContain("market");
  expect(guild!.connections).toContain("temple");
});

test("session_init populates map from map_progress array", () => {
  handleGameEvent({
    type: "session_init",
    character: { player_id: "p1", name: "Kael" },
    location: { id: "market", name: "Market", exits: {} },
    quests: [],
    inventory: [],
    map_progress: [
      { location_id: "guild", connections: ["market"] },
      { location_id: "market", connections: ["guild", "temple"] },
    ],
  });
  const map = panelStore.getState().mapProgress;
  expect(map.find((n) => n.locationId === "guild")?.visited).toBe(true);
  expect(map.find((n) => n.locationId === "market")).toEqual({
    locationId: "market",
    visited: true,
    connections: ["guild", "temple"],
  });
  expect(map.find((n) => n.locationId === "temple")?.visited).toBe(false);
});

test("location_changed adds visited location to panelStore map", () => {
  handleGameEvent({
    type: "location_changed",
    new_location: "market",
    location_name: "Market Square",
    connections: ["guild", "docks"],
  });
  const map = panelStore.getState().mapProgress;
  const market = map.find((n) => n.locationId === "market");
  expect(market).toBeDefined();
  expect(market!.visited).toBe(true);
  expect(market!.connections).toEqual(["guild", "docks"]);
});

test("inventory_updated routes committed full snapshots by owner and replaces empty", () => {
  authStore.setState({ playerId: "local" });
  handleGameEvent({
    type: "inventory_updated",
    player_id: "local",
    inventory_revision: "7",
    inventory: [
      { id: "wolf_pelt", name: "Wolf Pelt", type: "material", slot_info: { quantity: 3 } },
    ],
  });
  expect(panelStore.getState().inventory.map((i) => [i.name, i.quantity])).toEqual([
    ["Wolf Pelt", 3],
  ]);
  handleGameEvent({ type: "inventory_updated", player_id: "other", inventory: [] });
  expect(panelStore.getState().inventory).toHaveLength(1);
  handleGameEvent({
    type: "inventory_updated",
    player_id: "local",
    inventory_revision: "8",
    inventory: [],
  });
  expect(panelStore.getState().inventory).toEqual([]);
});

test("inventory_updated uses auth owner before character fallback", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  authStore.setState({ playerId: "auth-owner" });
  const inventory = [{ id: "ore", name: "Iron Ore", type: "material", slot_info: { quantity: 4 } }];
  handleGameEvent({
    type: "inventory_updated",
    player_id: SAMPLE_CHARACTER.playerId,
    inventory_revision: "8",
    inventory,
  });
  expect(panelStore.getState().inventory).toEqual([]);
  handleGameEvent({
    type: "inventory_updated",
    player_id: "auth-owner",
    inventory_revision: "7",
    inventory,
  });
  expect(panelStore.getState().inventory[0].quantity).toBe(4);
  authStore.setState({ playerId: null, phase: "unauthenticated", token: null });
  handleGameEvent({
    type: "inventory_updated",
    player_id: SAMPLE_CHARACTER.playerId,
    inventory_revision: "8",
    inventory: [],
  });
  expect(panelStore.getState().inventory).toEqual([]);
});

test("inventory_updated ignores a scoped snapshot before local identity is known", () => {
  authStore.setState({ playerId: null, phase: "unauthenticated", token: null });
  characterStore.getState().clear();
  handleGameEvent({
    type: "inventory_updated",
    player_id: "party-owner",
    inventory: [{ id: "ore", name: "Ore", slot_info: { quantity: 1 } }],
  });
  expect(panelStore.getState().inventory).toEqual([]);
  handleGameEvent({
    type: "inventory_updated",
    inventory: [{ id: "ore", name: "Ore", slot_info: { quantity: 1 } }],
  });
  expect(panelStore.getState().inventory.map((item) => item.id)).toEqual(["ore"]);
});

type Packet = Parameters<typeof handleGameEventMessage>[0];

const seededMapPackets = process.env.DATA_CHANNEL_MAP_PACKETS;

if (seededMapPackets !== undefined)
  test("seeded map packets place visible nodes", () => {
    const [initial, arrived, questUpdate] = JSON.parse(seededMapPackets) as [
      object,
      object,
      object,
    ];
    const town = "millhaven";
    const road = "greyvale_south_road";
    const distant = "greyvale_ruins_inner";
    handleGameEventMessage({ payload: encode(initial), from: { isAgent: true } } as Packet);
    const first = panelStore.getState();
    expect(first.mapProgress.find((node) => node.locationId === town)?.visited).toBe(false);
    expect(first.mapProgress.some((node) => node.locationId === distant)).toBe(false);
    expect(first.mapLocations.get(distant)).toBeDefined();
    expect(first.mapLocations.get(town)).toMatchObject({ x: 711, y: 622, label: "Millhaven" });

    handleGameEventMessage({ payload: encode(arrived), from: { isAgent: true } } as Packet);
    const after = panelStore.getState();
    expect(after.mapProgress.find((node) => node.locationId === town)?.visited).toBe(true);
    expect(after.mapProgress.find((node) => node.locationId === road)?.visited).toBe(true);
    expect(after.mapLocations.get(town)).toMatchObject({ x: 713, y: 622 });
    expect(after.mapLocations.get(road)).not.toEqual(after.mapLocations.get(town));
    handleGameEventMessage({ payload: encode(questUpdate), from: { isAgent: true } } as Packet);
    const state = panelStore.getState();
    const quest = state.quests.find((row) => row.questId === "greyvale_anomaly");
    expect(quest?.currentStage).toBe(1);
    expect(quest?.stages[1]?.targetLocationId).toBe(town);
    expect(state.mapLocations.get(town)?.x).toBe(713);
  });

test("revisiting refreshes positions and a new snapshot clears the previous map", () => {
  const market = { location_id: "market", x: 100, y: 100, label: "Market", region: "Accord" };
  const guild = { location_id: "guild", x: 200, y: 200, label: "Guild", region: "Accord" };
  handleGameEvent({
    type: "session_init",
    map_progress: [{ location_id: "market", connections: [] }],
    map_locations: [market, guild],
  });
  handleGameEvent({
    type: "location_changed",
    new_location: "market",
    map_locations: [{ ...market, x: 300 }],
  });
  expect(panelStore.getState().mapLocations.get("market")?.x).toBe(300);
  expect(panelStore.getState().mapLocations.get("guild")?.x).toBe(200);
  handleGameEvent({ type: "session_init", map_progress: [], map_locations: [] });
  expect(panelStore.getState().mapProgress).toEqual([]);
  expect(panelStore.getState().mapLocations.size).toBe(0);
});
