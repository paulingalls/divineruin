import { packFile } from "../../fixtures/pack-file.ts";
import { expect, test } from "bun:test";
import { validateGods } from "./index";
import { godTestFacts } from "../../fixtures/god-test-facts";

const catalog = (await Bun.file(
  packFile("gods.json"),
).json()) as import("@divineruin/shared").God[];

test("god matrices follow the supplied roster", () => {
  const profile = structuredClone(catalog[0]!);
  const warrior = profile.layer_4_synergy_matrix.warrior;
  const { warrior: _, ...other } = profile.layer_4_synergy_matrix;
  const rows = [{ ...profile, layer_4_synergy_matrix: { ...other, champion: warrior } }];
  const roster = godTestFacts.archetypeIds;
  const facts = {
    archetypeIds: roster.map((id) => (id === "warrior" ? "champion" : id)),
    implementations: godTestFacts.implementations,
  };
  expect(Object.is(validateGods(rows, facts), rows)).toBe(true);
  expect(() => validateGods(rows, { ...facts, archetypeIds: roster })).toThrow(
    /exact archetype roster/,
  );
});

test("active gifts follow the supplied implementation registry", () => {
  const profile = catalog.find(({ god_id }) => god_id === "mortaen")!;
  const rows = [
    { ...profile, layer_1_gift: { ...profile.layer_1_gift, implementation_id: "alternate_gift" } },
  ];
  const facts = {
    archetypeIds: godTestFacts.archetypeIds,
    implementations: godTestFacts.implementations,
  };
  expect(
    Object.is(
      validateGods(rows, {
        ...facts,
        implementations: { ...godTestFacts.implementations, alternate_gift: "alternate.handler" },
      }),
      rows,
    ),
  ).toBe(true);
  expect(() => validateGods(rows, facts)).toThrow(/layer_1_gift.implementation_id/);
});
