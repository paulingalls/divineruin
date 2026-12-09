import { test, expect, describe } from "bun:test";
import { assertDbRequired } from "@divineruin/shared/test-util";
import { listLocations, setLocations, loadLocations } from "./locations.ts";
import { startServer } from "./index.ts";
import { sql } from "./db.ts";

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
