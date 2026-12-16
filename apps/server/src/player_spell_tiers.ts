import { sql } from "./db.ts";
import { parseJsonb } from "./parse-jsonb.ts";

type PlayerSpellTiers =
  | { ok: true; archetypeId: string | null; level: number; tiers: string[] }
  | { ok: false; status: 500; error: string };

export async function readPlayerSpellTiers(playerId: string): Promise<PlayerSpellTiers> {
  // JSON text preserves the difference between an absent field and a non-caster's JSON null.
  const [player] = await sql<
    { class: string | null; level: string | null; unlocked_spell_tiers: string | null }[]
  >`
    SELECT data->>'class' AS class, data->>'level' AS level,
           (data->'unlocked_spell_tiers')::text AS unlocked_spell_tiers
    FROM players WHERE player_id = ${playerId}
  `;
  if (!player?.class) return { ok: true, archetypeId: null, level: NaN, tiers: [] };

  if (player.unlocked_spell_tiers != null) {
    const tiers = parseJsonb<unknown>(player.unlocked_spell_tiers);
    if (
      tiers === null ||
      (Array.isArray(tiers) && tiers.every((tier) => typeof tier === "string"))
    ) {
      return {
        ok: true,
        archetypeId: player.class,
        level: Number(player.level),
        tiers: tiers ?? [],
      };
    }
  }
  return {
    ok: false,
    status: 500,
    error: `Player ${playerId} has no valid unlocked_spell_tiers stamp`,
  };
}
