import { sessionInitFixture, sessionLocation } from "./session-init-fixture";
import { receiveGameEvent } from "./use-game-events.receipt";
import { authStore } from "@/stores/auth-store";
import { test, expect, beforeEach } from "bun:test";
import { handleGameEvent, handleGameEventMessage } from "@/audio/game-event-handler";
import { panelStore } from "@/stores/panel-store";
import { characterStore } from "@/stores/character-store";
import { SAMPLE_CHARACTER, encode, resetStores } from "./use-game-events.helpers";

beforeEach(() => {
  resetStores();
  authStore.setState({ playerId: null, phase: "unauthenticated", token: null });
});

test("session_init populates panelStore characterDetail", () => {
  handleGameEvent(
    sessionInitFixture(
      {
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
      {
        inventory_revision: "0",
        location: sessionLocation({
          id: "guild",
          name: "Guild Hall",
          exits: { south: { destination: "market" } },
        }),
        quests: [],
        inventory: [],
      },
    ),
  );
  const detail = panelStore.getState().characterDetail;
  expect(detail).not.toBeNull();
  expect(detail!.race).toBe("Human");
  expect(detail!.attributes.strength).toBe(16);
  expect(detail!.ac).toBe(18);
  expect(detail!.proficiencies).toEqual(["athletics"]);
  expect(detail!.gold).toBe(50);
});

test("session_init populates panelStore characterDetail spells (top-level sibling)", () => {
  handleGameEvent(
    sessionInitFixture(
      { player_id: "p1", name: "Lyra", class: "mage" },
      {
        inventory_revision: "0",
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
      },
    ),
  );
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

test("session_init populates panelStore quests", () => {
  handleGameEvent(
    sessionInitFixture(
      { player_id: "p1", name: "Kael" },
      {
        inventory_revision: "0",
        location: null,
        quests: [
          {
            quest_id: "q1",
            quest_name: "Guild Initiation",
            scene_graph: [],
            current_stage: 1,
            stages: [
              {
                id: "s0",
                name: "Intro",
                objective: "Talk to NPC",
                completion_conditions: { type: "information" },
                on_complete: {},
              },
              {
                id: "s1",
                name: "Discovery",
                objective: "Find item",
                completion_conditions: { type: "information" },
                on_complete: {},
              },
            ],
            hints: ["Check the market", "Ask the barkeep"],
          },
        ],
        inventory: [],
      },
    ),
  );
  const quests = panelStore.getState().quests;
  expect(quests).toHaveLength(1);
  expect(quests[0].questName).toBe("Guild Initiation");
  expect(quests[0].stages[0].completed).toBe(true);
  expect(quests[0].stages[1].completed).toBe(false);
  expect(quests[0].hints).toEqual(["Check the market", "Ask the barkeep"]);
});

test("session_init populates panelStore map from location exits", () => {
  handleGameEvent(
    sessionInitFixture(
      { player_id: "p1", name: "Kael" },
      {
        inventory_revision: "0",
        location: sessionLocation({
          id: "guild",
          name: "Guild Hall",
          exits: { south: { destination: "market" }, east: { destination: "temple" } },
        }),
        quests: [],
        inventory: [],
        map_progress: [],
      },
    ),
  );
  const map = panelStore.getState().mapProgress;
  const guild = map.find((n) => n.locationId === "guild");
  expect(guild).toBeDefined();
  expect(guild!.visited).toBe(true);
  expect(guild!.connections).toContain("market");
  expect(guild!.connections).toContain("temple");
});

test("session_init populates map from map_progress array", () => {
  handleGameEvent(
    sessionInitFixture(
      { player_id: "p1", name: "Kael" },
      {
        inventory_revision: "0",
        location: sessionLocation({ id: "market", name: "Market", exits: {} }),
        quests: [],
        inventory: [],
        map_progress: [
          { location_id: "guild", connections: ["market"] },
          { location_id: "market", connections: ["guild", "temple"] },
        ],
      },
    ),
  );
  const map = panelStore.getState().mapProgress;
  expect(map.find((n) => n.locationId === "guild")?.visited).toBe(true);
  expect(map.find((n) => n.locationId === "market")).toEqual({
    locationId: "market",
    visited: true,
    connections: ["guild", "temple"],
  });
  expect(map.find((n) => n.locationId === "temple")?.visited).toBe(false);
});

test("inventory_updated routes committed full snapshots by owner and replaces empty", () => {
  authStore.setState({ playerId: "local" });
  handleGameEvent({
    type: "inventory_updated",
    player_id: "local",
    inventory_revision: "7",
    inventory: [
      {
        id: "wolf_pelt",
        name: "Wolf Pelt",
        type: "material",
        tainted: false,
        stolen_from: null,
        slot_info: { quantity: 3 },
      },
    ],
  });
  expect(panelStore.getState().inventory.map((i) => [i.name, i.quantity])).toEqual([
    ["Wolf Pelt", 3],
  ]);
  handleGameEvent({
    type: "inventory_updated",
    player_id: "other",
    inventory_revision: "8",
    inventory: [],
  });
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
  const inventory = [
    {
      id: "ore",
      name: "Iron Ore",
      type: "material",
      tainted: false,
      stolen_from: null,
      slot_info: { quantity: 4 },
    },
  ];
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
    inventory,
  });
  expect(panelStore.getState().inventory[0]?.quantity).toBe(4);
});

test("inventory_updated ignores a scoped snapshot before local identity is known", () => {
  authStore.setState({ playerId: null, phase: "unauthenticated", token: null });
  characterStore.getState().clear();
  handleGameEvent({
    type: "inventory_updated",
    player_id: "party-owner",
    inventory_revision: "1",
    inventory: [
      {
        id: "ore",
        name: "Ore",
        type: "material",
        tainted: false,
        stolen_from: null,
        slot_info: { quantity: 1 },
      },
    ],
  });
  expect(panelStore.getState().inventory).toEqual([]);
  receiveGameEvent({
    type: "inventory_updated",
    inventory: [
      {
        id: "ore",
        name: "Ore",
        type: "material",
        tainted: false,
        stolen_from: null,
        slot_info: { quantity: 1 },
      },
    ],
  });
  expect(panelStore.getState().inventory).toEqual([]);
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
  handleGameEvent(
    sessionInitFixture(
      {},
      {
        map_progress: [{ location_id: "market", connections: [] }],
        map_locations: [market, guild],
      },
    ),
  );
  handleGameEvent({
    type: "location_changed",
    previous_location: null,
    location_name: "Market Square",
    atmosphere: "",
    region: "",
    ambient_sounds: "",
    time_of_day: "day",
    connections: [],
    tags: [],
    new_location: "market",
    map_locations: [{ ...market, x: 300 }],
  });
  expect(panelStore.getState().mapLocations.get("market")?.x).toBe(300);
  expect(panelStore.getState().mapLocations.get("guild")?.x).toBe(200);
  handleGameEvent(sessionInitFixture());
  expect(panelStore.getState().mapProgress).toEqual([]);
  expect(panelStore.getState().mapLocations.size).toBe(0);
});
