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

type CategoryRangeToken = `${WeaponCategory}_${WeaponRange}`;
type GroupToken = "martial_polearms" | "martial_hammers";

export type WeaponProficiency =
  WeaponCategory | WeaponKind | CategoryRangeToken | GroupToken | "light_weapons" | "staff";

export interface WeaponProfile {
  weapon_category: WeaponCategory;
  weapon_range: WeaponRange;
  weapon_kind: WeaponKind;
}
