import { afterEach, beforeEach, expect, mock, spyOn, test } from "bun:test";
import {
  craftBounds,
  craftNarrator,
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
    { match: "LEFT JOIN items", result: [{ inventory_revision: "7", item_id: null }] },
    {
      match: "item_id IN",
      result: [
        { item_id: "iron_ingot", quantity: 1, tainted: false, stolen_from: null },
        { item_id: "leather_strip", quantity: 1, tainted: false, stolen_from: null },
      ],
    },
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
