import { test, expect, describe, beforeEach, mock } from "bun:test";
import {
  dbMockFactory,
  craftBounds,
  craftNarrator,
  setQueryStubs as setBaseQueryStubs,
  type QueryStub,
  resetMockDb,
  getCapturedQueries,
  makeRequest,
} from "./activities-test-mock.ts";
function setQueryStubs(stubs: QueryStub[]) {
  setBaseQueryStubs([
    ...stubs,
    craftBounds,
    craftNarrator,
    { match: "LEFT JOIN items", result: [{ inventory_revision: "7", item_id: null }] },
  ]);
}

void mock.module("./db.ts", dbMockFactory);

const { handleCreateActivity } = await import("./activity_create.ts");

const { setupTrainingConfigFixture } = await import("./test-fixtures/training-config.ts");
const { setupRecipesFixture } = await import("./test-fixtures/recipes.ts");

// Common stub fragments (matched by SQL substring, order-independent). Only
// row-returning queries need a stub; locks/deletes/inserts resolve to [].
const playerWithForgeAccess = {
  match: "FROM players",
  result: [{ workspace_access: ["field", "forge"] }],
};
const skillExpert = { match: "FROM skill_advancement", result: [{ tier: "expert" }] };
const slotClaim = { match: "claim_activity_slot", result: [{ slot: "crafting" }] };
beforeEach(() => {
  resetMockDb();
  setupTrainingConfigFixture();
  setupRecipesFixture();
});

describe("handleCreateActivity", () => {
  test("creates crafting activity", async () => {
    setQueryStubs([
      playerWithForgeAccess,
      skillExpert,
      slotClaim,
      {
        match: "item_id IN",
        result: [
          { item_id: "iron_ingot", quantity: 1, tainted: false, stolen_from: null },
          { item_id: "leather_strip", quantity: 1, tainted: false, stolen_from: null },
        ],
      },
    ]);

    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "iron_sword" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(200);
    const body = (await res.json()) as {
      activity_id: string;
      status: string;
      resolve_at_estimate: string;
    };
    expect(body.activity_id).toStartWith("activity_");
    expect(body.status).toBe("in_progress");
    expect(body.resolve_at_estimate).toBeTruthy();
  });

  test("captures resolution gate params on crafting create (story-005)", async () => {
    setQueryStubs([
      playerWithForgeAccess,
      skillExpert,
      slotClaim,
      {
        match: "item_id IN",
        result: [
          { item_id: "iron_ingot", quantity: 1, tainted: false, stolen_from: null },
          { item_id: "leather_strip", quantity: 1, tainted: false, stolen_from: null },
        ],
      },
    ]);

    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "iron_sword" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(200);

    const insert = getCapturedQueries().find((q) => q.sql.includes("INSERT INTO async_activities"));
    expect(insert).toBeDefined();
    const data = insert!.values[2] as { parameters: Record<string, unknown> };
    expect(data.parameters).toMatchObject({
      crafting_tier: "expert",
      tainted_materials: false,
    });
  });

  test.each([
    ["array", ["crafting"]],
    ["JSON string", '["crafting"]'],
  ])("persists trained for a proficient player with no row (%s)", async (_shape, proficiencies) => {
    setQueryStubs([
      {
        match: "data->'proficiencies'",
        result: [{ workspace_access: ["field"], proficiencies }],
      },
      slotClaim,
      {
        match: "item_id IN",
        result: [{ item_id: "herb_bundle", quantity: 1, tainted: false, stolen_from: null }],
      },
    ]);

    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "healing_poultice" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(200);

    const insert = getCapturedQueries().find((q) => q.sql.includes("INSERT INTO async_activities"));
    const data = insert!.values[2] as { parameters: Record<string, unknown> };
    expect(data.parameters.crafting_tier).toBe("trained");
  });

  test("persists an advancement row over crafting proficiency", async () => {
    setQueryStubs([
      {
        match: "data->'proficiencies'",
        result: [{ workspace_access: ["field"], proficiencies: ["crafting"] }],
      },
      skillExpert,
      slotClaim,
      {
        match: "item_id IN",
        result: [{ item_id: "herb_bundle", quantity: 1, tainted: false, stolen_from: null }],
      },
    ]);

    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "healing_poultice" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(200);

    const insert = getCapturedQueries().find((q) => q.sql.includes("INSERT INTO async_activities"));
    const data = insert!.values[2] as { parameters: Record<string, unknown> };
    expect(data.parameters.crafting_tier).toBe("expert");
  });

  test("an untrained row does not beat crafting proficiency", async () => {
    setQueryStubs([
      {
        match: "data->'proficiencies'",
        result: [{ workspace_access: ["field"], proficiencies: ["crafting"] }],
      },
      // The demotion happens in SQL, not in JS, so this stub answers ONLY a query that
      // has LOST the `tier <> 'untrained'` filter: it hands back the row the real DB
      // withholds. That is what makes the assertion below red if the filter is dropped —
      // do NOT relax this to a plain "FROM skill_advancement" match.
      {
        match: /FROM skill_advancement(?![\s\S]*tier <> 'untrained')/,
        result: [{ tier: "untrained" }],
      },
      slotClaim,
      {
        match: "item_id IN",
        result: [{ item_id: "herb_bundle", quantity: 1, tainted: false, stolen_from: null }],
      },
    ]);

    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "healing_poultice" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(200);

    const insert = getCapturedQueries().find((q) => q.sql.includes("INSERT INTO async_activities"));
    const data = insert!.values[2] as { parameters: Record<string, unknown> };
    expect(data.parameters.crafting_tier).toBe("trained");
  });

  test("persists untrained for a non-proficient player with no row", async () => {
    // healing_poultice is a FIELD recipe, so field-only access passes the story-006
    // workspace gate while still exercising the unrented/untrained capture defaults.
    setQueryStubs([
      {
        match: "data->'proficiencies'",
        result: [{ workspace_access: ["field"], proficiencies: [] }],
      },
      slotClaim,
      {
        match: "item_id IN",
        result: [{ item_id: "herb_bundle", quantity: 1, tainted: false, stolen_from: null }],
      },
    ]);

    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "healing_poultice" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(200);

    const insert = getCapturedQueries().find((q) => q.sql.includes("INSERT INTO async_activities"));
    const data = insert!.values[2] as { parameters: Record<string, unknown> };
    expect(data.parameters).toMatchObject({
      crafting_tier: "untrained",
    });
  });

  test("rejects missing type", async () => {
    const req = makeRequest("POST", "/api/activities", {});
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("type is required");
  });

  test("rejects invalid activity type", async () => {
    const req = makeRequest("POST", "/api/activities", { type: "fishing" });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("Invalid activity type");
  });

  test("rejects crafting without recipe_id", async () => {
    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: {},
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("recipe_id");
  });

  test("rejects unknown recipe", async () => {
    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "mithril_armor" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("Unknown recipe");
  });

  test("rejects missing materials", async () => {
    setQueryStubs([playerWithForgeAccess, skillExpert, slotClaim]);

    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "iron_sword" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("Insufficient material");
  });

  test("rejects when owned quantity is below the required quantity", async () => {
    setQueryStubs([
      playerWithForgeAccess,
      skillExpert,
      slotClaim,
      {
        match: "item_id IN",
        result: [
          { item_id: "iron_ingot", quantity: 1, tainted: false, stolen_from: null },
          { item_id: "leather_strip", quantity: 1, tainted: false, stolen_from: null },
        ],
      },
    ]);

    const req = makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "reinforced_shield" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("Insufficient material");
  });
});
