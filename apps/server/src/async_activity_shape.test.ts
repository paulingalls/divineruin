import { afterEach, beforeEach, expect, mock, spyOn, test } from "bun:test";
import {
  craftBounds,
  craftNarrator,
  materialsConsumed,
  dbMockFactory,
  getCapturedQueries,
  makeRequest,
  resetMockDb,
  setQueryStubs,
} from "./activities-test-mock.ts";
import { getRecipe, setRecipes } from "./recipes.ts";
import { setupRecipesFixture } from "./test-fixtures/recipes.ts";

void mock.module("./db.ts", dbMockFactory);
const { handleCreateActivity } = await import("./activity_create.ts");

beforeEach(() => {
  resetMockDb();
  setupRecipesFixture();
});

afterEach(() => {
  setupRecipesFixture();
});

test("a craft missing its result name fails before the activity insert", async () => {
  const recipe = getRecipe("iron_sword")!;
  const malformed = { ...recipe };
  Reflect.deleteProperty(malformed, "name");
  setRecipes(new Map([[recipe.id, malformed]]));
  setQueryStubs([
    { match: "FROM players", result: [{ workspace_access: ["forge"] }] },
    { match: "FROM skill_advancement", result: [{ tier: "expert" }] },
    { match: "claim_activity_slot", result: [{ slot: "crafting" }] },
    craftBounds,
    craftNarrator,
    {
      match: "inventory_snapshot",
      result: [{ snapshot: { player_id: "player_1", inventory_revision: "7", inventory: [] } }],
    },
    materialsConsumed,
  ]);

  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: recipe.id },
    });
    const response = await handleCreateActivity(req, "player_1");
    expect(response.status).toBe(500);
    expect(error.mock.calls.flat().map(String).join(" ")).toMatch(
      /async_activities: activity_[a-f0-9]+: \/parameters\/result_item_name/,
    );
    expect(
      getCapturedQueries().some((query) => query.sql.includes("INSERT INTO async_activities")),
    ).toBe(false);
  } finally {
    error.mockRestore();
  }
});
