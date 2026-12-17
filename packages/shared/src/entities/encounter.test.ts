import { fixturePackFile } from "../../fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import {
  encounterActionKind,
  validateEncounterActionShape,
  validateEncounterActionKind,
} from "./encounter";

const actionShapes = (await Bun.file(
  new URL("../../fixtures/enemy_action_shapes.json", import.meta.url),
).json()) as Record<string, Record<string, unknown>>;

test("an unknown action kind is refused", () => {
  expect(() => encounterActionKind({ name: "Decree", kind: "decree" })).toThrow("unknown kind");
});

describe("enemy action resolution shapes", () => {
  test.each(["valid_combined_bite", "valid_half_on_success", "corruption_wave"])(
    "%s is accepted",
    (fixtureName) => {
      expect(() => validateEncounterActionShape(actionShapes[fixtureName]!)).not.toThrow();
    },
  );

  test("half_on_success without save is refused", () => {
    expect(() => validateEncounterActionShape(actionShapes.invalid_half_without_save!)).toThrow(
      "save",
    );
  });

  // "0" is truthy in JS, so a naive falsiness check would wave this row through; the row carries a
  // valid save/dc, so only the damage check can throw here.
  test("half_on_success without damage is refused", () => {
    expect(() => validateEncounterActionShape(actionShapes.invalid_half_without_damage!)).toThrow(
      "half_on_success needs non-zero 'damage'",
    );
  });
});

const contractCorpus = (await Bun.file(
  new URL("../../fixtures/creature_blocks.json", import.meta.url),
).json()) as {
  valid: {
    name: string;
    block: { actives: Record<string, unknown>[]; attacks: Record<string, unknown>[] };
  }[];
  invalid: {
    name: string;
    field?: string;
    block: { actives: Record<string, unknown>[]; attacks: Record<string, unknown>[] };
  }[];
};
for (const row of contractCorpus.valid.filter((r) =>
  /^(recharge_|advantage_|active_|structured_save_)/.test(r.name),
))
  test(`structured_recharge action_advantage active_contract ${row.name}`, () => {
    for (const action of row.block.actives.length ? row.block.actives : row.block.attacks) {
      expect(() => validateEncounterActionShape(action)).not.toThrow();
      expect(() => validateEncounterActionKind(action, "enemy 'fixture'")).not.toThrow();
    }
  });
for (const row of contractCorpus.invalid.filter(
  (r) =>
    r.name === "unknown_condition" ||
    /^(recharge_|advantage_|active_healing_|active_prepare_attack_|mark_|structured_save_)/.test(
      r.name,
    ) ||
    (r.name.startsWith("active_attack_") && r.name.includes("_type_")),
))
  test(`structured_recharge action_advantage active_contract rejection ${row.name}`, () => {
    const actions = row.block.actives.length ? row.block.actives : row.block.attacks;
    expect(() => {
      for (const action of actions) {
        validateEncounterActionShape(action);
        validateEncounterActionKind(action, "enemy 'fixture'");
      }
    }).toThrow(row.field);
  });

const catalogAction = {
  name: "Bite",
  attack_source: "catalog",
  to_hit: 9,
  damage: "1d8+2",
  damage_type: "piercing",
  properties: [],
};
test("catalog runtime extensions pass the public encounter boundary", () => {
  expect(() => validateEncounterActionShape(catalogAction, "catalog")).not.toThrow();
  for (const [field, value] of [
    ["attack_source", "unknown"],
    ["to_hit", true],
    ["to_hit", undefined],
    ["self_heal", "raw_damage"],
  ]) {
    expect(() =>
      validateEncounterActionShape({ ...catalogAction, [field as string]: value }, "catalog"),
    ).toThrow(field);
  }
});

test("catalog runtime extensions reject contradictory action shapes", () => {
  const rally = {
    name: "Rally",
    kind: "healing",
    reach: 30,
    target_group: "allied_bandits",
    healing: "1d8",
  };
  expect(() =>
    validateEncounterActionShape({ ...rally, attack_source: "catalog" }, "catalog"),
  ).toThrow("attack_source");
  expect(() =>
    validateEncounterActionShape({ ...rally, self_heal: "damage_dealt" }, "catalog"),
  ).toThrow("self_heal");
  expect(() =>
    validateEncounterActionShape(
      {
        name: "Blind",
        kind: "attack",
        damage: "0",
        damage_type: "none",
        applies_condition: "blinded",
        save: "constitution",
        dc: 12,
        self_heal: "damage_dealt",
      },
      "catalog",
    ),
  ).toThrow("self_heal");
});

const namedCorpus = [...contractCorpus.valid, ...contractCorpus.invalid].filter((row) =>
  /^(choir|still)_/.test(row.name),
);
for (const row of namedCorpus)
  test(`Named public contract ${row.name}`, () => {
    const block = row.block as typeof row.block & { reactions: Record<string, unknown>[] };
    const validate = () => {
      for (const action of [...block.attacks, ...block.actives, ...block.reactions]) {
        validateEncounterActionShape(action);
        validateEncounterActionKind(action, "enemy 'named'");
      }
    };
    if (row.name.endsWith("_catalog")) expect(validate).not.toThrow();
    else expect(validate).toThrow();
  });

test("Wave cone extension survives encounter validation and rejects malformed shapes", async () => {
  const creatures = (await Bun.file(fixturePackFile("creatures.json")).json()) as {
    id: string;
    attacks: Record<string, unknown>[];
  }[];
  const wave = creatures
    .find((row) => row.id === "hollow_veilrender")
    ?.attacks.find((action) => action.name === "Corruption Wave");
  if (!wave) throw new Error("Fixture lacks the Corruption Wave attack");
  const action = { ...wave, properties: [] };
  expect(() => validateEncounterActionShape(action)).not.toThrow();
  for (const change of [{ shape: "sphere" }, { type: "melee" }, { reach: 0 }])
    expect(() => validateEncounterActionShape({ ...action, ...change })).toThrow("shape");
});
