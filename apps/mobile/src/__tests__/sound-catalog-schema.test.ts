import { expect, test } from "bun:test";
import actionSounds from "@game-pack/action_sounds.json";
import combatSounds from "@game-pack/combat_sounds.json";
import { validateContentRow } from "../../../server/src/content-schema";

const catalogs: Record<string, unknown[]> = {
  combat_sounds: combatSounds,
  action_sounds: actionSounds,
};

for (const [kind, rows] of Object.entries(catalogs)) {
  test(`${kind}.json imports conform to the engine schema`, async () => {
    expect(rows.length).toBeGreaterThan(0);
    for (const [index, row] of rows.entries()) {
      const identity =
        row && typeof row === "object" && "id" in row && typeof row.id === "string"
          ? row.id
          : `<row ${index}>`;
      await validateContentRow(kind, `${kind}.json`, identity, row);
    }
  });
}
