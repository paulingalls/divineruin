import { createAudioPlayer, type AudioPlayer } from "expo-audio";
import { lookupSound } from "./sound-registry";
import { getEffectiveVolume } from "./volume";
import { observePlayer } from "./player-observation";

const MAX_CONCURRENT = 8;
const activePlayers = new Map<AudioPlayer, () => void>();

export class UnknownSoundError extends Error {
  constructor(soundName: string) {
    super(`Unknown sound: "${soundName}"`);
    this.name = "UnknownSoundError";
  }
}

export function playSfx(soundName: string): void {
  if (!soundName) return;
  const source = lookupSound(soundName);
  if (source === null) throw new UnknownSoundError(soundName);

  if (activePlayers.size >= MAX_CONCURRENT) {
    console.warn("[sfx] Max concurrent players reached, skipping");
    return;
  }

  const player = createAudioPlayer(source, { keepAudioSessionActive: true });
  const stopObservation = observePlayer(player, source, soundName);
  player.volume = getEffectiveVolume("effects");

  const cleanup = () => {
    subscription.remove();
    activePlayers.delete(player);
    player.remove();
    stopObservation?.();
  };

  const subscription = player.addListener("playbackStatusUpdate", (status) => {
    if (status.didJustFinish) {
      cleanup();
    }
  });
  activePlayers.set(player, cleanup);

  try {
    player.play();
  } catch {
    cleanup();
  }
}

export function releaseAllPlayers(): void {
  for (const cleanup of activePlayers.values()) cleanup();
}

export function activePlayerCount(): number {
  return activePlayers.size;
}
