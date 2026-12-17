export type { Location, LocationExit, LocationCondition, HiddenElement } from "./location";

export type { Npc, NpcKnowledge, NpcQuestKnowledge, NpcSchedule } from "./npc";

export {
  INVENTORY_POOL_SINK_VALUES,
  MERCHANT_KIND_VALUES,
  type InventoryPool,
  type InventoryPoolTier2,
  type InventoryPoolTier3,
} from "./inventory_pool";

export type { Item, ItemEffect, ItemArtTemplate, ItemAttunement } from "./item";

export type { Recipe, MaterialReq, QualityBand } from "./recipe";

export type {
  Quest,
  QuestStage,
  QuestDecisionOption,
  QuestCompletionCondition,
  QuestReward,
  QuestStageComplete,
  QuestFailureCondition,
} from "./quest";

export type { Faction, ReputationTier } from "./faction";

export type {
  Archetype,
  ArchetypeHp,
  ArchetypeResource,
  PoolFormula,
  StartingSkills,
  HpCategory,
  ResourcePattern,
  MagicSource,
} from "./archetype";

export type { Ability, Cost, AbilityType, ReactionWindow } from "./ability";
export type { MentorVariant } from "./mentor_variant";
export type {
  RoleArchetype,
  RoleType,
  Disposition,
  Attributes,
  CombatAction,
  CombatStats,
  CombatVariant,
  ServiceCost,
  ArchetypeService,
} from "./role_archetype";
export type {
  Companion,
  TacticalPreference,
  RelationshipTier,
  AttackType,
  ScalingRules,
  AcThreshold,
  AttributeScalingStep,
  CompanionAttack,
  CompanionPassive,
  CompanionActive,
  CompanionReaction,
  ProgressionMilestone,
  RelationshipUnlocks,
} from "./companion";
export type { SaveConditionProfile, Spell, SpellSource, SpellTier } from "./spell";
export type {
  Milestone,
  MilestoneTier,
  MilestoneKind,
  SpecializationOption,
  Grant,
} from "./milestone";

export type { CreatureStatBlock, Attack, Hollow, Ability as CreatureAbility } from "./creature";
export { CONDITION_NAMES } from "./encounter";
export type { RegionId } from "./region";

export type {
  God,
  GodTier,
  GodTierAbility,
  GodResonance,
  GodModifier,
  GodSynergyType,
  GodSynergyRow,
  GodSynergyClause,
} from "./god";
