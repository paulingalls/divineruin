import { packFile } from "../../../../packages/shared/fixtures/pack-file.ts";
import { parseErrandRow, setErrandTemplates } from "../activity_templates.ts";

const rows = (await Bun.file(packFile("errand_templates.json")).json()) as { id: string }[];
const templates = await Promise.all(rows.map((row) => parseErrandRow(row.id, row)));
const catalog = new Map(templates.map((template) => [template.id, template]));

export function setupErrandTemplatesFixture(): void {
  setErrandTemplates(catalog);
}
