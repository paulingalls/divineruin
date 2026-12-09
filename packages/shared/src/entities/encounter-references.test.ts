import { packFile } from "../../fixtures/pack-file.ts";
import ts from "typescript";
import { mkdtempSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, expect } from "bun:test";
test("all twenty-one templates", async () => {
  const rows = (await Bun.file(packFile("encounter_templates.json")).json()) as {
    id: string;
    enemies: unknown[];
    scene_placement: { zones: Record<string, unknown> };
  }[];
  expect(rows).toHaveLength(21);
  expect(new Set(rows.map((row) => row.id))).toEqual(
    new Set([
      "fragment_shadeling",
      "shadeling_cluster",
      "hollow_wisp",
      "hollow_patrol_greyvale",
      "hollowed_scout",
      "ruins_mawling_pair",
      "bandit_ambush",
      "ashmark_patrol",
      "ruins_guardian",
      "cult_cell",
      "hollow_corrupted_settlement",
      "hollow_choir",
      "hollow_still",
      "hollow_architect",
      "hollowmoth_swarm",
      "hollow_weaver_ambush",
      "hollow_mawling_pack",
      "hollow_knight_boss",
      "hollow_veilrender_boss",
      "sunward_ship_deck",
      "sunward_dock_boarding",
    ]),
  );
  const architect = rows.find((row) => row.id === "hollow_architect");
  expect(architect?.enemies).toEqual([
    { id: "architect", creature_id: "hollow_architect", role: "named" },
  ]);
  expect(architect?.scene_placement.zones).toEqual({
    architect_corruption_aura: { center_id: "architect", radius_ft: 2640 },
  });
});

// Runs the TypeScript compiler in a child process: ~2s alone, past Bun's 5s default when the
// sprint hook's lanes share a 4-core machine.
test("Encounter compiler rejects malformed enemy references, missing levels and unknown vessels", () => {
  const directory = mkdtempSync(join(tmpdir(), "encounter-types-"));
  const path = join(directory, "contract.ts");
  try {
    const module = new URL("./encounter", import.meta.url).pathname;
    const entries = [
      '{id: "one", creature_id: "bandit", role: "standard"}',
      '{id: "one", creature_id: "bandit"}',
      '{id: "one", role: "standard"}',
      '{creature_id: "bandit", role: "standard"}',
      ...[
        "hp",
        "ac",
        "level",
        "tier",
        "name",
        "attributes",
        "action_pool",
        "xp_value",
        "loot_table_id",
        "category",
        "sound_signature",
        "signature_ability",
        "legendary_actions",
        "currency",
        "audio",
        "narration",
        "override",
      ].map((field) => `{id: "one", creature_id: "bandit", role: "standard", ${field}: 1}`),
    ];
    writeFileSync(
      path,
      `import type { EncounterEnemy, Encounter } from ${JSON.stringify(module)};\n` +
        entries
          .map((entry, index) => `const entry${index}: EncounterEnemy = ${entry};`)
          .join("\n") +
        "\nconst origin = {x:0, y:0, z:0};" +
        "\nconst scene_placement = {party_start:origin, companion_start:origin, actors:{one:origin}, locations:{}, zones:{}};" +
        '\nconst correct: Encounter = {id:"e", name:"e", difficulty:"easy", enemies:[entry0], recommended_party_level:1, scene_placement};' +
        '\nconst invalidVessel: Encounter = {...correct, vessel:"sailing"};' +
        '\nconst missingLevel: Encounter = {id:"e", name:"e", difficulty:"easy", enemies:[entry0], scene_placement};',
    );
    const program = ts.createProgram([path], {
      noEmit: true,
      strict: true,
      skipLibCheck: true,
      target: ts.ScriptTarget.ESNext,
      module: ts.ModuleKind.ESNext,
      moduleResolution: ts.ModuleResolutionKind.Bundler,
    });
    const errors = ts
      .getPreEmitDiagnostics(program)
      .filter((error) => error.file?.fileName === path);
    expect(errors).toHaveLength(entries.length + 1);
    expect(errors.filter((error) => error.code === 2322)).toHaveLength(1);
    expect(errors.every((error) => [2322, 2353, 2741].includes(error.code))).toBe(true);
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}, 30_000);
