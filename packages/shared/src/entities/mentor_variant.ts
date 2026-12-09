// A mentor-taught variant replaces the base ability’s cost, effect and narration.

import type { Cost } from "./ability";

export interface MentorVariant {
  id: string;
  ability_id: string;
  mentor_id: string;
  cost: Cost;
  effect: string;
  narration_cue: string;
  cultural_attribution: string;
}
