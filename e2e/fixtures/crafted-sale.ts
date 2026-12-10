import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { promisify } from "node:util";
import { setTimeout as delay } from "node:timers/promises";
import { expect } from "@playwright/test";
import cases from "../../packages/shared/fixtures/sale-price-cases.json" with { type: "json" };
import { queryDb, type TestUser } from "./auth.js";
import { API_ORIGIN } from "../ports.js";

const runPython = promisify(execFile);
const fixtureArgs = ["run", "--project", "../apps/agent", "python", "fixtures/crafted-sale.py"];

export const startingGold = 2.5;

export async function playerData(playerId: string) {
  const [{ data }] = await queryDb<{ data: Record<string, unknown> }>(
    "SELECT data FROM players WHERE player_id=$1",
    [playerId],
  );
  return data;
}

export async function startActivity(
  user: TestUser,
  type: string,
  parameters: Record<string, unknown>,
) {
  const response = await fetch(`${API_ORIGIN}/api/activities`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${user.token}` },
    body: JSON.stringify({ type, parameters }),
  });
  expect(response.ok, await response.clone().text()).toBe(true);
  return ((await response.json()) as { activity_id: string }).activity_id;
}

export async function queueCraft(user: TestUser, recipeId: string) {
  const [{ data: recipe }] = await queryDb<{
    data: { workspace_required: string; materials: { material_id: string; quantity: number }[] };
  }>("SELECT data FROM recipes WHERE id=$1", [recipeId]);
  await queryDb(
    "INSERT INTO player_known_recipes(player_id,recipe_id,learned_via) VALUES($1,$2,'fixture') ON CONFLICT DO NOTHING",
    [user.playerId, recipeId],
  );
  for (const material of recipe.materials) {
    await queryDb(
      `INSERT INTO player_inventory(player_id,item_id,data,tainted,stolen_from)
       VALUES($1,$2,jsonb_build_object('quantity',$3::int),false,NULL)
       ON CONFLICT (player_id,item_id,tainted,stolen_from)
       DO UPDATE SET data = jsonb_set(player_inventory.data, '{quantity}',
         to_jsonb((player_inventory.data->>'quantity')::int + $3::int))`,
      [user.playerId, material.material_id, material.quantity],
    );
  }
  const rental = `fixture_${crypto.randomUUID()}`;
  if (recipe.workspace_required !== "field") {
    await queryDb(
      `INSERT INTO workspace_rentals(id,player_id,location_id,workspace_type,source)
       SELECT $2, player_id, data->>'location_id', $3, 'fixture' FROM players WHERE player_id=$1`,
      [user.playerId, rental, recipe.workspace_required],
    );
  }
  try {
    return await startActivity(user, "crafting", { recipe_id: recipeId });
  } finally {
    if (recipe.workspace_required !== "field") {
      await queryDb("DELETE FROM workspace_rentals WHERE id=$1", [rental]);
    }
  }
}

export async function settleCraft(
  activityId: string,
  face: number,
  itemId = "",
  narrationText?: string,
) {
  const { stdout } = await runPython(
    "uv",
    [...fixtureArgs, "quote", activityId, String(face), itemId],
    {
      timeout: 30_000,
    },
  );
  const outcome = JSON.parse(stdout) as {
    decision_options: { id: string; label: string }[];
    price_sp?: number;
    gold?: number;
  };
  await queryDb("UPDATE async_activities SET data=data || $2::jsonb WHERE id=$1", [
    activityId,
    JSON.stringify({
      status: "resolved",
      decision_options: outcome.decision_options,
      outcome,
      ...(narrationText ? { narration_text: narrationText, narration_summary: narrationText } : {}),
    }),
  ]);
  return outcome;
}

export async function withCraftedSale(
  user: TestUser,
  run: (sale: {
    post: () => Promise<Response>;
    expectProceeds: (response: Response) => Promise<void>;
    expectState: (rewardGold?: number) => Promise<void>;
  }) => Promise<void>,
) {
  const sample = cases.find((row) => row.id === "crafted_fractional_gold");
  if (!sample?.item) throw new Error("Missing crafted_fractional_gold pricing case");
  const key = crypto.randomUUID().replaceAll("-", "");
  const itemId = `crafted_sale_item_${key}`;
  let activityId: string | undefined;

  const inventoryRows = () =>
    queryDb("SELECT * FROM player_inventory WHERE player_id=$1 ORDER BY item_id, tainted", [
      user.playerId,
    ]);
  try {
    const inserted = await queryDb(
      `INSERT INTO items (id, data)
       SELECT $1, data || $2::jsonb FROM items WHERE id='crystal_flask'
       RETURNING id`,
      [itemId, JSON.stringify({ ...sample.item, id: itemId })],
    );
    expect(inserted).toHaveLength(1);
    const queued = await queueCraft(user, "wooden_club");
    activityId = queued;
    const { price_sp, gold } = await settleCraft(queued, 10, itemId);
    expect(gold).toBeGreaterThan(0);
    if (gold === undefined || price_sp === undefined) throw new Error("Work did not offer a sale");
    const [{ data: activity }] = await queryDb<{ data: Record<string, unknown> }>(
      "SELECT data FROM async_activities WHERE id=$1",
      [queued],
    );
    const before = await playerData(user.playerId);
    expect(before.gold).toBe(startingGold);
    const inventoryBefore = await inventoryRows();

    await run({
      post: () =>
        fetch(`${API_ORIGIN}/api/activities/${queued}/decide`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${user.token}` },
          body: JSON.stringify({ decision_id: "sell", price_sp: 9999, gold: 9999 }),
          signal: AbortSignal.timeout(10_000),
        }),
      expectProceeds: async (response) => {
        expect(response.status).toBe(200);
        expect(await response.json()).toEqual({
          id: queued,
          status: "collected",
          decision: "sell",
          proceeds: { price_sp, gold },
        });
      },
      expectState: async (rewardGold = 0) => {
        expect(await inventoryRows()).toEqual(inventoryBefore);
        const [saved] = await queryDb("SELECT data FROM async_activities WHERE id=$1", [queued]);
        expect(saved.data).toEqual({ ...activity, status: "collected", decision: "sell" });
        expect(await playerData(user.playerId)).toEqual({
          ...before,
          gold: startingGold + gold + rewardGold,
        });
      },
    });
  } finally {
    if (activityId) await queryDb("DELETE FROM async_activities WHERE id=$1", [activityId]);
    await queryDb("DELETE FROM items WHERE id=$1", [itemId]);
  }
}

export async function overlapCombatReward(playerId: string, post: () => Promise<Response>) {
  const child = spawn("uv", [...fixtureArgs, "reward", playerId], { stdio: "pipe" });
  let stderr = "";
  child.stderr.setEncoding("utf8").on("data", (chunk: string) => (stderr += chunk));
  child.stdin.on("error", (error) => (stderr += error.message));
  const lines = createInterface({ input: child.stdout });
  const signal = AbortSignal.timeout(10_000);
  const closed = once(child, "close").then(([status]: unknown[]) => status as number | null);
  const ready = once(lines, "line", { signal }).then(([line]: unknown[]) => Number(line));
  try {
    const pid = await Promise.race([
      ready,
      closed.then((status) => {
        throw new Error(`Combat reward exited before taking its lock (${status}): ${stderr}`);
      }),
    ]);
    expect(pid).toBeGreaterThan(0);

    const pending = post();
    let finished = false;
    void pending.finally(() => (finished = true)).catch(() => {});
    let observedOverlap = false;
    await expect
      .poll(
        async () => {
          const blocked = await queryDb(
            "SELECT pid FROM pg_stat_activity WHERE $1 = ANY(pg_blocking_pids(pid))",
            [pid],
          );
          observedOverlap = blocked.length > 0;
          return observedOverlap || finished;
        },
        { timeout: 5_000 },
      )
      .toBe(true);
    child.stdin.end("commit\n");
    const exited = Promise.race([
      closed,
      delay(5_000, undefined, { ref: false }).then(() => {
        throw new Error(`Combat reward did not exit after commit: ${stderr}`);
      }),
    ]);
    const [response, status] = await Promise.all([pending, exited]);
    expect(status, stderr).toBe(0);
    return { response, observedOverlap };
  } finally {
    lines.close();
    child.stdin.destroy();
    if (child.exitCode === null) child.kill("SIGKILL");
    await closed;
  }
}
