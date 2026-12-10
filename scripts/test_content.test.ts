import { shippedPackPendingFile } from "../packages/shared/fixtures/pack-file";
shippedPackPendingFile();

import { test, expect, describe, afterAll } from "bun:test";

if (!process.env.DATABASE_URL || !process.env.REDIS_URL) {
  throw new Error(
    "Seeded content tests require DATABASE_URL and REDIS_URL from the Bun clone lane",
  );
}

// Row shape returned by Bun.sql for JSONB data columns
interface DataRow {
  id?: string;
  data: Record<string, unknown>;
}

// Helper to extract the JSONB data from a single-row query result
function getData(rows: DataRow[]): Record<string, unknown> {
  return rows[0]!.data;
}

describe("seeded content", () => {
  const sql = Bun.sql;

  afterAll(async () => {
    await sql.close();
  });

  test("accord_market_square has required fields", async () => {
    const rows: DataRow[] = await sql`SELECT data FROM locations WHERE id = 'accord_market_square'`;
    expect(rows.length).toBe(1);

    const data = getData(rows);
    expect(data.name).toBe("Market Square");
    expect(data.description).toBeTruthy();
    expect(data.exits).toBeTruthy();
    const exits = data.exits as Record<string, unknown>;
    expect(Object.keys(exits).length).toBeGreaterThanOrEqual(2);
    expect(data.ambient_sounds).toBeTruthy();
    expect(data.hidden_elements).toBeArray();
    expect((data.hidden_elements as unknown[]).length).toBeGreaterThanOrEqual(1);
    expect(data.conditions).toBeTruthy();
  });

  test("guildmaster_torin has 3 knowledge tiers", async () => {
    const rows: DataRow[] = await sql`SELECT data FROM npcs WHERE id = 'guildmaster_torin'`;
    expect(rows.length).toBe(1);

    const data = getData(rows);
    const knowledge = data.knowledge as Record<string, unknown>;
    expect(knowledge.free).toBeArray();
    expect(knowledge["disposition >= friendly"]).toBeArray();
    expect(knowledge["disposition >= trusted"]).toBeArray();
  });

  test("greyvale_anomaly has 8 stages with completion conditions", async () => {
    const rows: DataRow[] = await sql`SELECT data FROM quests WHERE id = 'greyvale_anomaly'`;
    expect(rows.length).toBe(1);

    const data = getData(rows);
    const stages = data.stages as Array<Record<string, unknown>>;
    expect(stages).toBeArray();
    expect(stages.length).toBe(8);
    expect(stages[6]!.id).toBe("stage_artifact_choice");

    for (const stage of stages) {
      expect(stage.objective).toBeTruthy();
      expect(stage.completion_conditions).toBeTruthy();
    }
  });
});

describe("redis connectivity", () => {
  afterAll(() => {
    Bun.redis.close();
  });

  test("SET/GET/DEL round-trips", async () => {
    const redis = Bun.redis;
    await redis.set("__test_key", "divineruin_ok");
    const val = await redis.get("__test_key");
    expect(val).toBe("divineruin_ok");
    await redis.del("__test_key");
  });
});
