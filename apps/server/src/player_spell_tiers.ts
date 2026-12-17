import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";

type PlayerSpellTiers =
  | {
      ok: true;
      archetypeId: string | null;
      level: string | null;
      tiers: string[];
      sources: string[];
    }
  | { ok: false; status: 500; error: string };

function readStamp(raw: string | null): string[] | undefined {
  if (raw == null) return undefined;
  const stamp = parseJsonb<unknown>(raw);
  if (stamp === null) return [];
  if (Array.isArray(stamp) && stamp.every((value) => typeof value === "string")) return stamp;
}

export async function readPlayerSpellTiers(playerId: string): Promise<PlayerSpellTiers> {
  // JSON text preserves the difference between an absent field and a non-caster's JSON null.
  const [player] = await sql<
    {
      class: string | null;
      level: string | null;
      unlocked_spell_tiers: string | null;
      admitted_spell_sources: string | null;
    }[]
  >`
    SELECT data->>'class' AS class, data->>'level' AS level,
           (data->'unlocked_spell_tiers')::text AS unlocked_spell_tiers,
           (data->'admitted_spell_sources')::text AS admitted_spell_sources
    FROM players WHERE player_id = ${playerId}
  `;
  if (!player?.class) return { ok: true, archetypeId: null, level: null, tiers: [], sources: [] };

  const tiers = readStamp(player.unlocked_spell_tiers);
  const sources = readStamp(player.admitted_spell_sources);
  if (tiers === undefined || sources === undefined) {
    const key = tiers === undefined ? "unlocked_spell_tiers" : "admitted_spell_sources";
    return { ok: false, status: 500, error: `Player ${playerId} has no valid ${key} stamp` };
  }
  return { ok: true, archetypeId: player.class, level: player.level, tiers, sources };
}
