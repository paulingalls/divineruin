import { expect, test } from "bun:test";
import { packAcceptanceFile, packFile } from "../../../packages/shared/fixtures/pack-file";
import { ContentRowError, validateContentRow } from "./content-schema";

packAcceptanceFile();

test("NPC rows require a default disposition from the schema ladder", async () => {
  const filename = "npcs.json";
  const id = "guildmaster_torin";
  const rows = (await Bun.file(packFile(filename)).json()) as { id: string }[];
  const row = rows.find((candidate) => candidate.id === id);
  if (!row) throw new Error(`Missing authored NPC ${id}`);
  await validateContentRow("npc", filename, id, row);

  const refusal = await validateContentRow("npc", filename, id, {
    ...row,
    default_disposition: "unknown_disposition",
  }).catch((error: unknown) => error);
  expect(refusal).toBeInstanceOf(ContentRowError);
  expect(refusal).toHaveProperty(
    "message",
    expect.stringContaining(
      `${filename}: ${id}: /default_disposition: must be equal to one of the allowed values`,
    ),
  );
});
