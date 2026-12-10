import { shippedPackPendingFile } from "../../../packages/shared/fixtures/pack-file";
shippedPackPendingFile();

import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { describe, expect, test } from "bun:test";
import { parseAbilityRow } from "./abilities.ts";

const ABILITIES_PATH = packFile("archetype_abilities.json");

async function rows(): Promise<Record<string, unknown>[]> {
  const raw: unknown = await Bun.file(ABILITIES_PATH).json();
  if (!Array.isArray(raw)) throw new Error("archetype_abilities.json is not an array");
  return raw as Record<string, unknown>[];
}

function chargeRow(): Record<string, unknown> {
  return {
    id: "test_charge",
    archetype_id: "warrior",
    name: "Test Charge",
    ability_type: "elective",
    level_requirement: 8,
    cost: { stamina: 4, focus: 0, scaling: null },
    effect: "Knock a foe prone.",
    narration_cue: "A hard charge.",
    applies_condition: "prone",
    save: "strength",
    dc_attribute: "strength",
  };
}

describe("ability save fields", () => {
  test("the real martial save abilities reach the runtime contract", async () => {
    const catalog = await rows();
    const saveAbilities = await Promise.all(
      catalog
        .filter((row) => row.save !== undefined)
        .map((row) => parseAbilityRow(row.id as string, row)),
    );
    const charge = saveAbilities.find((ability) => ability.id === "warrior_unstoppable_charge");

    const taunt = saveAbilities.find((ability) => ability.id === "warrior_taunt");

    expect(taunt?.applies_condition).toBe("taunted");
    expect(taunt?.save).toBe("wisdom");
    expect(taunt?.dc_attribute).toBe("strength");
    expect(taunt?.cost.stamina).toBe(2);
    expect(charge?.applies_condition).toBe("prone");
    expect(charge?.save).toBe("strength");
    expect(charge?.dc_attribute).toBe("strength");

    const warCryRow = catalog.find((row) => row.id === "warrior_war_cry");
    if (!warCryRow) throw new Error("Missing warrior_war_cry");
    const warCry = await parseAbilityRow("warrior_war_cry", warCryRow);
    expect(warCry.applies_condition).toBe("frightened");
    expect(warCry.save).toBe("wisdom");
    expect(warCry.dc_attribute).toBe("strength");
    expect(warCry.cost.stamina).toBe(5);

    const marshalRow = catalog.find((row) => row.id === "marshal_war_cry");
    if (!marshalRow) throw new Error("Missing marshal_war_cry");
    const marshalWarCry = await parseAbilityRow("marshal_war_cry", marshalRow);
    expect(marshalWarCry.applies_condition).toBe("frightened");
    expect(marshalWarCry.save).toBe("wisdom");
    expect(marshalWarCry.dc_attribute).toBe("strength");
    expect(marshalWarCry.cost.stamina).toBe(3);
    expect(marshalWarCry.level_requirement).toBe(4);
  });

  test("unpaired fields fail at the production loader", () => {
    const { dc_attribute: _dc, ...saveOnly } = chargeRow();
    const { save: _save, ...attributeOnly } = chargeRow();

    expect(parseAbilityRow("save_only", saveOnly)).rejects.toThrow(/save_only.*dc_attribute/);
    expect(parseAbilityRow("attribute_only", attributeOnly)).rejects.toThrow(
      /attribute_only.*save/,
    );
  });

  test("save fields require a produced condition", () => {
    const { applies_condition: _condition, ...conditionless } = chargeRow();

    expect(parseAbilityRow("conditionless", conditionless)).rejects.toThrow(
      /conditionless.*applies_condition/,
    );
  });

  test.each([
    ["bad_save", { ...chargeRow(), save: "might" }, /bad_save.*save/],
    ["bad_attribute", { ...chargeRow(), dc_attribute: "might" }, /bad_attribute.*dc_attribute/],
  ])("%s rejects a field the runtime cannot execute", (id, row, error) => {
    expect(parseAbilityRow(id, row)).rejects.toThrow(error);
  });
});
