import { spawnSync } from "node:child_process";
import { type Page } from "@playwright/test";
import { test as authTest, queryDb } from "./auth.js";

export interface TestCharacter {
  playerId: string;
  name: string;
  race: string;
  className: string;
  level: number;
  locationId: string;
  locationName: string;
}

export const TEST_CHARACTER = {
  name: "Edrin Ashvale",
  race: "human",
  class: "warden",
  level: 3,
  xp: 450,
  location_id: "accord_hearthstone_tavern",
  hp: { current: 28, max: 32 },
  portrait_url: null,
};

function seedCharacter(playerId: string): TestCharacter {
  const result = spawnSync(
    "uv",
    [
      "run",
      "--frozen",
      "--project",
      "../apps/agent",
      "python",
      "fixtures/seed-character.py",
      playerId,
      JSON.stringify(TEST_CHARACTER),
    ],
    { encoding: "utf8" },
  );
  if (result.status !== 0) {
    throw new Error(`Could not seed character ${playerId}: ${result.error ?? result.stderr}`);
  }
  return {
    playerId,
    name: TEST_CHARACTER.name,
    race: TEST_CHARACTER.race,
    className: TEST_CHARACTER.class,
    level: TEST_CHARACTER.level,
    locationId: TEST_CHARACTER.location_id,
    locationName: "The Hearthstone Tavern",
  };
}

async function cleanupCharacterData(playerId: string): Promise<void> {
  try {
    await queryDb(`DELETE FROM async_activities WHERE player_id = $1`, [playerId]);
    await queryDb(`UPDATE players SET data = '{}'::jsonb WHERE player_id = $1`, [playerId]);
  } catch {
    // best-effort
  }
}

export const test = authTest.extend<
  {
    characterPage: Page;
    testCharacter: TestCharacter;
  },
  { seededCharacter: TestCharacter }
>({
  seededCharacter: [
    async ({ testUser }, use) => {
      const character = seedCharacter(testUser.playerId);
      await use(character);
      await cleanupCharacterData(testUser.playerId);
    },
    { scope: "worker" },
  ],

  testCharacter: async ({ seededCharacter }, use) => {
    await use(seededCharacter);
  },

  characterPage: async ({ authenticatedPage, seededCharacter: _ }, use) => {
    // authenticatedPage already has auth injected, and seededCharacter
    // ensures character data exists. Reload to pick up character.
    await authenticatedPage.goto("/");
    await authenticatedPage.waitForLoadState("domcontentloaded");
    await use(authenticatedPage);
  },
});

export { expect } from "@playwright/test";
export { queryDb };
