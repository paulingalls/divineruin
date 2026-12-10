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

  test("fixture_quay has required fields", async () => {
    const rows: DataRow[] = await sql`SELECT data FROM locations WHERE id = 'fixture_quay'`;
    expect(rows.length).toBe(1);

    const data = getData(rows);
    expect(data.name).toBe("Spindle Quay");
    expect(data.description).toBeTruthy();
    expect(data.exits).toBeTruthy();
    const exits = data.exits as Record<string, unknown>;
    expect(exits.east).toEqual({ destination: "fixture_path" });
    expect(data.ambient_sounds).toBeTruthy();
    expect(data.hidden_elements).toContainEqual({
      id: "fixture_tide_notches",
      discover_skill: "perception",
      dc: 10,
      description: "Your fingers catch on tide notches cut into the piling.",
      attaches_to: "piling",
    });
    expect(data.conditions).toBeTruthy();
  });

  test("fixture_guide has free, friendly and trusted knowledge", async () => {
    const rows: DataRow[] = await sql`SELECT data FROM npcs WHERE id = 'fixture_guide'`;
    expect(rows.length).toBe(1);

    const data = getData(rows);
    const knowledge = data.knowledge as Record<string, unknown>;
    for (const tier of ["free", "disposition >= friendly", "disposition >= trusted"]) {
      const lines = knowledge[tier] as string[];
      expect(lines).toBeArray();
      expect(lines.length).toBeGreaterThan(0);
    }
  });

  test("fixture_bell seeds its completion conditions and decision", async () => {
    const rows: DataRow[] = await sql`SELECT data FROM quests WHERE id = 'fixture_bell'`;
    expect(rows.length).toBe(1);

    const data = getData(rows);
    const stages = data.stages as Array<Record<string, unknown>>;
    expect(stages).toBeArray();
    expect(stages.find((stage) => stage.id === "fixture_find_bell")?.completion_conditions).toEqual(
      {
        type: "location_reached",
        location: "fixture_cave",
      },
    );
    expect(
      stages.find((stage) => stage.id === "fixture_choose_bell")?.completion_conditions,
    ).toMatchObject({
      type: "decision_made",
      decision: "fixture_bell_choice",
    });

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
