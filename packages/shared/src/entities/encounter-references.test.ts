import { fixturePackFile } from "../../fixtures/pack-file.ts";
import { typeDiagnostics } from "../../fixtures/type-diagnostics.ts";
import { test, expect } from "bun:test";

test("Encounter compiler rejects malformed enemy references, missing levels and unknown vessels", async () => {
  const encounters = (await Bun.file(fixturePackFile("encounter_templates.json")).json()) as {
    id: string;
  }[];
  const encounter = encounters.find((entry) => entry.id === "fixture_bell_encounter");
  if (!encounter) throw new Error("Fixture lacks the Bell Cave encounter");
  const module = Bun.fileURLToPath(new URL("./encounter", import.meta.url));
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
  const errors = typeDiagnostics(
    `import type { EncounterEnemy, Encounter } from ${JSON.stringify(module)};\n` +
      entries.map((entry, index) => `const entry${index}: EncounterEnemy = ${entry};`).join("\n") +
      `\nconst correct: Encounter = ${JSON.stringify(encounter)};` +
      '\nconst invalidVessel: Encounter = {...correct, vessel:"sailing"};' +
      "\nconst {recommended_party_level, ...rest} = correct;" +
      "\nconst missingLevel: Encounter = rest;",
  );
  expect(errors).toHaveLength(entries.length + 1);
  expect(errors.filter((error) => error.code === 2322)).toHaveLength(1);
  expect(errors.every((error) => [2322, 2353, 2741].includes(error.code))).toBe(true);
}, 30_000);
