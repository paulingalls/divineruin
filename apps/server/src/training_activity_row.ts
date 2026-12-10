import { validateContentRow } from "./content-schema.ts";
import { parseJsonb } from "./parse-jsonb.ts";

export async function validateTrainingActivityRow(row: {
  id: string;
  activity_type: string;
  state: string;
  data: unknown;
}): Promise<Record<string, unknown>> {
  const data = parseJsonb(row.data);
  await validateContentRow("training_activity", "training_activities", row.id, {
    activity_type: row.activity_type,
    state: row.state,
    data,
  });
  return data;
}
