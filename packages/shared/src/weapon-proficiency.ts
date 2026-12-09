type WeaponCategory = "simple" | "martial";
type WeaponRange = "melee" | "ranged";
type WeaponKind =
  | "battleaxe"
  | "club"
  | "dagger"
  | "garrote"
  | "greataxe"
  | "greatsword"
  | "halberd"
  | "handaxe"
  | "hand_crossbow"
  | "heavy_crossbow"
  | "light_crossbow"
  | "longbow"
  | "longsword"
  | "lute"
  | "mace"
  | "quarterstaff"
  | "rapier"
  | "scimitar"
  | "shortbow"
  | "shortsword"
  | "sling"
  | "spear"
  | "tools"
  | "warhammer";

const CATEGORY_RANGES = {
  simple_melee: ["simple", "melee"],
  simple_ranged: ["simple", "ranged"],
  martial_melee: ["martial", "melee"],
  martial_ranged: ["martial", "ranged"],
} as const satisfies Record<
  `${WeaponCategory}_${WeaponRange}`,
  readonly [WeaponCategory, WeaponRange]
>;
type CategoryRangeToken = keyof typeof CATEGORY_RANGES;

const GROUP_KINDS = { martial_polearms: "halberd", martial_hammers: "warhammer" } as const;
type GroupToken = keyof typeof GROUP_KINDS;

export type WeaponProficiency =
  WeaponCategory | WeaponKind | CategoryRangeToken | GroupToken | "light_weapons" | "staff";

export interface WeaponProfile {
  weapon_category: WeaponCategory;
  weapon_range: WeaponRange;
  weapon_kind: WeaponKind;
}

export function hasWeaponProficiency(
  proficiencies: readonly WeaponProficiency[],
  weapon: WeaponProfile & { properties?: readonly string[] },
): boolean {
  return proficiencies.some((token) => {
    if (token === "simple" || token === "martial") return weapon.weapon_category === token;
    if (token in CATEGORY_RANGES) {
      const [category, range] = CATEGORY_RANGES[token as CategoryRangeToken];
      return weapon.weapon_category === category && weapon.weapon_range === range;
    }
    if (token in GROUP_KINDS) {
      return (
        weapon.weapon_category === "martial" &&
        weapon.weapon_kind === GROUP_KINDS[token as GroupToken]
      );
    }
    if (token === "light_weapons") return weapon.properties?.includes("light") ?? false;
    return weapon.weapon_kind === (token === "staff" ? "quarterstaff" : token);
  });
}
