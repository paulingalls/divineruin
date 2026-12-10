import { validateContentRow } from "./content-schema.ts";
import { parseJsonb } from "./parse-jsonb.ts";

export function validateAsyncActivityRow(
  id: string,
  raw: unknown,
): Promise<Record<string, unknown>> {
  return validateContentRow("async_activity", "async_activities", id, parseJsonb(raw));
}
