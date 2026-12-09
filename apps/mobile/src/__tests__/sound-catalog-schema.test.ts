import { expect, test } from "bun:test";
import Ajv2020 from "ajv/dist/2020.js";
import actionSounds from "@game-pack/action_sounds.json";
import combatSounds from "@game-pack/combat_sounds.json";
import actionSchema from "../../../../schema/action_sounds.schema.json";
import combatSchema from "../../../../schema/combat_sounds.schema.json";

const base = "https://schemas.divineruin.invalid/";
const ajv = new Ajv2020({ allErrors: true });
ajv.addSchema(combatSchema, base + "combat_sounds.schema.json");
ajv.addSchema(actionSchema, base + "action_sounds.schema.json");

const catalogs: [string, unknown[]][] = [
  ["combat_sounds.json", combatSounds],
  ["action_sounds.json", actionSounds],
];

for (const [filename, rows] of catalogs) {
  test(`${filename} imports conform to the engine schema`, () => {
    const validate = ajv.getSchema(base + filename.replace(".json", ".schema.json"));
    if (!validate) throw new Error(`Missing engine schema for ${filename}`);
    expect(rows.length).toBeGreaterThan(0);
    for (const [index, row] of rows.entries()) {
      if (validate(row)) continue;
      const errors = validate.errors?.map((error) => {
        const property: unknown = error.params.missingProperty ?? error.params.additionalProperty;
        const suffix =
          typeof property === "string"
            ? `/${property.replaceAll("~", "~0").replaceAll("/", "~1")}`
            : "";
        return `${error.instancePath + suffix || "/"}: ${error.message}`;
      });
      const id = typeof row === "object" && row !== null && "id" in row ? row.id : undefined;
      const identity = typeof id === "string" ? id : `<row ${index}>`;
      throw new Error(`${filename}: ${identity}: ${errors?.join("; ")}`);
    }
  });
}
