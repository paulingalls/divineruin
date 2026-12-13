import { beforeEach, describe, expect, mock, test } from "bun:test";
import {
  dbMockFactory,
  craftBounds,
  craftNarrator,
  resetMockDb,
  setQueryStubs,
  getCapturedQueries,
  makeRequest,
  controlCommit,
} from "./activities-test-mock.ts";

void mock.module("./db.ts", dbMockFactory);
const { handleCreateActivity } = await import("./activity_create.ts");
const { handleActivityDecision } = await import("./activities.ts");
const { setupRecipesFixture } = await import("./test-fixtures/recipes.ts");
const snapshotRows = [
  {
    inventory_revision: "7",
    item_id: "iron_ingot",
    item_data: null,
    material_data: { id: "iron_ingot", name: "Iron Ingot" },
    slot_data: { quantity: 2 },
  },
  {
    inventory_revision: "7",
    item_id: "sword",
    item_data: { id: "sword", name: "Sword", type: "weapon" },
    material_data: null,
    slot_data: { quantity: 1, equipped: true },
  },
];
function craftStubs() {
  setQueryStubs([
    { match: "FROM players", result: [{ workspace_access: ["field", "forge"] }] },
    { match: "FROM skill_advancement", result: [{ tier: "expert" }] },
    { match: "claim_activity_slot", result: [{ slot: "crafting" }] },
    craftBounds,
    craftNarrator,
    {
      match: "item_id IN",
      result: [
        {
          inventory_revision: "7",
          item_id: "iron_ingot",
          quantity: 3,
          tainted: false,
          stolen_from: null,
        },
        {
          inventory_revision: "7",
          item_id: "leather_strip",
          quantity: 1,
          tainted: false,
          stolen_from: null,
        },
      ],
    },
    { match: "LEFT JOIN items", result: snapshotRows },
  ]);
}
async function decisionStubs(overrides: Record<string, unknown> = {}) {
  craftStubs();
  expect((await create()).status).toBe(200);
  const insert = getCapturedQueries().find((query) =>
    query.sql.includes("INSERT INTO async_activities"),
  )!;
  const launch = insert.values[2] as Record<string, unknown>;
  const decision_options = [
    { id: "keep", label: "Keep it" },
    { id: "sell", label: "Sell it" },
  ];
  const outcome = {
    crafted_item_id: "sword",
    crafted_item_name: "Sword",
    tier: "success",
    bonus_property: null,
    flaw: null,
    materials_consumed: ["iron_ingot", "leather_strip"],
    materials_returned: [],
    narrative_context: {},
    decision_options,
    price_sp: 81,
    gold: 8.1,
  };
  resetMockDb();
  setQueryStubs([
    {
      match: "FROM async_activities",
      result: [
        {
          id: "craft",
          player_id: "owner",
          data: { ...launch, status: "resolved", decision_options, outcome, ...overrides },
        },
      ],
    },
    { match: "LEFT JOIN items", result: snapshotRows },
  ]);
}
beforeEach(() => {
  resetMockDb();
  setupRecipesFixture();
});
const create = () =>
  handleCreateActivity(
    makeRequest("POST", "/api/activities", {
      type: "crafting",
      parameters: { recipe_id: "iron_sword" },
    }),
    "owner",
  );
const decide = (choice = "keep", owner = "owner") =>
  handleActivityDecision(
    makeRequest("POST", "/api/activities/craft/decide", { decision_id: choice }),
    owner,
    "craft",
  );

describe("committed crafting inventory", () => {
  test.each(["creation", "keep"])("%s response waits for transaction commit", async (kind) => {
    let release!: () => void;
    const committed = new Promise<void>((r) => {
      release = r;
    });
    if (kind === "creation") craftStubs();
    else await decisionStubs();
    controlCommit(() => committed);
    let settled = false;
    const response = (kind === "creation" ? create() : decide()).then((r) => {
      settled = true;
      return r;
    });
    await Bun.sleep(10);
    expect(settled).toBe(false);
    release();
    expect(await (await response).json()).toMatchObject({
      player_id: "owner",
      inventory_revision: "7",
      inventory: expect.any(Array) as unknown,
    });
  });
  test.each(["creation", "keep"])("%s failed commit exposes no snapshot", async (kind) => {
    if (kind === "creation") craftStubs();
    else await decisionStubs();
    controlCommit(() => Promise.reject(new Error("commit rejected")));
    const res = await (kind === "creation" ? create() : decide());
    expect(res.status).toBe(500);
    expect(await res.json()).not.toHaveProperty("inventory");
  });
});
describe("handleActivityDecision inventory", () => {
  test.each(["in_progress", "collected"])("%s refuses grant and refresh", async (status) => {
    await decisionStubs({ status, ...(status === "collected" ? { decision: "keep" } : {}) });
    const res = await decide();
    expect(res.status).toBe(400);
    expect(await res.json()).not.toHaveProperty("inventory");
    expect(getCapturedQueries().some((q) => q.sql.includes("INSERT INTO player_inventory"))).toBe(
      false,
    );
  });
  test("wrong owner refuses grant and refresh", async () => {
    await decisionStubs();
    expect((await decide("keep", "other")).status).toBe(404);
    expect(getCapturedQueries().some((q) => q.sql.includes("INSERT INTO player_inventory"))).toBe(
      false,
    );
  });
  test("invalid choice refuses grant and refresh", async () => {
    await decisionStubs();
    expect((await decide("invalid")).status).toBe(400);
    expect(getCapturedQueries().some((q) => q.sql.includes("INSERT INTO player_inventory"))).toBe(
      false,
    );
  });
  test("crafted sale with no player row to credit fails before collecting", async () => {
    await decisionStubs();
    const res = await decide("sell");
    expect(res.status).toBe(500);
    expect(getCapturedQueries().some((q) => q.sql.includes("UPDATE players"))).toBe(true);
    expect(getCapturedQueries().some((q) => q.sql.includes("UPDATE async_activities"))).toBe(false);
  });
  test("a non-grant decision does not claim an inventory refresh", async () => {
    await decisionStubs({ decision_options: [{ id: "abandon", label: "Walk away" }] });
    const res = await decide("abandon");
    expect(res.status).toBe(200);
    expect(await res.json()).not.toHaveProperty("inventory");
    expect(getCapturedQueries().some((q) => q.sql.includes("INSERT INTO player_inventory"))).toBe(
      false,
    );
  });
});

test.each(["workspace", "materials"])(
  "refused %s craft exposes no refresh snapshot",
  async (reason) => {
    craftStubs();
    if (reason === "workspace")
      setQueryStubs([
        craftNarrator,
        { match: "FROM players", result: [{ workspace_access: ["field"] }] },
      ]);
    if (reason === "materials")
      setQueryStubs([
        { match: "FROM players", result: [{ workspace_access: ["field", "forge"] }] },
        { match: "claim_activity_slot", result: [{ slot: "crafting" }] },
        craftBounds,
        craftNarrator,
      ]);
    const res = await create();
    expect(res.status).toBe(400);
    expect(await res.json()).not.toHaveProperty("inventory");
    expect(getCapturedQueries().some((q) => q.sql.includes("LEFT JOIN items"))).toBe(false);
  },
);
