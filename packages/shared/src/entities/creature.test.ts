import { expect, test } from "bun:test";
import { CONDITION_NAMES, RESISTANCE_TAG_VALUES, ENCOUNTER_ACTION_KIND_VALUES } from "./encounter";
import corpus from "../../fixtures/creature_blocks.json";

test("combat vocabularies match the Python corpus", () => {
  expect(corpus.action_kinds).toEqual([...ENCOUNTER_ACTION_KIND_VALUES]);
  expect(CONDITION_NAMES).toContain("mark_of_justice");
  expect(CONDITION_NAMES).toContain("incorporeal");
  expect(corpus.condition_names.length).toBe(45);
  expect(corpus.resistance_tags.length).toBe(7);
  expect(([...CONDITION_NAMES] as string[]).sort()).toEqual([...corpus.condition_names].sort());
  expect(([...RESISTANCE_TAG_VALUES] as string[]).sort()).toEqual(
    [...corpus.resistance_tags].sort(),
  );
});
