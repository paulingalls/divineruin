import type { HudHp } from "@divineruin/shared";
import { createStore } from "zustand/vanilla";

import { BrandColors } from "@/constants/theme";
import { HUD_ANCHORS } from "@/constants/hud-anchors";

// --- Types ---

export type OverlayType =
  | "dice_result"
  | "item_acquired"
  | "quest_update"
  | "xp_toast"
  | "level_up"
  | "divine_favor"
  | "hollow_echo";

export interface OverlayEntry {
  id: string;
  type: OverlayType;
  payload: Record<string, unknown>;
  createdAt: number;
  ttl: number;
}

export interface StatusEffect {
  id: string;
  name: string;
  category: "buff" | "debuff";
}

export interface ActiveObjective {
  questName: string;
  objective: string;
  updatedAt: number;
}

// A single active status condition on a combatant (M4.3, story-005). Mirrors the server
// condition packet shaped by story-004: a permissive wire shape — the closed condition
// vocabulary + icon mapping lives in condition-display.ts, not here.
export interface Condition {
  type: string;
  stacks: number;
  source: string;
}

export interface Combatant extends HudHp {
  id: string;
  name: string;
  isAlly: boolean;
  yielded: boolean;
  conditions: Condition[];
  isActive: boolean;
  wildShape?: { name: string; hpCurrent: number; hpMax: number };
}

export interface CombatTrackerState {
  round: number;
  combatants: Combatant[];
}

export interface CreationCard {
  id: string;
  title: string;
  description: string;
  category: string;
  imageUrl?: string;
}

export interface SpecializationOption {
  id: string;
  name: string;
  description: string;
}

export interface SpecializationChoiceState {
  milestoneId: string;
  options: SpecializationOption[];
}

// Qualitative Resonance state (M3.1). Mirrors the agent's ResState — the HUD shows
// only this label, never the underlying number (audio-first / no-number spec).
export type ResonanceState = "stable" | "flickering" | "overreach";

// Qualitative display for each Resonance state — label + accent color, never a
// number. Calm ash for Stable, the Veil teal (hollow) for Flickering, danger ember
// for Overreach. Lives here (not resonance-tracker.tsx) so it is unit-testable
// without importing react-native — the bun suite has no JSX renderer and the RN mock
// omits View/Text, so a .tsx import throws at module load.
export const RESONANCE_DISPLAY: Record<ResonanceState, { label: string; color: string }> = {
  stable: { label: "Stable", color: BrandColors.ash },
  flickering: { label: "Flickering", color: BrandColors.hollow },
  overreach: { label: "Overreach", color: BrandColors.ember },
};

// The seven Hollow Echo bands (M3.2). Mirrors the agent's hollow_echo._BANDS ids —
// when an Overreach cast tears the Veil, story-004 publishes HOLLOW_ECHO_RESULT
// {band}; the dramatic overlay flashes this band, never the raw d20 (same no-number
// discipline as Resonance).
export type HollowEchoBand =
  | "nothing"
  | "whisper"
  | "veil_scar"
  | "sympathetic"
  | "hollow_attention"
  | "reality_fracture"
  | "breach";

// Qualitative display for each band: a short label + accent color, scaling from calm
// (a clean "Nothing stirs") through the Veil teal to danger ember as the Veil tears.
// Lives here (not hollow-echo-overlay.tsx) so the bun suite can assert it without a
// .tsx import (mobile-bun-tsx convention).
export const HOLLOW_ECHO_DISPLAY: Record<HollowEchoBand, { label: string; color: string }> = {
  nothing: { label: "Nothing Stirs", color: BrandColors.ash },
  whisper: { label: "Whisper", color: BrandColors.ash },
  veil_scar: { label: "Veil Scar", color: BrandColors.hollow },
  sympathetic: { label: "Sympathetic Resonance", color: BrandColors.hollow },
  hollow_attention: { label: "Hollow Attention", color: BrandColors.ember },
  reality_fracture: { label: "Reality Fracture", color: BrandColors.ember },
  breach: { label: "Breach", color: BrandColors.ember },
};

// Vertical anchor (bottom inset) for the ResonanceTracker (and the Veil Ward pill,
// which shares it). The CombatTracker is full-width and anchors at bottom:80, so
// casting during combat — a core Phase-3 scenario where both mount together — would
// overlap the resonance pill (concern 843b). When combat is active, lift the pill
// above the combat tracker. A fixed lift can't cover a many-combatant tracker
// (maxHeight 30% of screen), so once CombatTracker.onLayout reports its real height
// the pill clears measuredHeight + a gap; until then it uses the fixed fallback
// (debt b52a56bc). Lives here (not resonance-tracker.tsx) so the bun suite can
// unit-test it without a .tsx import.
export const RESONANCE_TRACKER_BOTTOM_DEFAULT = HUD_ANCHORS.bottomToast;
// Fixed in-combat lift used until the tracker reports its measured height.
export const RESONANCE_TRACKER_BOTTOM_IN_COMBAT = 140;
// Clearance (px) between the measured combat tracker top and the lifted pill.
export const RESONANCE_TRACKER_GAP = 8;

export function resonanceTrackerBottom(isCombatActive: boolean, combatTrackerHeight = 0): number {
  if (!isCombatActive) return RESONANCE_TRACKER_BOTTOM_DEFAULT;
  // Before the tracker has measured itself (first frame), use the conservative fixed lift.
  if (combatTrackerHeight <= 0) return RESONANCE_TRACKER_BOTTOM_IN_COMBAT;
  // The tracker bottom sits at the default inset and grows upward; clear its full height.
  return RESONANCE_TRACKER_BOTTOM_DEFAULT + combatTrackerHeight + RESONANCE_TRACKER_GAP;
}

// --- Store ---

interface HudState {
  overlays: OverlayEntry[];
  statusEffects: StatusEffect[];
  activeObjective: ActiveObjective | null;
  questObjectiveVisible: boolean;
  combatState: CombatTrackerState | null;
  combatTrackerHeight: number;
  resonanceState: ResonanceState | null;
  veilWardActive: boolean;
  creationCards: CreationCard[];
  selectedCreationCard: string | null;
  specializationChoice: SpecializationChoiceState | null;

  pushOverlay: (type: OverlayType, payload: Record<string, unknown>, ttl?: number) => string;
  dismissOverlay: (id: string) => void;
  dismissAllOverlays: () => void;

  addStatusEffect: (effect: StatusEffect) => void;
  removeStatusEffect: (id: string) => void;
  setStatusEffects: (effects: StatusEffect[]) => void;

  setActiveObjective: (objective: ActiveObjective) => void;
  clearActiveObjective: () => void;
  setQuestObjectiveVisible: (visible: boolean) => void;

  setCombatState: (state: CombatTrackerState) => void;
  clearCombatState: () => void;
  setCombatTrackerHeight: (height: number) => void;

  setResonanceState: (state: ResonanceState) => void;

  setVeilWardActive: (active: boolean) => void;

  setCreationCards: (cards: CreationCard[]) => void;
  setSelectedCreationCard: (id: string | null) => void;
  clearCreationCards: () => void;

  setSpecializationChoice: (choice: SpecializationChoiceState) => void;
  clearSpecializationChoice: () => void;

  reset: () => void;
}

let _nextId = 0;
function generateId(): string {
  return `overlay-${++_nextId}-${Date.now()}`;
}

const INITIAL: Pick<
  HudState,
  | "overlays"
  | "statusEffects"
  | "activeObjective"
  | "questObjectiveVisible"
  | "combatState"
  | "combatTrackerHeight"
  | "resonanceState"
  | "veilWardActive"
  | "creationCards"
  | "selectedCreationCard"
  | "specializationChoice"
> = {
  overlays: [],
  statusEffects: [],
  activeObjective: null,
  questObjectiveVisible: false,
  combatState: null,
  combatTrackerHeight: 0,
  resonanceState: null,
  veilWardActive: false,
  creationCards: [],
  selectedCreationCard: null,
  specializationChoice: null,
};

export const hudStore = createStore<HudState>((set, get) => ({
  ...INITIAL,

  pushOverlay: (type, payload, ttl = 3500) => {
    const id = generateId();
    const entry: OverlayEntry = {
      id,
      type,
      payload,
      createdAt: Date.now(),
      ttl,
    };
    set(() => ({
      // Max 1 non-persistent overlay: newer replaces older
      overlays: [entry],
    }));
    return id;
  },

  dismissOverlay: (id) =>
    set((s) => ({
      overlays: s.overlays.filter((o) => o.id !== id),
    })),

  dismissAllOverlays: () => set({ overlays: [] }),

  addStatusEffect: (effect) =>
    set((s) => ({
      statusEffects: [...s.statusEffects.filter((e) => e.id !== effect.id), effect],
    })),

  removeStatusEffect: (id) =>
    set((s) => ({
      statusEffects: s.statusEffects.filter((e) => e.id !== id),
    })),

  setStatusEffects: (effects) => set({ statusEffects: effects }),

  setActiveObjective: (objective) =>
    set({ activeObjective: objective, questObjectiveVisible: true }),

  clearActiveObjective: () => set({ activeObjective: null, questObjectiveVisible: false }),

  setQuestObjectiveVisible: (visible) => set({ questObjectiveVisible: visible }),

  setCombatState: (state) => set({ combatState: state }),
  clearCombatState: () => set({ combatState: null, combatTrackerHeight: 0 }),
  setCombatTrackerHeight: (height) => set({ combatTrackerHeight: height }),

  setResonanceState: (state) => set({ resonanceState: state }),

  setVeilWardActive: (active) => set({ veilWardActive: active }),

  setCreationCards: (cards) => {
    const current = get().creationCards;
    if (
      current.length === cards.length &&
      current.length > 0 &&
      current[0].category === cards[0]?.category
    ) {
      return;
    }
    set({ creationCards: cards, selectedCreationCard: null });
  },
  setSelectedCreationCard: (id) => set({ selectedCreationCard: id }),
  clearCreationCards: () => set({ creationCards: [], selectedCreationCard: null }),

  setSpecializationChoice: (choice) => set({ specializationChoice: choice }),
  clearSpecializationChoice: () => set({ specializationChoice: null }),

  reset: () => {
    _nextId = 0;
    set(INITIAL);
  },
}));
