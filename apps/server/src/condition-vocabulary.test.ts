import { expect, test } from "bun:test";
import { packAcceptanceFile, packFile } from "../../../packages/shared/fixtures/pack-file";
import { ContentRowError, validateContentRow } from "./content-schema";

packAcceptanceFile();

const unknownCondition = "unimplemented_condition";

interface ConditionRow {
  id: string;
  applies_condition?: string | null;
  attacks: { applies_condition: string }[];
  save_condition: { condition: string };
  combat_damage: { rider: { condition: string } };
}

async function authoredRow(kind: string, id: string): Promise<ConditionRow> {
  const rows = (await Bun.file(packFile(kind + ".json")).json()) as ConditionRow[];
  const row = rows.find((candidate) => candidate.id === id);
  if (!row) throw new Error(`Missing authored row ${kind}/${id}`);
  return row;
}

const unknownCases = [
  [
    "creatures",
    "hollow_knight",
    "/attacks/1/applies_condition",
    (row: ConditionRow) => {
      const attack = row.attacks[1];
      if (!attack) throw new Error(`Missing second attack for ${row.id}`);
      attack.applies_condition = unknownCondition;
    },
  ],
  [
    "spells",
    "divine_bless",
    "/applies_condition",
    (row: ConditionRow) => {
      row.applies_condition = unknownCondition;
    },
  ],
  [
    "spells",
    "arcane_hold_person",
    "/save_condition/condition",
    (row: ConditionRow) => {
      row.save_condition.condition = unknownCondition;
    },
  ],
  [
    "spells",
    "arcane_frost_touch",
    "/combat_damage/rider/condition",
    (row: ConditionRow) => {
      row.combat_damage.rider.condition = unknownCondition;
    },
  ],
  [
    "archetype_abilities",
    "warrior_iron_stance",
    "/applies_condition",
    (row: ConditionRow) => {
      row.applies_condition = unknownCondition;
    },
  ],
] as const;

test.each(unknownCases)(
  "%s %s rejects an unknown condition at %s",
  async (kind, id, pointer, mutate) => {
    const filename = kind + ".json";
    const row = await authoredRow(kind, id);
    await validateContentRow(kind, filename, id, row);
    mutate(row);

    const refusal = await validateContentRow(kind, filename, id, row).catch(
      (error: unknown) => error,
    );
    expect(refusal).toBeInstanceOf(ContentRowError);
    expect(refusal).toHaveProperty(
      "message",
      expect.stringContaining(
        `${filename}: ${id}: ${pointer}: must be equal to one of the allowed values`,
      ),
    );
  },
);

test.each([
  ["spells", "divine_bless"],
  ["archetype_abilities", "warrior_iron_stance"],
])("%s %s accepts an explicit null condition", async (kind, id) => {
  const row = await authoredRow(kind, id);
  row.applies_condition = null;
  expect(await validateContentRow(kind, kind + ".json", id, row)).toBe(row);
});
