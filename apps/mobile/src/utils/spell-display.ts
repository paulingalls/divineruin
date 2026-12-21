import type { SessionInit } from "@divineruin/shared/wire/game_event";

import { BrandColors } from "@/constants/theme";

// The Bun React Native mock omits View and Text, so the display tests load this formatter outside the sheet component.
export interface SpellDisplayRow {
  name: string;
  tierLabel: string;
  focusBadge: string;
  preparedColor: string;
}

type SessionSpell = SessionInit["spells"]["core"][number];

const TIER_LABELS: Record<SessionSpell["spell_tier"], string> = {
  cantrip: "Cantrip",
  minor: "Minor",
  standard: "Standard",
  major: "Major",
  supreme: "Supreme",
};

export function formatSpellTierLabel(tier: SessionSpell["spell_tier"]): string {
  return TIER_LABELS[tier];
}

export function formatSpellDisplayRow(row: SessionSpell): SpellDisplayRow {
  return {
    name: row.name,
    tierLabel: formatSpellTierLabel(row.spell_tier),
    focusBadge: `${row.focus_cost} Focus`,
    preparedColor: row.is_prepared ? BrandColors.hollow : BrandColors.ash,
  };
}
