import { sessionInitFixture } from "./session-init-fixture";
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

const questMarkerPackets = process.env.DATA_CHANNEL_QUEST_MARKERS;

if (questMarkerPackets !== undefined)
  test("quest marker packets set each player's stage target", () => {
    const cases = JSON.parse(questMarkerPackets) as {
      player: string;
      quest: string;
      packets: object[];
      stage: string;
      room: string | null;
    }[];
    for (const { player, quest, packets, stage, room } of cases) {
      resetStores();
      authStore.setState({ playerId: player });
      for (const packet of packets) {
        handleGameEventMessage({ payload: encode(packet), from: { isAgent: true } } as Packet);
      }
      const state = panelStore.getState();
      const active = state.quests.find((row) => row.questId === quest && row.status === "active");
      expect(active).toBeDefined();
      const current = active?.stages[active.currentStage];
      expect(current?.id).toBe(stage);
      expect(current?.targetLocationId).toBe(room ?? undefined);
      if (room !== null) expect(state.mapLocations.get(room)).toBeDefined();
    }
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
    time_of_day: "morning",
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
