import { LoopMixer } from "./mixing";
import { lookupTexture, type TextureConfig } from "./soundscape-registry";
import { bindMediaRelease, mediaRelease, type MediaRow } from "@/media/media-catalog";
import { requestMediaSource } from "@/media/media-source";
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
let binding: ReturnType<typeof mediaRelease>;
let cancelSource: (() => void) | undefined;
let playingAsset: number | string | undefined;
let removeVolumeListener: (() => void) | null = null;
let storeUnsubscribe: (() => void) | null = null;

function textureConfigs(row: MediaRow): TextureConfig[] {
  return (row.textures ?? []).flatMap((texture) => {
    const asset = lookupTexture(texture.texture_id);
    if (asset === null) {
      console.warn(`[media] Unknown texture ${texture.texture_id} in ${row.id}`);
      return [];
    }
    return [
      {
        asset,
        minInterval: texture.min_interval,
        maxInterval: texture.max_interval,
        volumeScale: texture.volume_scale,
      },
    ];
  });
}

export function transitionToSoundscape(tag: string): void {
  const nextBinding = mediaRelease();
  if (tag === currentTag && binding === nextBinding && cancelSource) return;
  cancelSource?.();
  cancelSource = undefined;
  currentTag = tag;
  binding = nextBinding;

  if (!tag) {
    fadeOutSoundscape(timings.crossfadeMs);
    return;
  }

  const playBed = () => {
    const bed = source.immediate;
    if (bed && playingAsset !== bed.asset) {
      mixer.play({ ...bed, loop: true }, Math.min(500, timings.crossfadeMs), timings.crossfadeMs);
      playingAsset = bed.asset;
      startTextures(bed.textures);
    } else if (!bed) {
      stopTextures();
      mixer.fadeOut(timings.crossfadeMs, () => {});
      playingAsset = undefined;
    }
  };
  const source = requestMediaSource(
    "soundscape",
    tag,
    (media) => {
      if (!media) {
        playBed();
        return;
      }
      mixer.play(
        { asset: media.uri, loop: true, mixing: media.row.mixing, release: media.release },
        Math.min(500, timings.crossfadeMs),
        timings.crossfadeMs,
      );
      playingAsset = media.uri;
      startTextures(textureConfigs(media.row));
    },
    undefined,
    playBed,
  );
  cancelSource = source.release;
  if (!source.pending || !nextBinding?.rows) playBed();
}

export function fadeOutSoundscape(durationMs: number = timings.fadeOutMs): void {
  cancelSource?.();
  cancelSource = undefined;
  currentTag = "";
  playingAsset = undefined;
  stopTextures();
  mixer.fadeOut(durationMs, () => {});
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
    if (newAmbient !== prevAmbient || binding !== mediaRelease()) {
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
  cancelSource?.();
  cancelSource = undefined;
  playingAsset = undefined;
  bindMediaRelease();
  binding = undefined;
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
