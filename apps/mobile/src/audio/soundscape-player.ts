import { LoopMixer } from "./mixing";
import { lookupSoundscape } from "./soundscape-registry";
import { getEffectiveVolume, addVolumeListener } from "./volume";
import {
  startTextures,
  stopTextures,
  pauseTextures,
  resumeTextures,
  setTextureGap,
} from "./texture-scheduler";
import { sessionStore } from "@/stores/session-store";

const DEFAULT_TIMINGS = {
  crossfadeMs: 2500,
  fadeOutMs: 1000,
};
let timings = { ...DEFAULT_TIMINGS };

const mixer = new LoopMixer(() => getEffectiveVolume("ambience"), 0.4, setTextureGap);
let currentTag = "";
let removeVolumeListener: (() => void) | null = null;
let storeUnsubscribe: (() => void) | null = null;

export function transitionToSoundscape(tag: string): void {
  if (tag === currentTag && mixer.state === "playing") return;

  const entry = tag ? lookupSoundscape(tag) : null;
  if (!entry) {
    fadeOutSoundscape(timings.crossfadeMs);
    return;
  }

  mixer.play({ ...entry, loop: true }, timings.crossfadeMs, timings.crossfadeMs);
  currentTag = tag;
  startTextures(tag);
}

export function fadeOutSoundscape(durationMs: number = timings.fadeOutMs): void {
  stopTextures();
  mixer.fadeOut(durationMs, () => {
    currentTag = "";
  });
}

export function setDucking(ducked: boolean): void {
  mixer.setSpeaking(ducked);
}

export function startSoundscapeEngine(): void {
  // Idempotent — don't stack subscriptions on reconnect
  if (storeUnsubscribe) return;

  removeVolumeListener = addVolumeListener((bus) => {
    if (bus === "ambience" || bus === "master") {
      mixer.updateVolume();
    }
  });

  let prevAmbient = sessionStore.getState().locationContext?.ambientSounds ?? "";
  let prevCombat = sessionStore.getState().inCombat;

  storeUnsubscribe = sessionStore.subscribe((s) => {
    const newAmbient = s.locationContext?.ambientSounds ?? "";
    if (newAmbient !== prevAmbient) {
      prevAmbient = newAmbient;
      transitionToSoundscape(newAmbient);
    }

    if (s.inCombat !== prevCombat) {
      prevCombat = s.inCombat;
      if (s.inCombat) {
        pauseTextures();
      } else {
        resumeTextures();
      }
    }
  });

  if (prevCombat) pauseTextures();
  else resumeTextures();

  // Play initial soundscape if already set
  if (prevAmbient) {
    transitionToSoundscape(prevAmbient);
  }
}

export function stopSoundscapeEngine(): void {
  if (removeVolumeListener) {
    removeVolumeListener();
    removeVolumeListener = null;
  }
  if (storeUnsubscribe) {
    storeUnsubscribe();
    storeUnsubscribe = null;
  }

  fadeOutSoundscape();
}

/** For testing — returns current engine state. */
export function _getState(): LoopMixer["state"] {
  return mixer.state;
}

/** For testing — shrink fade durations so timers complete in ~1 tick. */
export function _setDurationsForTesting(overrides: Partial<typeof DEFAULT_TIMINGS>): void {
  timings = { ...timings, ...overrides };
}

/** For testing — resets all state without fade. */
export function _resetForTesting(): void {
  timings = { ...DEFAULT_TIMINGS };
  stopTextures();
  mixer.reset();
  resumeTextures();
  currentTag = "";
  if (removeVolumeListener) {
    removeVolumeListener();
    removeVolumeListener = null;
  }
  if (storeUnsubscribe) {
    storeUnsubscribe();
    storeUnsubscribe = null;
  }
}
