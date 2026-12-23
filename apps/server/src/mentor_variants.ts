import { catalogCell } from "./release-context.ts";
import type { MentorVariant } from "@divineruin/shared";
import { sql } from "./db.ts";
import { validateContentRow } from "./content-schema.ts";

const mentorVariants = catalogCell<ReadonlyMap<string, MentorVariant>>("mentorVariants", new Map());

// getMentorVariant is fail-loud (raises on unknown); getVariantsForAbility is a list
// query returning [] for unknown — mirroring Python ability_variants.get_ability_variant /
// get_variants_for_ability.
export function getMentorVariant(id: string): MentorVariant {
  const variant = mentorVariants.get().get(id);
  if (!variant) throw new Error(`Unknown mentor variant: ${id}`);
  return variant;
}

// The contracted accessor for the activation path (story-003): validates the variant
// exists AND belongs to the named base ability, so a stored active variant id that
// doesn't match the ability fails loud rather than overriding the wrong technique.
export function getVariant(abilityId: string, variantId: string): MentorVariant {
  const variant = getMentorVariant(variantId);
  if (variant.ability_id !== abilityId) {
    throw new Error(
      `Mentor variant ${variantId} belongs to ${variant.ability_id}, not ${abilityId}`,
    );
  }
  return variant;
}

export function getVariantsForAbility(abilityId: string): MentorVariant[] {
  return Array.from(mentorVariants.get().values()).filter((v) => v.ability_id === abilityId);
}

export function setMentorVariants(map: ReadonlyMap<string, MentorVariant>): void {
  mentorVariants.set(map);
}

export async function parseMentorVariantRow(id: string, raw: unknown): Promise<MentorVariant> {
  const data = await validateContentRow<MentorVariant>(
    "mentor_variants",
    "mentor_variants.json",
    id,
    raw,
  );
  const { ability_id, mentor_id, effect, narration_cue, cultural_attribution } = data;
  const { stamina, focus, scaling } = data.cost;
  return {
    id,
    ability_id,
    mentor_id,
    effect,
    narration_cue,
    cultural_attribution,
    cost: { stamina, focus, scaling },
  };
}

export async function loadMentorVariants(): Promise<void> {
  const rows = await sql<{ id: string; data: unknown }[]>`
    SELECT id, data FROM mentor_variants
  `;
  // Build the local map then swap in one synchronous step, so a malformed row fails
  // loud WITHOUT wiping an already-loaded map (mirrors the Python loader's discipline).
  const map = new Map<string, MentorVariant>();
  for (const row of rows) {
    map.set(row.id, await parseMentorVariantRow(row.id, row.data));
  }
  mentorVariants.set(map);
  console.log(`Loaded ${map.size} mentor variants`);
}
