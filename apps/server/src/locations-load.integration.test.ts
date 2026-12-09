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

const missing = Symbol("missing property");

describe.skipIf(!hasDb)("server catalog startup", () => {
  test.each(
    (
      [
        ["archetypes", "warrior", "/hp/category", "schema_probe"],
        ["items", "hollow_edge_blade", "/effects/0/magical", "true"],
        ["recipes", "wooden_club", "/materials/0/quantity", 1.5],
        ["pricing", "economy", "/stock_modifiers/prosperous/tier_3_allowed", "false"],
        ["training_activity_types", "technique_base", "/first_half_min_seconds", "bad"],
        ["training_programs", "perception_drills", "/skill", 7],
        ["errand_templates", "scout", "/valid_destinations/0", 7],
        ["materials_catalog", "iron_ore", "/tier", true],
        ["items", "shortsword_basic", "/durability_tier", missing],
        ["items", "shortsword_basic", "/damage_dice", missing],
        ["items", "shortsword_basic", "/weapon_category", missing],
        ["items", "shortsword_basic", "/weapon_kind", missing],
        ["items", "shortsword_basic", "/weapon_range", missing],
        ["items", "stillheart", "/effects/0/schema_typo", true],
        ["items", "healing_potion", "/effects/0/amount", true],
        ["items", "stillheart", "/effects/0/save_advantages", "wisdom"],
        ["items", "stillheart", "/effects/0/condition_immunities/0", true],
        ["items", "stillheart", "/effects/0/save_advantages/0", true],
        ["items", "cloak_steppe_winds", "/effects/0/advantage_vs/0", "trip"],
        ["items", "cloak_steppe_winds", "/effects/0/advantage_vs", "prone"],
        ["items", "greyvale_veil_fragment", "/damage_bonus", 1],
        ["items", "quality_longsword", "/damage_bonus", 0],
        ["items", "stillheart", "/attunement/kind", "sometimes"],
        ["items", "stillheart", "/attunement", { kind: "class" }, "/attunement/class"],
        ["items", "shield_wooden", "/ac", missing],
        ["items", "artificers_portable_lab", "/attunement/class", ""],
        ["recipes", "wooden_club", "/narration_cues/success", missing],
        ["recipes", "wooden_club", "/narration_cues/failure", missing],
        [
          "recipes",
          "wooden_club",
          "/narration_cues",
          { success: "", failure: "", exceptional: "" },
          "/narration_cues/partial",
        ],
        [
          "recipes",
          "wooden_club",
          "/narration_cues",
          { success: "", failure: "", partial: "" },
          "/narration_cues/exceptional",
        ],
        ["pricing", "economy", "/merchant_gold_sp/city/general", 2 ** 53],
        ["pricing", "economy", "/merchant_gold_sp/hamlet/exotic", missing],
        ["pricing", "economy", "/stock_modifiers/military/quantity_multiplier", 1],
        [
          "pricing",
          "economy",
          "/stock_modifiers/prosperous/quantity_multiplier",
          { general_supplies: 1 },
        ],
        ["pricing", "economy", "/stock_modifiers/prosperous/tier_3_chance_bonus", -0.1],
        ["pricing", "economy", "/stock_modifiers/prosperous/tier_3_chance_bonus", 1.1],
        ["pricing", "economy", "/stock_modifiers/refuge", missing],
        ["pricing", "economy", "/stock_modifiers/prosperous/tier_3_allowed", missing],
        ["pricing", "economy", "/stock_modifiers/prosperous/extra", 1],
        ["pricing", "economy", "/stock_modifiers/military/quantity_multiplier", {}],
        ["pricing", "economy", "/stock_modifiers/prosperous/quantity_multiplier", 0],
        ["pricing", "economy", "/stock_modifiers/military/quantity_multiplier/general_supplies", 0],
        ["pricing", "economy", "/purchase_frontier_multiplier", 0],
        ["pricing", "economy", "/repair_cost_sp/common", -1],
        ["training_activity_types", "spell_minor", "/cycles_required", 0],
        [
          "training_activity_types",
          "technique_base",
          "/midpoint_decision/options/0/micro_bonus",
          missing,
        ],
        ["training_activity_types", "technique_base", "/midpoint_decision/options/0/label", 1],

        ["archetype_abilities", "warrior_devastating_strike", "/name", 7],
        ["archetype_abilities", "warrior_devastating_strike", "/schema_typo", true],
        ["archetype_milestones", "warrior_identity", "/patron_deferred", "false"],
        ["mentor_variants", "warrior_cleaving_blow_drathian", "/cultural_attribution", 7],
        ["role_archetypes", "merchant_general_goods", "/voice_id", "ROLE_?"],
        ["spells", "arcane_frost_touch", "/audio_cue", 7],
        ["spells", "arcane_frost_touch", "/voice_class", missing],
        ["archetype_abilities", "mage_arcane_bolt", "/voice_class", "both"],
        ["archetypes", "warrior", "/starting_kit", missing],
        [
          "god_agent_state",
          "veythar",
          "/layer_4_synergy_matrix/mage/clauses/0/status",
          "schema_probe",
        ],
      ] satisfies [string, string, string, unknown, string?][]
    ).map(
      ([table, id, pointer, value, diagnostic]) => [table, id, pointer, value, diagnostic] as const,
    ),
  )("rejects malformed %s row %s at %s", async (table, id, pointer, value, diagnostic) => {
    const pk = sql(table === "god_agent_state" ? "god_id" : "id");
    const catalog = table === "god_agent_state" ? "gods" : table;
    const [row] = await sql<{ data: Record<string, unknown> }[]>`
      SELECT data FROM ${sql(table)} WHERE ${pk} = ${id}
    `;
    if (!row) throw new Error(`Missing seeded row ${table}/${id}`);
    const originalPort = process.env.PORT;
    const originalHost = process.env.SERVER_HOST;
    process.env.PORT = "0";
    process.env.SERVER_HOST = "127.0.0.1";
    try {
      const corrupt = structuredClone(row.data);
      const path = pointer.slice(1).split("/");
      const field = path.pop()!;
      const target = path.reduce((node, key) => node[key] as Record<string, unknown>, corrupt);
      if (value === missing) delete target[field];
      else target[field] = value;
      await sql`UPDATE ${sql(table)} SET data = ${corrupt} WHERE ${pk} = ${id}`;
      const error = await startServer().then(
        async (server) => {
          await server.stop(true);
          return null;
        },
        (reason: unknown) => reason,
      );
      expect(String(error)).toContain(`${catalog}.json: ${id}: ${diagnostic ?? pointer}:`);
    } finally {
      await sql`UPDATE ${sql(table)} SET data = ${row.data} WHERE ${pk} = ${id}`;
      if (originalPort === undefined) delete process.env.PORT;
      else process.env.PORT = originalPort;
      if (originalHost === undefined) delete process.env.SERVER_HOST;
      else process.env.SERVER_HOST = originalHost;
    }
  });
});
