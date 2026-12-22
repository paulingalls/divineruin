import sessionKeys from "../../../schema/valkey/session_keys.schema.json";
import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";
import { withSessionValkey } from "./session-valkey.ts";
import { parseJsonb } from "./parse-jsonb.ts";

function recapResponse(body: Record<string, unknown>, status: number): Response {
  return Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
}

export async function handleGetSessionRecap(playerId: string): Promise<Response> {
  const raw = await withSessionValkey((client) =>
    client.get(sessionKeys.$defs.outcomeKey.const + playerId),
  );
  if (raw === null) return recapResponse({ error: "Recap not found" }, 404);

  const outcome = await validateContentRow<Record<string, unknown>>(
    "valkey/session_keys",
    "valkey/session_keys.schema.json",
    playerId,
    JSON.parse(raw),
  );
  if (outcome.state === "live") return recapResponse({ state: "live" }, 202);
  if (outcome.state === "failed") return recapResponse({ error: "Recap not found" }, 404);

  const [latest] = await sql<{ session_id: string; data: unknown }[]>`
    SELECT session_id, data FROM session_summaries
    WHERE player_id = ${playerId}
    ORDER BY created_at DESC
    LIMIT 1
  `;
  if (!latest || latest.session_id !== outcome.session_id) {
    return recapResponse({ error: "Recap not found" }, 404);
  }
  const summary = await validateContentRow<Record<string, unknown>>(
    "wire/session_summary",
    "wire/session_summary.schema.json",
    playerId,
    parseJsonb(latest.data),
  );
  return recapResponse({ ...summary, session_id: latest.session_id }, 200);
}
