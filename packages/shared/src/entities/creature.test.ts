import { expect, test } from "bun:test";
import { RESISTANCE_TAG_VALUES, ENCOUNTER_ACTION_KIND_VALUES } from "./encounter";
import corpus from "../../fixtures/creature_blocks.json";

test("combat vocabularies match the Python corpus", () => {
  expect(corpus.action_kinds).toEqual([...ENCOUNTER_ACTION_KIND_VALUES]);
  expect(corpus.resistance_tags.length).toBe(7);
  expect(([...RESISTANCE_TAG_VALUES] as string[]).sort()).toEqual(
    [...corpus.resistance_tags].sort(),
  );
});
