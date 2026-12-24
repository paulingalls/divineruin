import type { AudioPlayer, AudioSource } from "expo-audio";

type PlayerObserver = (player: AudioPlayer, source: AudioSource, cue?: string) => () => void;
let observer: PlayerObserver | undefined;

export function observePlayersInDevelopment(next: PlayerObserver): () => void {
  if (!__DEV__) throw new Error("Audio observation requires a development build");
  observer = next;
  return () => {
    observer = undefined;
  };
}

export function observePlayer(player: AudioPlayer, source: AudioSource, cue?: string) {
  return __DEV__ ? observer?.(player, source, cue) : undefined;
}
