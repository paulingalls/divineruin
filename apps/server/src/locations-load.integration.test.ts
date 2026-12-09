import { test, expect, describe } from "bun:test";
import { assertDbRequired } from "@divineruin/shared/test-util";
import { listLocations, setLocations, loadLocations } from "./locations.ts";
import { sql } from "./db.ts";

const originalJwtSecret = process.env.JWT_SECRET;
process.env.JWT_SECRET = "ab".repeat(32);
const { startServer } = await import("./index.ts");
const { signJwt } = await import("./auth.ts");
if (originalJwtSecret === undefined) delete process.env.JWT_SECRET;
else process.env.JWT_SECRET = originalJwtSecret;

const hasDb = Boolean(process.env.DATABASE_URL);
test("required DB is available", () => assertDbRequired(hasDb));

describe.skipIf(!hasDb)("server location catalog", () => {
  test("loads the seeded danger projection and retains it on invalid startup", async () => {
    const id = "accord_market_square";
    const [row] = await sql<
      { data: { danger_level?: number } }[]
    >`SELECT data FROM locations WHERE id = ${id}`;
    const previous = new Map(listLocations().map((location) => [location.id, location]));
    const originalPort = process.env.PORT;
    const originalHost = process.env.SERVER_HOST;
    process.env.PORT = "0";
    process.env.SERVER_HOST = "127.0.0.1";
    try {
      await loadLocations();
      const published = listLocations().find((location) => location.id === id);
      expect(published).toEqual({ id, danger_level: row!.data.danger_level });

      const corrupt = { ...row!.data, conditions: { time_night: { danger_level: "bad" } } };
      await sql`UPDATE locations SET data = ${corrupt} WHERE id = ${id}`;
      const error = await startServer().then(
        async (server) => {
          await server.stop(true);
          return null;
        },
        (reason: unknown) => reason,
      );
      expect(error).toBeInstanceOf(Error);
      expect(String(error)).toMatch(/accord_market_square.*\/conditions\/time_night\/danger_level/);
      expect(listLocations().find((location) => location.id === id)).toBe(published);
    } finally {
      await sql`UPDATE locations SET data = ${row!.data} WHERE id = ${id}`;
      setLocations(previous);
      if (originalPort === undefined) delete process.env.PORT;
      else process.env.PORT = originalPort;
      if (originalHost === undefined) delete process.env.SERVER_HOST;
      else process.env.SERVER_HOST = originalHost;
    }
  });
});

describe.skipIf(!hasDb)("server patron catalog", () => {
  test("projects character HP from Kaelen's seeded ability at startup", async () => {
    const [row] = await sql<
      { data: { layer_3_tier_abilities: { acknowledged: object } } }[]
    >`SELECT data FROM god_agent_state WHERE god_id = 'kaelen'`;
    const original = row!.data;
    const accountId = crypto.randomUUID();
    const playerId = "player_" + accountId.slice(0, 8);
    const token = await signJwt({ accountId, playerId });
    const originalPort = process.env.PORT;
    const originalHost = process.env.SERVER_HOST;
    process.env.PORT = "0";
    process.env.SERVER_HOST = "127.0.0.1";
    try {
      await sql`INSERT INTO accounts (id, email) VALUES (${accountId}, ${playerId + "@example.invalid"})`;
      const inactive = {
        ...original,
        layer_3_tier_abilities: {
          ...original.layer_3_tier_abilities,
          acknowledged: { ...original.layer_3_tier_abilities.acknowledged, status: "pending" },
        },
      };
      for (const [god, projections] of [
        [inactive, [["kaelen", 0, 15]]],
        [
          original,
          [
            ["kaelen", 0, 20],
            ["kaelen", 80, 20],
            ["veythar", 0, 15],
            ["none", 0, 15],
          ],
        ],
      ] as const) {
        await sql`UPDATE god_agent_state SET data = ${god} WHERE god_id = 'kaelen'`;
        const server = await startServer();
        try {
          for (const [patron, favor, maximum] of projections) {
            const data = {
              name: "Kael",
              class: "warrior",
              level: 3,
              hp: { current: 29, max: 22 },
              maxhp_override: -7,
              divine_favor: { patron, level: favor, max: 100 },
            };
            await sql`INSERT INTO players (player_id, account_id, data) VALUES (${playerId}, ${accountId}, ${data})
              ON CONFLICT (player_id) DO UPDATE SET data = EXCLUDED.data`;
            const response = await fetch(new URL("/api/character/" + playerId, server.url), {
              headers: { Authorization: "Bearer " + token },
            });
            expect(response.status).toBe(200);
            expect(await response.json()).toMatchObject({ hp_current: maximum, hp_max: maximum });
          }
        } finally {
          await server.stop(true);
        }
      }
      const [saved] = await sql<
        { hp: { current: number; max: number } }[]
      >`SELECT data->'hp' AS hp FROM players WHERE player_id = ${playerId}`;
      expect(saved?.hp).toEqual({ current: 29, max: 22 });
    } finally {
      await sql`UPDATE god_agent_state SET data = ${original} WHERE god_id = 'kaelen'`;
      await sql`DELETE FROM players WHERE player_id = ${playerId}`;
      await sql`DELETE FROM accounts WHERE id = ${accountId}`;
      if (originalPort === undefined) delete process.env.PORT;
      else process.env.PORT = originalPort;
      if (originalHost === undefined) delete process.env.SERVER_HOST;
      else process.env.SERVER_HOST = originalHost;
    }
  });
});
