import { createStore } from "zustand/vanilla";

import type { SpellRow } from "@/utils/spell-display";

export type PanelTab = "character" | "inventory" | "quests" | "map";

import type { PatronAbility, PatronSnapshot } from "@/audio/patron-abilities";

export interface CharacterDetail {
  abilities?: PatronAbility[];
  race: string;
  attributes: {
    strength: number;
    dexterity: number;
    constitution: number;
    intelligence: number;
    wisdom: number;
    charisma: number;
  };
  ac: number;
  proficiencies: string[];
  savingThrowProficiencies: string[];
  equipment: {
    main_hand: Record<string, unknown> | null;
    armor: Record<string, unknown> | null;
    shield: Record<string, unknown> | null;
  };
  gold: number;
  divineFavor: { patron: string; level: number; max: number } | null;
  spells?: { core: SpellRow[]; learned: SpellRow[] };
}

export type ItemRarity = "common" | "uncommon" | "rare" | "legendary";

export interface InventoryItem {
  id: string;
  name: string;
  type: string;
  rarity: ItemRarity;
  description: string;
  weight: number;
  effects: Record<string, unknown>[];
  lore: string;
  value_base: number;
  quantity: number;
  equipped: boolean;
  tainted: boolean;
  stolen_from: string | null;
  imageUrl?: string;
}

export interface QuestStage {
  id: string;
  name: string;
  objective: string;
  completed: boolean;
  targetLocationId?: string;
}

export interface QuestView {
  questId: string;
  questName: string;
  type: string;
  currentStage: number;
  stages: QuestStage[];
  hints: string[];
  status: "active" | "completed" | "failed";
}

export type MapPosition = { x: number; y: number; label: string; region: string };

export interface MapNode {
  locationId: string;
  visited: boolean;
  connections: string[];
}

interface PanelState {
  isOpen: boolean;
  activeTab: PanelTab;

  characterDetail: CharacterDetail | null;
  patronSnapshot: PatronSnapshot | null;
  inventory: InventoryItem[];
  inventoryGeneration: number;
  inventoryOwner: string | null;
  inventoryRevision: string | null;
  resetInventory: (owner: string | null) => void;
  acceptInventory: (owner: string, revision: string, items: InventoryItem[]) => void;
  inventoryRefreshError: string | null;
  inventoryRefreshRequest: number;
  setInventoryRefreshError: (error: string | null) => void;
  requestInventoryRefresh: () => void;
  quests: QuestView[];
  mapProgress: MapNode[];
  mapLocations: ReadonlyMap<string, MapPosition>;

  openPanel: (tab?: PanelTab) => void;
  closePanel: () => void;
  setActiveTab: (tab: PanelTab) => void;

  setCharacterDetail: (detail: CharacterDetail) => void;
  setInventory: (items: InventoryItem[]) => void;
  setQuests: (quests: QuestView[]) => void;
  advanceQuest: (questId: string, newStage: number) => void;
  completeQuest: (questId: string) => void;
  setMapProgress: (nodes: MapNode[]) => void;
  setMapLocations: (positions: ReadonlyMap<string, MapPosition>) => void;
  mergeMapLocations: (positions: ReadonlyMap<string, MapPosition>) => void;
  addVisitedLocation: (locationId: string, connections: string[]) => void;

  reset: () => void;
}

const INITIAL_STATE = {
  isOpen: false,
  activeTab: "character" as PanelTab,
  characterDetail: null,
  patronSnapshot: null,
  inventory: [],
  inventoryOwner: null,
  inventoryRevision: null,
  inventoryRefreshError: null,
  quests: [],
  mapProgress: [],
  mapLocations: new Map<string, MapPosition>(),
};

export function createPanelStore() {
  return createStore<PanelState>((set) => ({
    ...INITIAL_STATE,
    inventoryGeneration: 0,
    inventoryRefreshRequest: 0,

    openPanel: (tab) => set((s) => ({ isOpen: true, activeTab: tab ?? s.activeTab })),

    closePanel: () => set({ isOpen: false }),

    setActiveTab: (tab) => set({ activeTab: tab }),

    setCharacterDetail: (detail) => set({ characterDetail: detail }),

    setInventory: (items) =>
      set((s) =>
        s.inventoryOwner !== null || s.inventoryRevision !== null
          ? s
          : { inventory: items, inventoryGeneration: s.inventoryGeneration + 1 },
      ),
    resetInventory: (owner) =>
      set((s) => ({
        inventory: [],
        inventoryOwner: owner,
        inventoryRevision: null,
        inventoryRefreshError: null,
        inventoryGeneration: s.inventoryGeneration + 1,
      })),
    acceptInventory: (owner, revision, items) =>
      set((s) => {
        if (s.inventoryOwner !== null && s.inventoryOwner !== owner) return s;
        if (s.inventoryRevision !== null && BigInt(revision) <= BigInt(s.inventoryRevision))
          return s;
        return {
          inventory: items,
          inventoryOwner: owner,
          inventoryRevision: revision,
          inventoryGeneration: s.inventoryGeneration + 1,
        };
      }),
    setInventoryRefreshError: (error) => set({ inventoryRefreshError: error }),
    requestInventoryRefresh: () =>
      set((s) => ({ inventoryRefreshRequest: s.inventoryRefreshRequest + 1 })),

    setQuests: (quests) => set({ quests }),

    advanceQuest: (questId, newStage) =>
      set((s) => ({
        quests: s.quests.map((q) =>
          q.questId === questId
            ? {
                ...q,
                currentStage: newStage,
                stages: q.stages.map((st, i) => (i < newStage ? { ...st, completed: true } : st)),
              }
            : q,
        ),
      })),

    completeQuest: (questId) =>
      set((s) => ({
        // A finished quest: status "completed" moves it to the panel's COMPLETED section and
        // all stages read done. Matches the reload path (session_init only loads active quests,
        // so a completed quest naturally leaves the log on the next reload).
        quests: s.quests.map((q) =>
          q.questId === questId
            ? {
                ...q,
                status: "completed" as const,
                currentStage: q.stages.length,
                stages: q.stages.map((st) => ({ ...st, completed: true })),
              }
            : q,
        ),
      })),

    setMapProgress: (nodes) => set({ mapProgress: nodes }),
    setMapLocations: (positions) => set({ mapLocations: positions }),
    mergeMapLocations: (positions) =>
      set((s) => ({ mapLocations: new Map([...s.mapLocations, ...positions]) })),

    addVisitedLocation: (locationId, connections) =>
      set((s) => {
        const existing = s.mapProgress.find((n) => n.locationId === locationId);
        if (existing && existing.visited) return s;

        let newNodes: MapNode[];
        if (existing) {
          // Promote stub to visited
          newNodes = s.mapProgress.map((n) =>
            n.locationId === locationId ? { ...n, visited: true, connections } : n,
          );
        } else {
          // Add new visited node
          newNodes = [...s.mapProgress, { locationId, visited: true, connections }];
        }
        // Add unvisited stubs for connections that don't exist yet
        for (const connId of connections) {
          if (!newNodes.find((n) => n.locationId === connId)) {
            newNodes.push({ locationId: connId, visited: false, connections: [] });
          }
        }
        return { mapProgress: newNodes };
      }),

    reset: () => set((s) => ({ ...INITIAL_STATE, inventoryGeneration: s.inventoryGeneration + 1 })),
  }));
}

export const panelStore = createPanelStore();
