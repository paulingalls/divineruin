import { createAudioPlayer } from "expo-audio";
import { lookupSoundscape, type TextureConfig } from "./soundscape-registry";
import { getEffectiveVolume } from "./volume";

const SAFETY_TIMEOUT_MS = 30_000;

const activeTimers = new Set<ReturnType<typeof setTimeout>>();
const liveTextures = new Set<() => void>();
let paused = false;
let gap = false;
let waiting: TextureConfig[] = [];

function randomDelay(config: TextureConfig): number {
  const min = config.minInterval * 1000;
  const max = config.maxInterval * 1000;
  return min + Math.random() * (max - min);
}

function playTexture(config: TextureConfig): void {
  const player = createAudioPlayer(config.asset);
  player.volume = getEffectiveVolume("effects") * config.volumeScale;

  const cleanup = () => {
    liveTextures.delete(cleanup);
    clearTimeout(safetyTimer);
    subscription.remove();
    player.remove();
  };
  const subscription = player.addListener("playbackStatusUpdate", (status) => {
    if (status.didJustFinish) cleanup();
  });
  const safetyTimer = setTimeout(cleanup, SAFETY_TIMEOUT_MS);
  liveTextures.add(cleanup);

  try {
    player.play();
  } catch {
    cleanup();
  }
}

function scheduleTexture(config: TextureConfig): void {
  const timer = setTimeout(() => {
    activeTimers.delete(timer);
    if (paused || gap) {
      waiting.push(config);
      return;
    }

    playTexture(config);
    scheduleTexture(config);
  }, randomDelay(config));
  activeTimers.add(timer);
}

export function startTextures(tag: string): void {
  stopTextures();
  const entry = lookupSoundscape(tag);
  if (!entry) return;
  for (const texture of entry.textures) scheduleTexture(texture);
}

export function stopTextures(): void {
  for (const timer of activeTimers) clearTimeout(timer);
  activeTimers.clear();
  waiting = [];
  for (const cleanup of liveTextures) cleanup();
}

function scheduleWaiting(): void {
  if (paused || gap) return;
  for (const config of waiting) scheduleTexture(config);
  waiting = [];
}

export function setTextureGap(silent: boolean): void {
  gap = silent;
  if (silent) {
    for (const cleanup of liveTextures) cleanup();
  } else {
    scheduleWaiting();
  }
}

export function pauseTextures(): void {
  paused = true;
}

export function resumeTextures(): void {
  paused = false;
  scheduleWaiting();
}

/** For testing — returns the number of active timers. */
export function _activeTimerCount(): number {
  return activeTimers.size;
}
