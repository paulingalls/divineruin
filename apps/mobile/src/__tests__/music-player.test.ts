import { test, expect, beforeEach, afterEach, jest } from "bun:test";
import { lookupMusic } from "@/audio/music-registry";
import { sessionStore } from "@/stores/session-store";

import { mockPlayers } from "./audio-player.mock";

import {
  transitionToMusic,
  setMusicDucking,
  overrideMusicState,
  startMusicEngine,
  stopMusicEngine,
  _getState,
  _getMusicState,
  _resetForTesting,
  _setDurationsForTesting,
} from "@/audio/music-player";

beforeEach(() => {
  _resetForTesting();
  // Collapse fades to ~1 tick so tests don't sleep out real fade durations.
  _setDurationsForTesting({ crossfadeMs: 1, fadeInMs: 1, fadeOutMs: 1 });
  mockPlayers.length = 0;
  sessionStore.getState().reset();
});

afterEach(() => {
  _resetForTesting();
  jest.useRealTimers();
});

test("transitionToMusic to exploration creates a player", () => {
  transitionToMusic("exploration");
  expect(_getState()).toBe("playing");
  expect(_getMusicState()).toBe("exploration");
  expect(mockPlayers.length).toBe(1);
  expect(mockPlayers[0].loop).toBe(true);
  expect(mockPlayers[0].playCalls).toBe(1);
});

test("transitionToMusic to combat creates player immediately", () => {
  transitionToMusic("combat_standard");
  expect(_getState()).toBe("playing");
  expect(_getMusicState()).toBe("combat_standard");
  expect(mockPlayers.length).toBe(1);
});

test("transitionToMusic to silence fades out", () => {
  transitionToMusic("exploration");
  transitionToMusic("silence");
  expect(_getState()).toBe("fadingOut");
});

test("same-state transition is no-op", () => {
  transitionToMusic("exploration");
  const count = mockPlayers.length;
  transitionToMusic("exploration");
  expect(mockPlayers.length).toBe(count);
});

test("crossfade between states creates new player, releases old", async () => {
  transitionToMusic("exploration");
  expect(mockPlayers.length).toBe(1);

  transitionToMusic("combat_standard");
  expect(_getState()).toBe("crossfading");
  expect(mockPlayers.length).toBe(2);

  // Let the (test-shrunk) crossfade complete in one tick.
  await new Promise((r) => setTimeout(r, 50));
  expect(_getState()).toBe("playing");
  expect(mockPlayers[0].removed).toBe(true);
});

test("default duck ramps and releases without writing to a retired player", () => {
  jest.useFakeTimers();
  transitionToMusic("exploration");
  jest.advanceTimersByTime(33);
  const old = mockPlayers[0];
  expect(old.volume).toBeCloseTo(0.3);
  setMusicDucking(true);
  jest.advanceTimersByTime(33);
  expect(old.volume).toBeCloseTo(0.3 * (1 + ((0.3 - 1) * 33) / 50));
  jest.advanceTimersByTime(33);
  expect(old.volume).toBeCloseTo(0.3 * 0.3);
  setMusicDucking(false);
  transitionToMusic("combat_standard");
  jest.advanceTimersByTime(33);
  expect(old.removed).toBe(true);
  const retiredVolume = old.volume;
  jest.advanceTimersByTime(200);
  expect(old.volume).toBe(retiredVolume);
  expect(mockPlayers[1].volume).toBeCloseTo(0.3);
});

test("speech changes multiply the gain envelope throughout fades", () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ fadeInMs: 330, crossfadeMs: 330, fadeOutMs: 330 });
  transitionToMusic("exploration");
  jest.advanceTimersByTime(99);
  const old = mockPlayers[0];
  expect(old.volume).toBeCloseTo(0.09);
  setMusicDucking(true);
  jest.advanceTimersByTime(66);
  expect(old.volume).toBeCloseTo(0.3 * 0.3 * 0.5);
  jest.advanceTimersByTime(165);
  expect(old.volume).toBeCloseTo(0.09);

  transitionToMusic("combat_standard");
  const next = mockPlayers[1];
  jest.advanceTimersByTime(99);
  expect(old.volume).toBeCloseTo(0.09 * 0.7);
  setMusicDucking(false);
  jest.advanceTimersByTime(66);
  const releasingGain = 0.3 * (0.3 + ((1 - 0.3) * 66) / 200);
  expect(old.volume).toBeCloseTo(releasingGain * 0.5);
  expect(next.volume).toBeCloseTo(releasingGain * 0.5);
  jest.advanceTimersByTime(165);
  expect(old.removeCalls).toBe(1);
  expect(next.volume).toBeCloseTo(0.3);

  transitionToMusic("silence");
  setMusicDucking(true);
  jest.advanceTimersByTime(66);
  expect(next.volume).toBeCloseTo(0.3 * 0.3 * 0.8);
  jest.advanceTimersByTime(264);
  expect(next.volume).toBe(0);
  expect(next.removeCalls).toBe(1);
});

test("speech that ends before its first ramp tick leaves the track at full gain", () => {
  jest.useFakeTimers();
  transitionToMusic("exploration");
  jest.advanceTimersByTime(33);
  setMusicDucking(true);
  setMusicDucking(false);
  jest.advanceTimersByTime(300);
  expect(mockPlayers[0].volume).toBeCloseTo(0.3);
});

test("stopping mid-crossfade releases both tracks", () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ crossfadeMs: 330 });
  transitionToMusic("exploration");
  jest.advanceTimersByTime(33);
  transitionToMusic("combat_standard");
  jest.advanceTimersByTime(99);
  stopMusicEngine();
  jest.advanceTimersByTime(330);
  expect(mockPlayers.map(({ removeCalls }) => removeCalls)).toEqual([1, 1]);
});

test("a one-shot that interrupts a fade to silence returns to silence", () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ fadeOutMs: 330 });
  transitionToMusic("combat_standard");
  jest.advanceTimersByTime(33);
  transitionToMusic("silence");
  jest.advanceTimersByTime(99);
  transitionToMusic("wonder");
  jest.advanceTimersByTime(120000);
  expect(_getMusicState()).toBe("silence");
  expect(mockPlayers).toHaveLength(2);
});

test("a track authored as a one-shot returns to the previous track", () => {
  jest.useFakeTimers();
  const entry = lookupMusic("sorrow")!;
  const originalLoop = entry.loop;
  entry.loop = false;
  try {
    transitionToMusic("exploration");
    transitionToMusic("sorrow");
    expect(mockPlayers[1].loop).toBe(false);

    jest.advanceTimersByTime(entry.durationMs);

    expect(_getMusicState()).toBe("exploration");
    expect(mockPlayers[2].playCalls).toBe(1);
  } finally {
    entry.loop = originalLoop;
  }
});

test("combat interrupts one-shot", () => {
  transitionToMusic("exploration");
  transitionToMusic("wonder");
  expect(_getMusicState()).toBe("wonder");

  transitionToMusic("combat_standard");
  expect(_getMusicState()).toBe("combat_standard");
});

test("rapid transitions don't leak players", async () => {
  transitionToMusic("exploration");
  transitionToMusic("tension");
  transitionToMusic("combat_standard");

  expect(mockPlayers.length).toBe(3);
  expect(mockPlayers[0].removed).toBe(true); // force-completed first crossfade

  await new Promise((r) => setTimeout(r, 50));
  expect(_getState()).toBe("playing");
});

test("overrideMusicState sets music and prevents auto-inference", () => {
  overrideMusicState("sorrow");
  expect(_getMusicState()).toBe("sorrow");
});

test("store subscription: inCombat triggers combat music", () => {
  startMusicEngine();
  sessionStore.getState().setCombat(true);
  expect(_getMusicState()).toBe("combat_standard");
  stopMusicEngine();
});

test("store subscription: hard difficulty triggers boss music", () => {
  startMusicEngine();
  sessionStore.getState().setCombatDifficulty("hard");
  sessionStore.getState().setCombat(true);
  expect(_getMusicState()).toBe("combat_boss");
  stopMusicEngine();
});

test("store subscription: corruptionLevel >= 1 triggers tension", () => {
  startMusicEngine();
  sessionStore.getState().setCorruptionLevel(1);
  expect(_getMusicState()).toBe("tension");
  stopMusicEngine();
});

test("stopMusicEngine cleans up", () => {
  startMusicEngine();
  transitionToMusic("exploration");
  stopMusicEngine();
});

test("startMusicEngine is idempotent", () => {
  startMusicEngine();
  startMusicEngine(); // should not stack subscriptions
  stopMusicEngine();
});
