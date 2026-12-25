export interface HiddenElement {
  id: string;
  discover_skill: string;
  dc: number;
  description: string;
  // M6: binds the element to an examinable target (a key_feature or exit id) so
  // check(skill, target) can scope discovery. Optional; the target-matching
  // contract is owned by the discovery verb (story-002).
  attaches_to?: string;
  guaranteed?: boolean;
}

interface GateContent {
  requires?: Record<string, unknown>;
  blocked_hint?: string;
  open_hint?: string;
}

export interface LocationExit extends GateContent {
  destination: string;
  one_way?: boolean;
}

export interface LocationCondition {
  description_override?: string;
  atmosphere?: string;
  atmosphere_add?: string;
  npcs_add?: string[];
  key_features_add?: string[];
  new_encounters?: string[];
  danger_level?: number;
  danger_level_add?: number;
}

export interface Location extends GateContent {
  terrain: string;
  id: string;
  name: string;
  tier: 1 | 2;
  district: string;
  region: string;
  tags: string[];
  description?: string;
  atmosphere: string;
  key_features?: string[];
  hidden_elements?: HiddenElement[];
  exits: Record<string, LocationExit>;
  conditions?: Record<string, LocationCondition>;
  ambient_sounds?: string;
  ambient_sounds_night?: string;
  danger_level?: number;
  recommended_level?: number;
  // Travel navigation category (M4.6b). One of the Python travel.NAVIGATION_DC keys
  // (established_road / known_trail / unmarked_wilderness / dense_forest / underground /
  // hollow_corrupted); the agent maps it to a navigation DC. Present only on travel-reachable
  // wilderness/road locations; the canonical key set is owned + enforced Python-side.
  navigation?: string;
  // Settlement size + flavor (M6.2), agent-consumed for NPC-population generation. Orthogonal
  // to region_type. Present only on populated settlements; dungeon/wilderness locations omit
  // both.
  settlement_tier?: string;
  personality?: string;
  // Ambient foraging materials by rarity bucket (M4.6c). Keys are the Python gathering
  // resolver's rarity vocab (common / uncommon / rare — gathering.RARITY_ORDER, the SSOT);
  // values are material ids from materials_catalog.json. The bucket reflects regional
  // availability, NOT a material's intrinsic catalog rarity. Present only on wilderness
  // locations (dungeon foraging uses fixed gathering_nodes); cities omit it.
  resource_table?: Record<string, string[]>;
}
