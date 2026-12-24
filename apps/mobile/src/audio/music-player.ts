import { Platform } from "react-native";
import { MUSIC_STATES } from "@divineruin/shared";
import { mediaRelease, watchMediaRelease } from "@/media/media-catalog";
import { isLoopingMusic, requestMediaSource } from "@/media/media-source";
import type { MixingSettings } from "./mixing";
import { LoopMixer } from "./mixing";
import { COMBAT_MUSIC, type MusicState } from "./music-registry";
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
let intent: MusicState = "silence";
let binding: ReturnType<typeof mediaRelease>;
let cancelSource: (() => void) | undefined;
let unwatchRelease: (() => void) | undefined;
let playingAsset: number | string | undefined;
let earlierRequests: MusicState[] = [];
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

function fadeOutCurrent(durationMs: number): void {
  mixer.fadeOut(durationMs, () => {
    currentMusicState = "silence";
    playingAsset = undefined;
  });
}

function requestTrack(state: MusicState): void {
  cancelSource?.();
  cancelSource = undefined;
  mixer.cancelPendingStart();
  binding = mediaRelease();

  if (state === "silence") {
    fadeOutCurrent(timings.fadeOutMs);
    return;
  }

  const play = (track: {
    asset: number | string;
    loop: boolean;
    durationMs: number;
    mixing?: MixingSettings;
    release?: () => void;
  }) => {
    if (track.loop) earlierRequests = [];
    if (track.asset === playingAsset && mixer.state !== "fadingOut") {
      track.release?.();
      return;
    }

    clearOneShotTimer();
    const waitForStart = Platform.OS === "web" && typeof track.asset === "string";
    const markPlaying = () => {
      playingAsset = track.asset;
      currentMusicState = state;
    };
    if (!waitForStart) markPlaying();
    mixer.play(
      {
        ...track,
        waitForStart,
        onStart:
          track.loop && !waitForStart
            ? undefined
            : (elapsedMs) => {
                if (waitForStart) markPlaying();
                if (track.loop || intent !== state || playingAsset !== track.asset) return;
                oneShotTimer = setTimeout(
                  () => {
                    oneShotTimer = null;
                    const corrupt =
                      state === "hollow_dissolution" &&
                      sessionStore.getState().corruptionLevel >= 3;
                    transitionToMusic(
                      corrupt ? "silence" : (earlierRequests.find(isLoopingMusic) ?? "silence"),
                    );
                  },
                  Math.max(0, track.durationMs - elapsedMs),
                );
              },
      },
      timings.fadeInMs,
      timings.crossfadeMs,
    );
  };

  const source = requestMediaSource("music", state, (media) => {
    if (!media) {
      clearOneShotTimer();
      fadeOutCurrent(timings.fadeOutMs);
      return;
    }
    play({
      asset: media.uri,
      loop: media.row.loop!,
      durationMs: media.row.duration_ms!,
      mixing: media.row.mixing,
      release: media.release,
    });
  });
  cancelSource = source.release;
  if (source.immediate) play(source.immediate);
  else if (!binding || sessionStore.getState().inCombat || !MUSIC_STATES.includes(state)) {
    fadeOutCurrent(timings.fadeOutMs);
  }
}

export function transitionToMusic(newState: MusicState): void {
  clearDelayTimer();
  clearPostCombatTimer();

  if (newState === intent && binding === mediaRelease() && (cancelSource || mixer.state === "idle"))
    return;

  if (newState === "silence") earlierRequests = [];
  else if (intent !== newState && intent !== "silence") {
    earlierRequests = [intent, ...earlierRequests.filter((state) => state !== intent)];
  }
  clearOneShotTimer();
  intent = newState;
  requestTrack(newState);
}

function combatTrack(difficulty: ReturnType<typeof sessionStore.getState>["combatDifficulty"]) {
  return difficulty === "hard" ? COMBAT_MUSIC.boss : COMBAT_MUSIC.standard;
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

  unwatchRelease = watchMediaRelease(() => requestTrack(intent));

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
        transitionToMusic(combatTrack(s.combatDifficulty));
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
  if (prevCombat) transitionToMusic(combatTrack(initial.combatDifficulty));
  else inferExplorationState();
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

  unwatchRelease?.();
  unwatchRelease = undefined;
  cancelSource?.();
  cancelSource = undefined;
  intent = "silence";
  earlierRequests = [];
  agentOverride = false;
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
  stopMusicEngine();
  timings = { ...DEFAULT_TIMINGS };
  mixer.reset();
  currentMusicState = "silence";
  playingAsset = undefined;
  binding = undefined;
}
