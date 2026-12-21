import type { Recharge } from "./action_contracts";

export type StillEffect =
  | {
      kind: "rejection";
      save: "WIS";
      dc: number;
      radius_ft: number;
      recharge: Extract<Recharge, { kind: "roll" }>;
    }
  | {
      kind: "final_stillness";
      save: "WIS";
      dc: number;
      minimum_destroyed_anchors: number;
      duration_dice: string;
      recharge: { kind: "encounter"; uses: 1 };
    }
  | {
      kind: "illusion";
      check_skill: "investigation";
      dc: number;
      recharge: { kind: "round"; uses: 1 };
    };
