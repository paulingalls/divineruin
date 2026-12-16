import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";

export type AssignedCompanion =
  { ok: true; companionId: string } | { ok: false; status: 400 | 500; error: string };

export async function resolveAssignedCompanion(
  playerId: string,
  { requireMeeting = false }: { requireMeeting?: boolean } = {},
): Promise<AssignedCompanion> {
  // Bun decodes JSONB string values, so read JSON text and parse the companion field once.
  const [player] = await sql<{ class: string | null; companion: string | null; flags: unknown }[]>`
    SELECT data->>'class' AS class, (data->'companion')::text AS companion, data->'flags' AS flags
    FROM players WHERE player_id = ${playerId}
  `;
  if (!player?.class) {
    return { ok: false, status: 400, error: "Player has no class; cannot dispatch an errand" };
  }
  const companion = parseJsonb<{ assigned_id?: unknown } | null>(player.companion);
  const companionId = companion?.assigned_id;
  if (typeof companionId !== "string" || !companionId) {
    return {
      ok: false,
      status: 500,
      error: `Player ${playerId} has no valid assigned companion stamp`,
    };
  }
  const flags = parseJsonb<Record<string, unknown> | null>(player.flags);
  if (flags && Object.hasOwn(flags, "companion_refusal")) {
    return {
      ok: false,
      status: 400,
      error: "The player declined their companion and cannot send them on an errand",
    };
  }
  if (requireMeeting && flags?.companion_met !== true) {
    return { ok: false, status: 400, error: "The player has not met their companion yet" };
  }
  return { ok: true, companionId };
}
