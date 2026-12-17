import { validateContentRow } from "./content-schema.ts";
import { sql } from "./db.ts";
import { requireEnv } from "./env.ts";
import { parseJsonb } from "./parse-jsonb.ts";

function recapResponse(body: Record<string, unknown>, status: number): Response {
  return Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
}

export async function handleGetSessionRecap(playerId: string): Promise<Response> {
  requireEnv("REDIS_URL");
  const raw = await Bun.redis.get(`session_outcome:${playerId}`);
  if (raw === null) return recapResponse({ error: "Recap not found" }, 404);

  const outcome = JSON.parse(raw) as { session_id?: unknown; state?: unknown } | null;
  if (
    typeof outcome?.session_id !== "string" ||
    !outcome.session_id ||
    (outcome.state !== "live" && outcome.state !== "saved" && outcome.state !== "failed")
  ) {
    throw new Error("Invalid session outcome record");
  }
  if (outcome.state === "live") return recapResponse({ state: "live" }, 202);
  if (outcome.state === "failed") return recapResponse({ error: "Recap not found" }, 404);

  const [latest] = await sql<{ session_id: string; data: unknown }[]>`
    SELECT session_id, data FROM session_summaries
    WHERE player_id = ${playerId}
    ORDER BY created_at DESC
    LIMIT 1
  `;
  if (latest?.session_id !== outcome.session_id) {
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
