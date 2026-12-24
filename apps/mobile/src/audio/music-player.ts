import { LoopMixer } from "./mixing";
import { lookupMusic, type MusicState } from "./music-registry";
import { getEffectiveVolume, addVolumeListener } from "./volume";
import { sessionStore } from "@/stores/session-store";

const DEFAULT_TIMINGS = {
  crossfadeMs: 4000,
  fadeInMs: 3000,
  fadeOutMs: 2000,
  explorationDelayMs: 5000,
  postCombatSilenceMs: 3000,
};
let timings = { ...DEFAULT_TIMINGS };

const mixer = new LoopMixer(() => getEffectiveVolume("music"), 0.3);
let currentMusicState: MusicState = "silence";
let removeVolumeListener: (() => void) | null = null;
let storeUnsubscribe: (() => void) | null = null;
let agentOverride = false;
let previousMusicState: MusicState = "silence";
let oneShotTimer: ReturnType<typeof setTimeout> | null = null;
let delayTimer: ReturnType<typeof setTimeout> | null = null;
let postCombatTimer: ReturnType<typeof setTimeout> | null = null;

function clearOneShotTimer(): void {
  if (oneShotTimer) {
    clearTimeout(oneShotTimer);
    oneShotTimer = null;
  }
}

function clearDelayTimer(): void {
  if (delayTimer) {
    clearTimeout(delayTimer);
    delayTimer = null;
  }
}

function clearPostCombatTimer(): void {
  if (postCombatTimer) {
    clearTimeout(postCombatTimer);
    postCombatTimer = null;
  }
}

function isOneShot(musicState: MusicState): boolean {
  return musicState === "wonder" || musicState === "hollow_dissolution";
}

function fadeOutCurrent(durationMs: number): void {
  mixer.fadeOut(durationMs, () => {
    currentMusicState = "silence";
  });
}

export function transitionToMusic(newState: MusicState): void {
  clearDelayTimer();
  clearPostCombatTimer();

  if (newState === currentMusicState && mixer.state === "playing") return;

  // Clear any running one-shot timer
  clearOneShotTimer();

  if (newState === "silence") {
    previousMusicState = currentMusicState;
    fadeOutCurrent(timings.fadeOutMs);
    return;
  }

  const entry = lookupMusic(newState);
  if (!entry) {
    fadeOutCurrent(timings.fadeOutMs);
    return;
  }

  // Save previous state for one-shots
  if (isOneShot(newState)) {
    previousMusicState = mixer.state === "fadingOut" ? "silence" : currentMusicState;
  }

  mixer.play(entry, timings.fadeInMs, timings.crossfadeMs);
  currentMusicState = newState;

  // Schedule return from one-shot
  if (isOneShot(newState)) {
    oneShotTimer = setTimeout(() => {
      oneShotTimer = null;
      if (currentMusicState !== newState) return;
      if (newState === "hollow_dissolution") {
        const corruption = sessionStore.getState().corruptionLevel;
        transitionToMusic(corruption >= 3 ? "silence" : previousMusicState);
      } else {
        transitionToMusic(previousMusicState);
      }
    }, entry.durationMs);
  }
}

export function setMusicDucking(ducked: boolean): void {
  mixer.setSpeaking(ducked);
}

export function overrideMusicState(musicState: MusicState): void {
  agentOverride = true;
  transitionToMusic(musicState);
}

function inferExplorationState(): void {
  const { corruptionLevel, locationContext } = sessionStore.getState();

  if (corruptionLevel >= 3) {
    transitionToMusic("hollow_dissolution");
    return;
  }
  if (corruptionLevel >= 1) {
    transitionToMusic("tension");
    return;
  }

  const tags = locationContext?.tags ?? [];
  const socialTags = ["town", "social", "tavern", "temple"];
  if (tags.some((t) => socialTags.includes(t))) {
    delayTimer = setTimeout(() => {
      delayTimer = null;
      if (!sessionStore.getState().inCombat && !agentOverride) {
        transitionToMusic("exploration");
      }
    }, timings.explorationDelayMs);
    return;
  }

  transitionToMusic("silence");
}

export function startMusicEngine(): void {
  if (storeUnsubscribe) return;

  removeVolumeListener = addVolumeListener((bus) => {
    if (bus === "music" || bus === "master") {
      mixer.updateVolume();
    }
  });

  const initial = sessionStore.getState();
  let prevCombat = initial.inCombat;
  let prevCorruption = initial.corruptionLevel;
  let prevLocationId = initial.locationContext?.locationId ?? "";

  storeUnsubscribe = sessionStore.subscribe((s) => {
    // Combat transitions
    if (s.inCombat !== prevCombat) {
      prevCombat = s.inCombat;
      if (s.inCombat) {
        clearDelayTimer();
        clearPostCombatTimer();
        agentOverride = false;
        clearOneShotTimer();
        transitionToMusic(s.combatDifficulty === "hard" ? "combat_boss" : "combat_standard");
      } else {
        clearPostCombatTimer();
        transitionToMusic("silence");
        postCombatTimer = setTimeout(() => {
          postCombatTimer = null;
          if (!sessionStore.getState().inCombat) {
            inferExplorationState();
          }
        }, timings.postCombatSilenceMs);
      }
      return;
    }

    // Corruption transitions
    if (s.corruptionLevel !== prevCorruption) {
      prevCorruption = s.corruptionLevel;
      if (!s.inCombat && !agentOverride) {
        if (s.corruptionLevel >= 3) {
          transitionToMusic("hollow_dissolution");
        } else if (s.corruptionLevel >= 1) {
          transitionToMusic("tension");
        } else {
          inferExplorationState();
        }
      }
      return;
    }

    // Location transitions
    const newLocationId = s.locationContext?.locationId ?? "";
    if (newLocationId !== prevLocationId) {
      prevLocationId = newLocationId;
      agentOverride = false;
      if (!s.inCombat) {
        inferExplorationState();
      }
    }
  });

  // Play initial state if appropriate
  if (!prevCombat) {
    inferExplorationState();
  }
}

export function stopMusicEngine(): void {
  if (removeVolumeListener) {
    removeVolumeListener();
    removeVolumeListener = null;
  }
  if (storeUnsubscribe) {
    storeUnsubscribe();
    storeUnsubscribe = null;
  }

  clearOneShotTimer();
  clearDelayTimer();
  clearPostCombatTimer();
  fadeOutCurrent(timings.fadeOutMs);
}

/** For testing — returns current player state. */
export function _getState(): LoopMixer["state"] {
  return mixer.state;
}

/** For testing — returns current music state. */
export function _getMusicState(): MusicState {
  return currentMusicState;
}

/** For testing — shrink fade/delay durations so timers complete in ~1 tick. */
export function _setDurationsForTesting(overrides: Partial<typeof DEFAULT_TIMINGS>): void {
  timings = { ...timings, ...overrides };
}

/** For testing — resets all state without fade. */
export function _resetForTesting(): void {
  timings = { ...DEFAULT_TIMINGS };
  mixer.reset();
  clearOneShotTimer();
  clearDelayTimer();
  clearPostCombatTimer();
  currentMusicState = "silence";
  previousMusicState = "silence";
  agentOverride = false;
  if (removeVolumeListener) {
    removeVolumeListener();
    removeVolumeListener = null;
  }
  if (storeUnsubscribe) {
    storeUnsubscribe();
    storeUnsubscribe = null;
  }
}
