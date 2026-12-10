import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe, afterAll } from "bun:test";
import { getRoleArchetype, parseRoleArchetypeRow, setRoleArchetypes } from "./role_archetypes.ts";
import type { RoleArchetype } from "@divineruin/shared";

const ARCHETYPES_PATH = packFile("role_archetypes.json");
const RAW = (await Bun.file(ARCHETYPES_PATH).json()) as Record<string, unknown>[];
const row = (id: string): Record<string, unknown> => ({ ...RAW.find((r) => r.id === id)! });

describe("parseRoleArchetypeRow — valid rows", () => {
  test("a combatant parses with combat_stats", async () => {
    const guard = await parseRoleArchetypeRow("fixture_watchkeeper", row("fixture_watchkeeper"));
    expect(guard.role_type).toBe("military");
    expect(guard.combat_stats).not.toBeNull();
    expect(guard.combat_stats?.hp).toBeTypeOf("number");
    expect(guard.combat_stats?.attributes.strength).toBeTypeOf("number");
    expect(guard.personality_traits.length).toBeGreaterThanOrEqual(8);
  });

  test("a non-combatant parses with combat_stats null and services", async () => {
    const inn = await parseRoleArchetypeRow("fixture_quay_vendor", row("fixture_quay_vendor"));
    expect(inn.combat_stats).toBeNull();
    expect(inn.services.length).toBeGreaterThan(0);
    const firstService = inn.services[0];
    expect(firstService).toBeDefined();
    if (firstService) expect(["sp", "gp"]).toContain(firstService.cost_unit);
  });
});

describe("parseRoleArchetypeRow — fail-loud (parity with the Python loader)", () => {
  test("missing personality_traits", () => {
    const bad = row("fixture_watchkeeper");
    delete bad.personality_traits;
    expect(parseRoleArchetypeRow("fixture_watchkeeper", bad)).rejects.toThrow("personality_traits");
  });

  test.each([
    { personality_traits: [] },
    { personality_traits: ["alert", "patient"] },
    { personality_traits: ["alert", "alert", "patient", "dry", "loyal", "direct", "wary", "calm"] },
    { personality_traits: ["alert", "patient", "dry", "loyal", "direct", "wary", "calm", ""] },
  ])("invalid personality trait pool %#", ({ personality_traits }) => {
    expect(
      parseRoleArchetypeRow("fixture_watchkeeper", {
        ...row("fixture_watchkeeper"),
        personality_traits,
      }),
    ).rejects.toThrow("personality_traits");
  });
  test("missing default_disposition", () => {
    const bad = row("fixture_watchkeeper");
    delete bad.default_disposition;
    expect(parseRoleArchetypeRow("fixture_watchkeeper", bad)).rejects.toThrow(
      "fixture_watchkeeper",
    );
  });

  test("wrong-typed price_modifier", () => {
    expect(
      parseRoleArchetypeRow("fixture_smith", { ...row("fixture_smith"), price_modifier: "cheap" }),
    ).rejects.toThrow("role_archetypes.json: fixture_smith: /price_modifier:");
  });

  test("invalid role_type", () => {
    expect(
      parseRoleArchetypeRow("fixture_watchkeeper", {
        ...row("fixture_watchkeeper"),
        role_type: "wizardly",
      }),
    ).rejects.toThrow("role_type");
  });

  test("invalid default_disposition", () => {
    expect(
      parseRoleArchetypeRow("fixture_watchkeeper", {
        ...row("fixture_watchkeeper"),
        default_disposition: "ecstatic",
      }),
    ).rejects.toThrow("default_disposition");
  });

  test("malformed nested combat_stats", () => {
    expect(
      parseRoleArchetypeRow("fixture_watchkeeper", {
        ...row("fixture_watchkeeper"),
        combat_stats: { hp: "lots", ac: 14 },
      }),
    ).rejects.toThrow("fixture_watchkeeper");
  });

  test("malformed service (bad cost_unit)", () => {
    const bad = row("fixture_quay_vendor");
    bad.services = [{ name: "lodging", cost: 1, cost_unit: "credits" }];
    expect(parseRoleArchetypeRow("fixture_quay_vendor", bad)).rejects.toThrow("/cost_unit");
  });

  test("malformed service ({min,max} cost with a non-number bound)", () => {
    const bad = row("fixture_quay_vendor");
    bad.services = [{ name: "lodging", cost: { min: 5, max: "lots" }, cost_unit: "sp" }];
    expect(parseRoleArchetypeRow("fixture_quay_vendor", bad)).rejects.toThrow("/cost/max");
  });

  test("missing voice_id", () => {
    const bad = row("fixture_watchkeeper");
    delete bad.voice_id;
    expect(parseRoleArchetypeRow("fixture_watchkeeper", bad)).rejects.toThrow("voice_id");
  });

  test.each([
    { voice_id: "role_guard" },
    { voice_id: "GUARD" },
    { voice_id: "" },
    { voice_id: 42 },
  ])("malformed voice_id %#", ({ voice_id }) => {
    expect(
      parseRoleArchetypeRow("fixture_watchkeeper", { ...row("fixture_watchkeeper"), voice_id }),
    ).rejects.toThrow("voice_id");
  });

  test("non-object row", () => {
    expect(parseRoleArchetypeRow("x", "nope")).rejects.toThrow("role_archetypes.json: x: /:");
  });
});

describe("accessors", () => {
  afterAll(() => setRoleArchetypes(new Map()));

  test("getRoleArchetype returns a set archetype, throws on unknown", async () => {
    const guard = await parseRoleArchetypeRow("fixture_watchkeeper", row("fixture_watchkeeper"));
    const map = new Map<string, RoleArchetype>([["fixture_watchkeeper", guard]]);
    setRoleArchetypes(map);
    expect(getRoleArchetype("fixture_watchkeeper").id).toBe("fixture_watchkeeper");
    expect(() => getRoleArchetype("nobody")).toThrow("Unknown role archetype: nobody");
  });
});
