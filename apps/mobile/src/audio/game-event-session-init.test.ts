import { sessionInitFixture, sessionLocation } from "../__tests__/session-init-fixture";
import { test, expect, beforeEach } from "bun:test";
import { handleSessionInit } from "./game-event-session-init";
import { sessionStore } from "@/stores/session-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { resetStores } from "../__tests__/use-game-events.helpers";

beforeEach(resetStores);

test("handleSessionInit seeds character, location, inventory, and quests", () => {
  handleSessionInit(
    sessionInitFixture(
      {
        player_id: "player-1",
        name: "Kael",
        race: "human",
        class: "warrior",
        level: 3,
        xp: 450,
        location_id: "fixture_quay",
        location_name: "Spindle Quay",
        hp: { current: 25, max: 30 },
      },
      {
        inventory_revision: "1",
        location: sessionLocation({
          id: "fixture_quay",
          name: "Spindle Quay",
          atmosphere: "windworn",
          region: "fixture_isle",
          tags: ["settlement", "starting_area"],
          ambient_sounds: "harbor_quiet",
        }),
        inventory: [
          {
            id: "item-1",
            name: "Rusty Sword",
            type: "weapon",
            rarity: "common",
            slot_info: { quantity: 1, equipped: true },
            tainted: false,
            stolen_from: null,
          },
        ],
        quests: [
          {
            quest_id: "fixture_bell",
            quest_name: "The Tide Bell",
            scene_graph: [],
            current_stage: 1,
            stages: [
              {
                id: "fixture_find_bell",
                name: "Follow the Note",
                objective: "Reach Bell Cave.",
                completion_conditions: { type: "information" },
                on_complete: {},
              },
            ],
            hints: ["The note comes from below."],
          },
        ],
      },
    ),
  );

  const char = characterStore.getState().character;
  expect(char).not.toBeNull();
  expect(char!.playerId).toBe("player-1");
  expect(char!.name).toBe("Kael");
  expect(char!.level).toBe(3);
  expect(char!.hpCurrent).toBe(25);
  expect(char!.hpMax).toBe(30);

  const loc = sessionStore.getState().locationContext;
  expect(loc).not.toBeNull();
  expect(loc!.locationId).toBe("fixture_quay");
  expect(loc!.locationName).toBe("Spindle Quay");

  const inventory = panelStore.getState().inventory;
  expect(inventory).toHaveLength(1);
  expect(inventory[0].name).toBe("Rusty Sword");
  expect(inventory[0].equipped).toBe(true);

  const quests = panelStore.getState().quests;
  expect(quests).toHaveLength(1);
  expect(quests[0].questId).toBe("fixture_bell");
  expect(quests[0].stages[0].completed).toBe(true);
});

test("handleSessionInit seeds portrait store from portraits payload", () => {
  handleSessionInit(
    sessionInitFixture(
      { player_id: "p1", name: "Test", portrait_url: "/api/assets/player.png" },
      {
        inventory_revision: "1",
        location: null,
        quests: [],
        inventory: [],
        companion: { id: "fixture_rook", name: "Rook", voice_id: "FIXTURE_ROOK" },
        portraits: {
          companion: {
            primary: "/api/assets/companion.png",
            alert: "/api/assets/companion_alert.png",
          },
          npcs: {
            FIXTURE_GUIDE: {
              name: "Neri",
              url: "/api/assets/neri.png",
            },
          },
        },
      },
    ),
  );

  expect(portraitStore.getState().companionPrimaryUrl).toBe("/api/assets/companion.png");
  expect(portraitStore.getState().npcPortraitMap.FIXTURE_GUIDE).toEqual({
    name: "Neri",
    url: "/api/assets/neri.png",
  });
  expect(portraitStore.getState().playerPortraitUrl).toBe("/api/assets/player.png");
});

test("session_init records the companion identity", () => {
  handleSessionInit(
    sessionInitFixture(
      { player_id: "p1", name: "Test" },
      {
        inventory_revision: "1",
        location: null,
        quests: [],
        inventory: [],
        companion: { id: "fixture_kite", name: "Kite", voice_id: "FIXTURE_KITE" },
        portraits: { companion: null, npcs: {} },
      },
    ),
  );

  expect(portraitStore.getState().companionName).toBe("Kite");
  expect(portraitStore.getState().companionVoiceId).toBe("FIXTURE_KITE");
});

test("a null companion portrait clears the store rather than leaving the previous value", () => {
  // Falling through the typeof === "string" guard is how the previous companion's face
  // survives into the next player's HUD.
  portraitStore
    .getState()
    .setCompanionPortraits("/api/assets/stale.png", "/api/assets/stale_alert.png");

  handleSessionInit(
    sessionInitFixture(
      { player_id: "p1", name: "Test" },
      {
        inventory_revision: "1",
        location: null,
        quests: [],
        inventory: [],
        companion: { id: "fixture_kite", name: "Kite", voice_id: "FIXTURE_KITE" },
        portraits: { companion: null, npcs: {} },
      },
    ),
  );

  expect(portraitStore.getState().companionPrimaryUrl).toBeNull();
  expect(portraitStore.getState().companionAlertUrl).toBeNull();
});

test("a session_init with no companion clears a previously named one", () => {
  portraitStore.getState().setCompanionIdentity("Rook", "FIXTURE_ROOK");

  handleSessionInit(
    sessionInitFixture(
      { player_id: "p1", name: "Test" },
      {
        inventory_revision: "1",
        location: null,
        quests: [],
        inventory: [],
        companion: null,
        portraits: { companion: null, npcs: {} },
      },
    ),
  );

  expect(portraitStore.getState().companionName).toBeNull();
  expect(portraitStore.getState().companionVoiceId).toBeNull();
});
