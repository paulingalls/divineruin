import { type Page } from "@playwright/test";
import { test as characterTest, type TestCharacter, TEST_CHARACTER } from "./character.js";

/** Mirrors DataChannelEvent from the mobile app — kept inline to avoid cross-project imports. */
export interface GameEvent {
  type: string;
  [key: string]: unknown;
}

export interface SessionPage {
  page: Page;
  enterFromHome: () => Promise<void>;
  injectEvent: (event: GameEvent) => Promise<void>;
  injectSessionInit: (overrides?: Record<string, unknown>) => Promise<void>;
  openPanel: (tab: string) => Promise<void>;
  closePanel: () => Promise<void>;
}

export const test = characterTest.extend<{
  sessionPage: SessionPage;
  testCharacter: TestCharacter;
}>({
  sessionPage: async ({ characterPage, testCharacter }, use) => {
    let inventorySnapshot: {
      player_id: string;
      inventory_revision: string;
      inventory: unknown[];
    } = { player_id: testCharacter.playerId, inventory_revision: "0", inventory: [] };
    // These HUD fixtures inject synthetic inventory; polling must read the same
    // authority. Real database refresh is exercised by session-inventory-refresh.
    await characterPage.route("**/api/inventory", async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      await route.fulfill({ json: inventorySnapshot });
    });
    await characterPage.goto("/session-test");

    // Wait for window.__DR to be exposed
    await characterPage.waitForFunction(() => typeof window.__DR?.injectPacket === "function");

    const enterFromHome = async () => {
      const enter = await characterPage.evaluateHandle(() => {
        const navigate = window.__DR!.navigate;
        navigate("/");
        return () => navigate("/session-test");
      });
      await characterPage
        .getByText(/ENTER AETHOS|Your story is about to begin/i)
        .first()
        .waitFor();
      await enter.evaluate((navigate) => navigate());
      await enter.dispose();
      await characterPage.waitForFunction(() => typeof window.__DR?.injectPacket === "function");
    };

    const injectEvent = async (event: GameEvent) => {
      await characterPage.evaluate((e) => {
        // Non-null: the fixture's waitForFunction above proves __DR is exposed.
        window.__DR!.injectPacket(Array.from(new TextEncoder().encode(JSON.stringify(e))));
      }, event);
      const character = event.character as { player_id?: unknown } | null | undefined;
      if (
        (event.type === "inventory_updated" || event.type === "session_init") &&
        event.player_id === testCharacter.playerId &&
        typeof event.inventory_revision === "string" &&
        /^(0|[1-9][0-9]*)$/.test(event.inventory_revision) &&
        Array.isArray(event.inventory) &&
        (event.type !== "session_init" ||
          typeof character?.player_id !== "string" ||
          character.player_id === testCharacter.playerId) &&
        BigInt(event.inventory_revision) > BigInt(inventorySnapshot.inventory_revision)
      ) {
        inventorySnapshot = {
          player_id: testCharacter.playerId,
          inventory_revision: event.inventory_revision,
          inventory: event.inventory,
        };
      }
    };

    const injectSessionInit = async (overrides?: Record<string, unknown>) => {
      const base: GameEvent = {
        type: "session_init",
        player_id: testCharacter.playerId,
        inventory_revision: "1",
        abilities: [],
        patron_revision: 0,
        map_progress: [],
        map_locations: [],
        portraits: { companion: null, npcs: {} },
        companion: null,
        spells: { core: [], learned: [] },
        character: {
          player_id: testCharacter.playerId,
          name: testCharacter.name,
          race: testCharacter.race,
          class: testCharacter.className,
          level: testCharacter.level,
          xp: TEST_CHARACTER.xp,
          temp_hp: 0,
          deity: null,
          portrait_url: null,
          divine_favor: null,
          location_id: testCharacter.locationId,
          location_name: testCharacter.locationName,
          hp: TEST_CHARACTER.hp,
          attributes: {
            strength: 14,
            dexterity: 12,
            constitution: 14,
            intelligence: 10,
            wisdom: 13,
            charisma: 8,
          },
          ac: 16,
          gold: 35,
          proficiencies: ["Athletics", "Survival"],
          saving_throw_proficiencies: ["Strength", "Constitution"],
          equipment: {
            main_hand: { name: "Iron Longsword" },
            armor: { name: "Chain Mail" },
            shield: null,
          },
        },
        location: {
          id: testCharacter.locationId,
          name: testCharacter.locationName,
          atmosphere: "warm hearth, murmured conversations",
          region: "Greyvale",
          tier: 1,
          district: "tavern",
          region_type: "city",
          terrain: "city",
          exits: {},
          corruption_level: 0,
          map_position: { x: 0, y: 0, label: testCharacter.locationName, region: "Greyvale" },
          tags: ["tavern", "safe"],
          ambient_sounds: "tavern_ambience",
        },
        world_state: { time: "evening" },
        inventory: [
          {
            id: "item_health_potion",
            name: "Health Potion",
            type: "consumable",
            rarity: "common",
            description: "Restores 2d4+2 hit points.",
            weight: 0.5,
            effects: [],
            lore: "",
            value_base: 50,
            tainted: false,
            stolen_from: null,
            slot_info: { quantity: 2, equipped: false },
          },
          {
            id: "item_iron_longsword",
            name: "Iron Longsword",
            type: "weapon",
            rarity: "common",
            description: "A sturdy iron blade.",
            weight: 3,
            effects: [],
            lore: "",
            value_base: 15,
            tainted: false,
            stolen_from: null,
            slot_info: { quantity: 1, equipped: true },
          },
        ],
        quests: [
          {
            quest_id: "q_missing_merchant",
            quest_name: "The Missing Merchant",
            current_stage: 0,
            stages: [
              {
                id: "stage_0",
                name: "Investigate",
                completion_conditions: {
                  type: "npc_interaction",
                  npc: "tavern_keeper",
                  topic: "missing_merchant",
                },
                on_complete: {},
                objective: "Ask around the tavern about the missing merchant.",
              },
              {
                id: "stage_1",
                name: "Search",
                completion_conditions: {
                  type: "location_reached",
                  location: "ashen_weald_entrance",
                },
                on_complete: {},
                objective: "Follow the trail into the Ashen Weald.",
                target_location_id: "ashen_weald_entrance",
              },
            ],
            scene_graph: [],
            hints: [],
          },
        ],
        ...overrides,
      };
      await injectEvent(base);
    };

    const openPanel = async (tab: string) => {
      await characterPage.evaluate((t) => {
        window.__DR!.openPanel(t);
      }, tab);
    };

    const closePanel = async () => {
      await characterPage.evaluate(() => {
        window.__DR!.closePanel();
      });
    };

    await use({
      page: characterPage,
      enterFromHome,
      injectEvent,
      injectSessionInit,
      openPanel,
      closePanel,
    });
  },
});

export { expect } from "@playwright/test";
