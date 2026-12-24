import { mock } from "bun:test";

type Status = { didJustFinish: boolean; playing: boolean };

type MockPlayer = {
  source: number | string;
  volume: number;
  loop: boolean;
  playCalls: number;
  removed: boolean;
  removeCalls: number;
  shouldCorrectPitch: boolean;
  pitchCorrectionAtPlay: boolean;
  playbackRate: number;
  rateAtRemoval?: number;
  rateWrites: number[];
  setPlaybackRate: (rate: number) => void;
  finish: () => void;
  start: () => void;
  play: () => void;
  pause: () => void;
  remove: () => void;
  addListener: (event: string, listener: (status: Status) => void) => { remove: () => void };
};

export const mockPlayers: MockPlayer[] = [];
void mock.module("expo-audio", () => ({
  createAudioPlayer: (source: number | string) => {
    const listeners = new Set<(status: Status) => void>();
    const player: MockPlayer = {
      source,
      volume: 0,
      loop: false,
      playCalls: 0,
      removed: false,
      removeCalls: 0,
      shouldCorrectPitch: true,
      pitchCorrectionAtPlay: true,
      playbackRate: 1,
      rateWrites: [],
      setPlaybackRate(rate) {
        this.playbackRate = rate;
        this.rateWrites.push(rate);
      },
      finish() {
        for (const listener of listeners) listener({ didJustFinish: true, playing: false });
      },
      start() {
        for (const listener of listeners) listener({ didJustFinish: false, playing: true });
      },
      play() {
        this.playCalls += 1;
        this.pitchCorrectionAtPlay = this.shouldCorrectPitch;
      },
      pause() {},
      remove() {
        this.removed = true;
        this.removeCalls += 1;
        this.rateAtRemoval = this.playbackRate;
      },
      addListener(_event, listener) {
        listeners.add(listener);
        return { remove: () => listeners.delete(listener) };
      },
    };
    mockPlayers.push(player);
    return player;
  },
  // bun's mock.module is process-global and never restored, so this replaces
  // test-preload.ts's expo-audio stub for every file that runs after this one.
  // Carry its whole surface or a later file loses an export it depends on.
  setAudioModeAsync: async () => {},
}));
