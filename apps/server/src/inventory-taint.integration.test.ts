import type { InventorySnapshot } from "@divineruin/shared/wire/inventory_snapshot";
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import type { Recipe } from "@divineruin/shared";
import { assertDbRequired } from "@divineruin/shared/test-util";
process.env.JWT_SECRET = "ab".repeat(32);
const previousRateBypass = process.env.RATE_LIMIT_BYPASS;
process.env.RATE_LIMIT_BYPASS = "1";
afterAll(() => {
  if (previousRateBypass === undefined) delete process.env.RATE_LIMIT_BYPASS;
  else process.env.RATE_LIMIT_BYPASS = previousRateBypass;
});
const { startServer } = await import("./index.ts");
import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";
import { TestSteps } from "./test-steps.ts";

type StackRow = {
  item_id: string;
  tainted: boolean;
  stolen_from: string | null;
  data: Record<string, unknown>;
};

const hasDb = Boolean(process.env.DATABASE_URL);
test("required inventory database is available", () => assertDbRequired(hasDb));

describe.skipIf(!hasDb)("inventory stacks over real HTTP and Python", () => {
  const prefix = `taint_${crypto.randomUUID().replaceAll("-", "")}`;
  let server: Awaited<ReturnType<typeof startServer>> | undefined;
  type Player = { pid: string; token: string };
  const fixtures = [
    { label: "order", clean: 2, tainted: 1, equipment: true },
    { label: "short ingredient", clean: 4, tainted: 2, equipment: false },
    { label: "rollback", clean: 4, tainted: 2, equipment: false },
  ] as const;
  const players = new Map<(typeof fixtures)[number]["label"], Player>();
  const accounts = new Map<string, string>();
  const emails: string[] = [];
  const recipeId = `${prefix}_clean`;
  const shortRecipeId = `${prefix}_short`;
  const previousPort = process.env.PORT;
  const previousHost = process.env.SERVER_HOST;
  const request = (signal: AbortSignal, { token }: Player, path: string, body?: unknown) =>
    fetch(new URL(path, server!.url), {
      signal,
      method: body ? "POST" : "GET",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
  const snapshot = async (signal: AbortSignal, player: Player) => {
    const res = await request(signal, player, "/api/inventory");
    expect(res.status).toBe(200);
    return (await res.json()) as InventorySnapshot;
  };
  const agentImports =
    "import asyncio,json,sys; sys.path.insert(0,'../agent'); import db; from db_mutations import add_inventory_item";
  async function agentPython(signal: AbortSignal, script: string, ...args: string[]) {
    const child = Bun.spawn(
      [
        "uv",
        "run",
        "--no-sync",
        "--project",
        "../agent",
        "python",
        "-c",
        `${agentImports}\n${script}`,
        ...args,
      ],
      { cwd: `${import.meta.dir}/..`, stdout: "pipe", stderr: "pipe", env: process.env, signal },
    );
    const [output, error, code] = await Promise.all([
      new Response(child.stdout).text(),
      new Response(child.stderr).text(),
      child.exited,
    ]);
    expect(code, error).toBe(0);
    return output;
  }
  const marks = ["", "fixture_ebb", "fixture_guide"] as const;
  async function seed(signal: AbortSignal) {
    const script = `async def main():
 try:
  for player, stacks in json.loads(sys.argv[1]):
   for item, tainted, mark, quantity in stacks:
    await add_inventory_item(player, item, quantity, tainted=tainted, stolen_from=mark)
 finally: await db.close_all()
asyncio.run(main())`;
    await agentPython(
      signal,
      script,
      JSON.stringify(
        fixtures.map(({ label, equipment }) => [
          players.get(label)!.pid,
          [
            ...(equipment ? [["fixture_bell_token", false, null, 1]] : []),
            ...(equipment ? ["oak_wood", "shortsword_basic"] : ["oak_wood"]).flatMap((item) =>
              [false, true].flatMap((taint) =>
                marks.map((mark, index) => [item, taint, mark, 7 + index]),
              ),
            ),
          ],
        ]),
      ),
    );
  }
  async function supplement(pid: string, clean: number, tainted: number, equipment: boolean) {
    for (const [taint, quantity] of [
      [false, clean],
      [true, tainted],
    ] as const) {
      if (quantity)
        await sql`INSERT INTO player_inventory(player_id,item_id,tainted,data)
        VALUES(${pid},'oak_wood',${taint},${{ quantity, equipped: false, source: "fixture" }})`;
      if (equipment)
        await sql`INSERT INTO player_inventory(player_id,item_id,tainted,data)
        VALUES(${pid},'crystal_flask',${taint},${{ quantity: 1, equipped: false, current_hits: taint ? 2 : 7 }})`;
      if (equipment)
        await sql`INSERT INTO player_inventory(player_id,item_id,tainted,data)
        VALUES(${pid},'shortsword_basic',${taint},${{ quantity: 1, equipped: false }})`;
    }
  }
  async function state(signal: AbortSignal, player: Player) {
    const { pid } = player;
    return {
      snapshot: await snapshot(signal, player),
      rows: await sql<
        StackRow[]
      >`SELECT item_id,tainted,stolen_from,data FROM player_inventory WHERE player_id=${pid} ORDER BY item_id,tainted,stolen_from NULLS FIRST`,
      activities: await sql<
        { id: string; data: unknown }[]
      >`SELECT id,data FROM async_activities WHERE player_id=${pid} ORDER BY id`,
    };
  }
  const craft = (signal: AbortSignal, player: Player, id: string) =>
    request(signal, player, "/api/activities", { type: "crafting", parameters: { recipe_id: id } });
  async function prepareRecipes() {
    const [base] = await sql<{ data: Recipe }[]>`SELECT data FROM recipes WHERE id='wooden_club'`;
    for (const id of [recipeId, shortRecipeId]) {
      const data = {
        ...base!.data,
        id,
        tainted_materials: false,
        materials: [
          { material_id: "oak_wood", quantity: 3, tier_minimum: 1, substitutable: false },
          ...(id === shortRecipeId
            ? [{ material_id: "whetstone", quantity: 1, tier_minimum: 1, substitutable: false }]
            : []),
        ],
      };
      await sql`INSERT INTO recipes(id,data) VALUES(${id},${data})`;
    }
  }
  async function signIn(
    signal: AbortSignal,
    label: (typeof fixtures)[number]["label"],
    email: string,
  ) {
    await sql`INSERT INTO signin_allowlist(email) VALUES(${email})`;
    const [account] = await sql<
      { id: string }[]
    >`INSERT INTO accounts(email) VALUES(${email}) RETURNING id`;
    const accountId = account!.id;
    accounts.set(email, accountId);
    await sql`INSERT INTO auth_codes(account_id,code,expires_at) VALUES(${accountId},'123456',now()+interval '10 minutes')`;
    const res = await fetch(new URL("/api/auth/verify-code", server!.url), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal,
      body: JSON.stringify({ email, code: "123456" }),
    });
    expect(res.status).toBe(200);
    const auth = (await res.json()) as { player_id: string; token: string };
    const pid = auth.player_id;
    players.set(label, { pid, token: auth.token });
    await sql`UPDATE players SET data=data || ${{ location_id: "fixture_quay", class: "warrior", proficiencies: ["crafting"] }}::jsonb WHERE player_id=${pid}`;
    await sql`INSERT INTO skill_advancement(player_id,skill_id,tier) VALUES(${pid},'crafting','expert')`;
  }
  const setupTimeout = 60_000;
  beforeAll(async () => {
    const steps = new TestSteps();
    steps.start(setupTimeout);
    await steps.step("prepare recipes", prepareRecipes);
    process.env.PORT = "0";
    process.env.SERVER_HOST = "127.0.0.1";
    server = await steps.step("start inventory server", () => startServer());
    for (const [index, { label }] of fixtures.entries()) {
      const email = `${prefix}_${index}@example.com`;
      emails.push(email);
      await steps.step(`sign in and prepare ${label} player`, (signal) =>
        signIn(signal, label, email),
      );
    }
    await steps.step("seed inventory in Python", seed);
    for (const { label, clean, tainted, equipment } of fixtures) {
      await steps.step(`supplement ${label} inventory`, () =>
        supplement(players.get(label)!.pid, clean, tainted, equipment),
      );
    }
  }, setupTimeout);
  afterAll(async () => {
    for (const { pid } of players.values()) {
      await sql`DELETE FROM async_activities WHERE player_id=${pid}`;
      await sql`DELETE FROM players WHERE player_id=${pid}`;
    }
    for (const accountId of accounts.values()) {
      await sql`DELETE FROM auth_codes WHERE account_id=${accountId}`;
      await sql`DELETE FROM accounts WHERE id=${accountId}`;
    }
    for (const id of [recipeId, shortRecipeId]) await sql`DELETE FROM recipes WHERE id=${id}`;
    for (const email of emails) await sql`DELETE FROM signin_allowlist WHERE email=${email}`;
    await server?.stop(true);
    if (previousPort === undefined) delete process.env.PORT;
    else process.env.PORT = previousPort;
    if (previousHost === undefined) delete process.env.SERVER_HOST;
    else process.env.SERVER_HOST = previousHost;
  });
  test("HTTP preserves PostgreSQL inventory order across taint and provenance", async () => {
    const steps = new TestSteps();
    steps.start();
    const player = players.get("order")!;
    const actual = await steps.step("read HTTP inventory snapshot", (signal) =>
      snapshot(signal, player),
    );
    const [row] = await steps.step(
      "read SQL inventory snapshot",
      () => sql<{ snapshot: unknown }[]>`
      SELECT inventory_snapshot(${player.pid}) AS snapshot
    `,
    );
    expect(actual).toEqual(parseJsonb<InventorySnapshot>(row!.snapshot));
    expect(
      actual.inventory.filter((i) => i.stolen_from === null).map((i) => [i.id, i.tainted]),
    ).toEqual([
      ["crystal_flask", false],
      ["crystal_flask", true],
      ["fixture_bell_token", false],
      ["oak_wood", false],
      ["oak_wood", true],
      ["shortsword_basic", false],
      ["shortsword_basic", true],
    ]);
    expect(
      actual.inventory
        .filter((i) => i.stolen_from !== null)
        .map((i) => [i.id, i.tainted, i.stolen_from, i.slot_info.quantity]),
    ).toEqual(
      ["oak_wood", "shortsword_basic"].flatMap((item) =>
        [false, true].flatMap((taint) =>
          marks.map((mark, index) => [item, taint, mark, 7 + index]),
        ),
      ),
    );
    expect(
      actual.inventory
        .filter((i) => i.id === "shortsword_basic" && i.stolen_from === null)
        .map((i) => i.image_url),
    ).toEqual(["/api/assets/images/item_shortsword", "/api/assets/images/item_shortsword"]);
    for (const item of actual.inventory) {
      if (item.id === "fixture_bell_token" || item.id === "crystal_flask") {
        expect(item).not.toHaveProperty("image_url");
      }
    }
    expect(typeof actual.inventory_revision).toBe("string");
  });
  test("later short ingredient leaves earlier stacks and revision unchanged", async () => {
    const steps = new TestSteps();
    steps.start();
    const player = players.get("short ingredient")!;
    const before = await steps.step("read state before craft", (signal) => state(signal, player));
    const response = await steps.step("craft with a short ingredient", (signal) =>
      craft(signal, player, shortRecipeId),
    );
    expect(response.status).toBe(400);
    expect(await steps.step("read short ingredient response", () => response.json())).toEqual({
      error: "Insufficient material: Whetstone (need 1, have 0)",
    });
    expect(await steps.step("read state after craft", (signal) => state(signal, player))).toEqual(
      before,
    );
  });
  test("activity insert failure rolls back stack deductions and revision", async () => {
    const steps = new TestSteps();
    steps.start();
    const player = players.get("rollback")!;
    const { pid } = player;
    const before = await steps.step("read state before craft", (signal) => state(signal, player));
    await steps.step("create refusal function", () =>
      sql.unsafe(
        `CREATE FUNCTION ${prefix}_refuse() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.player_id = '${pid}' THEN RAISE EXCEPTION 'fixture insert failure'; END IF; RETURN NEW; END $$`,
      ),
    );
    await steps.step("install activity refusal trigger", () =>
      sql.unsafe(
        `CREATE TRIGGER ${prefix}_refuse BEFORE INSERT ON async_activities FOR EACH ROW EXECUTE FUNCTION ${prefix}_refuse()`,
      ),
    );
    let failure: { error: unknown } | undefined;
    try {
      expect(
        (
          await steps.step("craft with activity insert failure", (signal) =>
            craft(signal, player, recipeId),
          )
        ).status,
      ).toBe(500);
      expect(await steps.step("read state after craft", (signal) => state(signal, player))).toEqual(
        before,
      );
    } catch (error) {
      failure = { error };
    }
    try {
      await steps.step("drop activity refusal trigger", () =>
        sql.unsafe(`DROP TRIGGER ${prefix}_refuse ON async_activities`),
      );
      await steps.step("drop refusal function", () =>
        sql.unsafe(`DROP FUNCTION ${prefix}_refuse()`),
      );
    } catch (error) {
      if (failure === undefined) throw error;
    }
    if (failure) throw failure.error;
  });
});
