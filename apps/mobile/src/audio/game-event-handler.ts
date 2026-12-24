import { handlePatronAbilitiesUpdated } from "./patron-abilities";
import { playSfx } from "./sfx-player";
import { hapticDiceRoll, hapticItemAcquired, hapticLevelUp } from "./haptics";
import { overrideMusicState } from "./music-player";
import { bindSessionMedia, prefetchSessionMedia } from "@/media/media-source";
import * as E from "./event-types";
import Constants from "expo-constants";
import { getApiBase, resolveApiUrl } from "@/utils/base-url";
import type { ReceivedDataMessage } from "@/livekit";
import { sessionStore } from "@/stores/session-store";
import { mapAdmittedSessionSummary } from "@/session/session-summary";
import { characterStore } from "@/stores/character-store";
import { authStore } from "@/stores/auth-store";
import { transcriptStore } from "@/stores/transcript-store";
import { hudStore } from "@/stores/hud-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { parseGameEvent } from "./game-event-parsing";
import type { DataChannelEvent } from "./game-event-parsing";
import { applyInventorySnapshot } from "./inventory-refresh";
import { handleCombatHud, handleHpChanged } from "./game-event-hp";
import { mapAdmittedLocations } from "./game-event-map";
import { handleSessionInit } from "./game-event-session-init";
import { handleTranscriptPortraits, showCompanionPortrait } from "./transcript-portrait-gate";

/** Allowlist for safe API sub-paths (alphanumeric, hyphens, underscores, dots, slashes). */
const SAFE_API_PATH_RE = /^\/api\/[a-zA-Z0-9/_.-]+$/;

/** Delay before playing dice result stinger (matches tumble animation duration). */
export const DICE_STINGER_DELAY_MS = 600;
/** TTL for dice roll overlay — longer than default to account for tumble animation. */
export const DICE_ROLL_TTL_MS = 5000;
/** TTL for the dramatic Hollow Echo band overlay — lingers so the band is glanceable. */
export const HOLLOW_ECHO_TTL_MS = 5000;
let _diceStingerTimer: ReturnType<typeof setTimeout> | null = null;

// Trust only the DM/agent participant. A player co-participant is Standard-kind;
// isAgent gates out forged game_events (fake HP/XP) from other players.
export function isDmSender(from: { isAgent?: boolean } | undefined): boolean {
  return from?.isAgent === true;
}

export function handleGameEventMessage(msg: ReceivedDataMessage): void {
  if (!isDmSender(msg.from)) return;
  const event = parseGameEvent(msg.payload);
  if (event) {
    console.log("[game-events] received:", event.type);
    handleGameEvent(event);
  }
}

function getLocalPlayerId() {
  return authStore.getState().playerId ?? characterStore.getState().character?.playerId;
}

function targetsLocalPlayer(playerId: string): boolean {
  const localPlayerId = getLocalPlayerId();
  return !localPlayerId || playerId === localPlayerId;
}

// Older event payloads may omit the recipient in solo sessions.
function isEventForLocalPlayer(playerId: unknown): boolean {
  return typeof playerId !== "string" || targetsLocalPlayer(playerId);
}

export function handleGameEvent(event: DataChannelEvent): void {
  switch (event.type) {
    case E.PLAY_SOUND:
      playSfx(event.sound_name);
      return;

    case E.DICE_ROLL:
      playSfx("dice_roll");
      hapticDiceRoll();
      hudStore.getState().pushOverlay(
        "dice_result",
        {
          roll: event.roll,
          modifier: event.modifier,
          total: event.total,
          success: event.success,
          rollType: event.roll_type,
          narrative: event.narrative,
          // Forward the agent's dramatic flag (boolean | undefined) so the overlay can
          // gate its tumble-and-reveal on it (story-006).
          dramatic: event.dramatic,
        },
        DICE_ROLL_TTL_MS,
      );
      if (_diceStingerTimer) clearTimeout(_diceStingerTimer);
      _diceStingerTimer =
        event.success !== undefined
          ? setTimeout(() => {
              _diceStingerTimer = null;
              playSfx(event.success ? "success_sting" : "fail_sting");
            }, DICE_STINGER_DELAY_MS)
          : null;
      return;

    case E.PATRON_ABILITIES_UPDATED:
      handlePatronAbilitiesUpdated(event);
      return;
    case E.SESSION_INIT:
      if (!targetsLocalPlayer(event.character.player_id)) return;
      handleSessionInit(event);
      return;

    case E.LOCATION_CHANGED:
      sessionStore.getState().setLocationContext({
        locationId: event.new_location,
        locationName: event.location_name,
        atmosphere: event.atmosphere,
        region: event.region,
        tags: event.tags,
        ambientSounds: event.ambient_sounds,
        timeOfDay: event.time_of_day,
      });
      prefetchSessionMedia(event.media_prefetch ?? []);
      characterStore.getState().updateLocation(event.new_location, event.location_name);
      panelStore.getState().mergeMapLocations(mapAdmittedLocations(event.map_locations));
      panelStore.getState().addVisitedLocation(event.new_location, event.connections);
      return;

    case E.TIME_OF_DAY_CHANGED:
      sessionStore.getState().setLocationPeriod(event.location_id, {
        timeOfDay: event.time_of_day,
        atmosphere: event.atmosphere,
        ambientSounds: event.ambient_sounds,
      });
      return;

    case E.COMBAT_STARTED: {
      const ss = sessionStore.getState();
      ss.setCombatDifficulty(event.difficulty);
      ss.setCombat(true);
      playSfx("sword_clash");
      return;
    }

    case E.HOLLOW_CORRUPTION_CHANGED:
      if (targetsLocalPlayer(event.player_id)) {
        sessionStore.getState().setCorruptionLevel(event.level);
      }
      return;

    case E.SET_MUSIC_STATE:
      if (event.release_id !== undefined) bindSessionMedia(event.release_id);
      overrideMusicState(event.music_state);
      return;

    case E.COMBAT_ENDED:
      sessionStore.getState().setCombat(false);
      hudStore.getState().clearCombatState();
      return;

    case E.COMBAT_UI_UPDATE:
      handleCombatHud(event);
      return;

    case E.XP_AWARDED:
      if (isEventForLocalPlayer(event.player_id)) {
        characterStore.getState().updateXp(event.new_xp, event.new_level);
        const xpGained = event.amount;
        if (event.leveled_up) {
          hudStore.getState().pushOverlay(
            "level_up",
            {
              newLevel: event.new_level,
              xpGained,
              className: characterStore.getState().character?.className,
            },
            5000,
          );
          playSfx("level_up_sting");
          hapticLevelUp();
        } else {
          hudStore.getState().pushOverlay("xp_toast", { xpGained }, 2500);
        }
      }
      return;

    case E.HP_CHANGED:
      handleHpChanged(event);
      return;

    case E.CURRENCY_GAINED:
    case E.CURRENCY_SPENT: {
      const localPlayerId =
        authStore.getState().playerId ?? characterStore.getState().character?.playerId;
      const { characterDetail, setCharacterDetail } = panelStore.getState();
      if (localPlayerId && event.player_id === localPlayerId && characterDetail) {
        setCharacterDetail({ ...characterDetail, gold: event.new_balance });
      }
      return;
    }

    case E.RESONANCE_CHANGED: {
      if (targetsLocalPlayer(event.caster_id)) {
        hudStore.getState().setResonanceState(event.state);
      }
      return;
    }

    case E.HOLLOW_ECHO_RESULT:
      hudStore.getState().pushOverlay("hollow_echo", { band: event.band }, HOLLOW_ECHO_TTL_MS);
      return;

    case E.VEIL_WARD_CHANGED:
      // A ward covers every caster in a fight or place, so every client updates its indicator.
      hudStore.getState().setVeilWardActive(event.active);
      return;

    case E.SESSION_END: {
      if (!isEventForLocalPlayer(event.player_id)) return;
      const store = sessionStore.getState();
      if (event.cancelled === true) {
        store.setSessionSummary(null);
        store.setPhase("active");
        return;
      }
      if (store.phase === "summary") return;
      store.setSessionSummary(
        mapAdmittedSessionSummary(event, store.locationContext?.locationId ?? ""),
      );
      store.setPhase("summary");
      return;
    }

    case E.TRANSCRIPT_ENTRY:
      transcriptStore.getState().addEntry({
        speaker: event.speaker,
        playerId: event.player_id,
        character: event.character,
        emotion: event.emotion,
        text: event.text,
        timestamp: event.timestamp,
      });
      handleTranscriptPortraits(event.speaker, event.character);
      return;

    case E.COMPANION_CUE:
      showCompanionPortrait(event.voice_id);
      return;

    case E.ITEM_ACQUIRED:
      if (isEventForLocalPlayer(event.player_id)) {
        hudStore.getState().pushOverlay("item_acquired", {
          name: event.name,
          description: event.description,
          rarity: event.rarity,
          stats: event.stats,
          image_url: event.image_url,
        });
        playSfx("item_pickup");
        hapticItemAcquired();
      }
      return;

    case E.QUEST_UPDATED: {
      const questHud = hudStore.getState();
      const panel = panelStore.getState();
      let isCompleted = event.completed === true;
      let objective = event.objective;
      let newStage = event.new_stage;
      let targetLocationId = event.target_location_id;
      if (event.members !== undefined) {
        const localPlayerId = getLocalPlayerId();
        if (!localPlayerId || !Object.hasOwn(event.members, localPlayerId)) return;
        const place = event.members[localPlayerId];
        isCompleted = "completed" in place;
        objective = "stage_id" in place ? place.objective : "";
        targetLocationId = "stage_id" in place ? place.target_location_id : undefined;
        newStage = undefined;
        if ("stage_id" in place) {
          // A quest started this session is absent from the log until the next snapshot.
          const quest = panel.quests.find(({ questId }) => questId === event.quest_id);
          const index = quest?.stages.findIndex(({ id }) => id === place.stage_id) ?? -1;
          if (index >= 0) newStage = index;
        }
      }
      questHud.pushOverlay("quest_update", {
        questName: event.quest_name,
        objective,
        status: isCompleted ? "completed" : event.status,
        stageName: event.stage_name,
      });
      if (isCompleted) {
        questHud.clearActiveObjective();
        if (event.quest_id !== undefined) {
          panel.completeQuest(event.quest_id);
        }
      } else {
        questHud.setActiveObjective({
          questName: event.quest_name,
          objective,
          updatedAt: Date.now(),
        });
        if (event.quest_id !== undefined && newStage !== undefined) {
          panel.advanceQuest(event.quest_id, newStage, targetLocationId);
        }
      }
      playSfx("quest_sting");
      return;
    }

    case E.STATUS_EFFECT: {
      const hud = hudStore.getState();
      if (event.action === "remove") {
        hud.removeStatusEffect(event.effect_id);
      } else {
        hud.addStatusEffect({
          id: event.effect_id,
          name: event.name,
          category: event.category,
        });
      }
      return;
    }

    case E.CREATION_CARDS:
      hudStore.getState().setCreationCards(
        event.cards.map(({ image_url, ...card }) => ({
          ...card,
          imageUrl:
            image_url === undefined ? undefined : resolveApiUrl(image_url, getApiBase(Constants)),
        })),
      );
      return;

    case E.CREATION_CARD_SELECTED:
      hudStore.getState().setSelectedCreationCard(event.value);
      return;

    case E.SPECIALIZATION_CHOICE: {
      if (!targetsLocalPlayer(event.player_id)) return;
      hudStore.getState().setSpecializationChoice({
        milestoneId: event.milestone_id,
        options: event.options.map(({ id, name, description }) => ({ id, name, description })),
      });
      return;
    }

    case E.DIVINE_FAVOR_CHANGED:
      if (!isEventForLocalPlayer(event.player_id)) return;
      characterStore.getState().updateDivineFavor(event.new_level, event.max);
      if (event.amount !== 0) {
        hudStore
          .getState()
          .pushOverlay(
            "divine_favor",
            { amount: event.amount, patronId: event.patron_id, newLevel: event.new_level },
            2000,
          );
      }
      return;

    case E.PLAYER_PORTRAIT_READY:
      if (
        event.url.length <= 256 &&
        !event.url.includes("..") &&
        SAFE_API_PATH_RE.test(event.url) &&
        event.url.startsWith("/api/assets/")
      ) {
        characterStore.getState().updatePortraitUrl(event.url);
        portraitStore.getState().setPlayerPortraitUrl(event.url);
      }
      return;

    case E.INVENTORY_UPDATED:
      applyInventorySnapshot(event);
      return;

    case E.SKILL_TIER_ADVANCED:
    case E.LEVEL_UP:
    case E.ITEM_DURABILITY_HIT:
    case E.DISPOSITION_CHANGED:
    case E.WORLD_EVENT:
      return;
  }

  event satisfies never;
}
