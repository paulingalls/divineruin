import { mock } from "bun:test";

type MockPlayer = {
  source: number;
  volume: number;
  loop: boolean;
  playCalls: number;
  removed: boolean;
  play: () => void;
  pause: () => void;
  remove: () => void;
  addListener: () => { remove: () => void };
};

export const mockPlayers: MockPlayer[] = [];
void mock.module("expo-audio", () => ({
  createAudioPlayer: (source: number) => {
    const player: MockPlayer = {
      source,
      volume: 0,
      loop: false,
      playCalls: 0,
      removed: false,
      play() {
        this.playCalls += 1;
      },
      pause() {},
      remove() {
        this.removed = true;
      },
      addListener: () => ({ remove: () => {} }),
    };
    mockPlayers.push(player);
    return player;
  },
  // bun's mock.module is process-global and never restored, so this replaces
  // test-preload.ts's expo-audio stub for every file that runs after this one.
  // Carry its whole surface or a later file loses an export it depends on.
  setAudioModeAsync: async () => {},
}));
