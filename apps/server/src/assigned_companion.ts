import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";

export type AssignedCompanion =
  | { ok: true; companionId: string }
  | { ok: false; status: 400 | 500; error: string; refused?: true };

/**
 * The companion assigned to a player — the complement of their archetype, the same rule the
 * agent's session start hydrates. Never a caller-supplied or defaulted id, which is what let a
 * Sable player past a Sable-only block. Mirrors errand_tools._dispatch_companion_errand_impl.
 *
 * One resolution, two callers (errand dispatch and the catch-up feed). Callers decide what a
 * failure costs them: dispatch returns the status verbatim, the feed drops a cosmetic line.
 */
export async function resolveAssignedCompanion(
  playerId: string,
  { requireMeeting = false }: { requireMeeting?: boolean } = {},
): Promise<AssignedCompanion> {
  const [player] = await sql<{ class: string | null; flags: unknown }[]>`
    SELECT data->>'class' AS class, data->'flags' AS flags
    FROM players WHERE player_id = ${playerId}
  `;
  const flags = parseJsonb<Record<string, unknown> | null>(player?.flags);
  if (flags && Object.hasOwn(flags, "companion_refusal")) {
    const refusal = flags.companion_refusal as { kind?: unknown; companion_id?: unknown } | null;
    if (
      (refusal?.kind !== "soft" && refusal?.kind !== "hard") ||
      typeof refusal.companion_id !== "string" ||
      !refusal.companion_id
    ) {
      return { ok: false, status: 500, error: "Invalid stored companion refusal" };
    }
    return {
      ok: false,
      status: 400,
      error: "The player declined their companion and cannot send them on an errand",
      refused: true,
    };
  }
  const archetype = player?.class;
  if (!archetype) {
    return { ok: false, status: 400, error: "Player has no class; cannot dispatch an errand" };
  }

  const complementRows = await sql<{ id: string }[]>`
    SELECT id FROM companions WHERE data->'complements' ? ${archetype}
  `;
  if (complementRows.length !== 1) {
    return {
      ok: false,
      status: 500,
      error: `Archetype ${archetype} matches ${complementRows.length} companions`,
    };
  }
  if (requireMeeting && flags?.companion_met !== true) {
    return { ok: false, status: 400, error: "The player has not met their companion yet" };
  }
  return { ok: true, companionId: complementRows[0]!.id };
}
