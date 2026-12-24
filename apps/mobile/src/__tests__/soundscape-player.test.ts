import { test, expect, beforeEach, afterEach, jest } from "bun:test";
import { sessionStore } from "@/stores/session-store";

import { mockPlayers } from "./audio-player.mock";

import {
  transitionToSoundscape,
  fadeOutSoundscape,
  setDucking,
  _getState,
  _resetForTesting,
  _setDurationsForTesting,
} from "@/audio/soundscape-player";

beforeEach(() => {
  _resetForTesting();
  // Collapse fades to ~1 tick so tests don't sleep out real fade durations.
  _setDurationsForTesting({ crossfadeMs: 1, fadeOutMs: 1 });
  mockPlayers.length = 0;
  sessionStore.getState().reset();
});

afterEach(() => {
  _resetForTesting();
  jest.useRealTimers();
});

test("transitionToSoundscape creates a looping player for known tag", () => {
  transitionToSoundscape("market_bustle");
  expect(_getState()).toBe("playing");
  expect(mockPlayers.length).toBe(1);
  expect(mockPlayers[0].loop).toBe(true);
  expect(mockPlayers[0].playCalls).toBe(1);
  expect(String(mockPlayers[0].source)).toEndWith("/soundscapes/rural_town_uneasy.mp3");
});

test("transitionToSoundscape to unknown tag stays idle", () => {
  transitionToSoundscape("nonexistent");
  expect(_getState()).toBe("idle");
  expect(mockPlayers.length).toBe(0);
});

test("transitionToSoundscape with empty string stays idle", () => {
  transitionToSoundscape("");
  expect(_getState()).toBe("idle");
});

test("crossfade creates second player and releases old one after fade", async () => {
  transitionToSoundscape("rural_town_uneasy");
  expect(mockPlayers.length).toBe(1);

  transitionToSoundscape("wind_ruins");
  expect(_getState()).toBe("crossfading");
  expect(mockPlayers.length).toBe(2);

  // Let the (test-shrunk) crossfade complete in one tick.
  await new Promise((r) => setTimeout(r, 50));
  expect(_getState()).toBe("playing");
  expect(mockPlayers[0].removed).toBe(true); // old player released
});

test("fadeOutSoundscape transitions to idle", async () => {
  transitionToSoundscape("rural_town_uneasy");
  fadeOutSoundscape();
  await new Promise((r) => setTimeout(r, 50));
  expect(_getState()).toBe("idle");
  expect(mockPlayers[0].removed).toBe(true);
});

test("default duck ramps and releases without writing to a retired player", () => {
  jest.useFakeTimers();
  transitionToSoundscape("rural_town_uneasy");
  jest.advanceTimersByTime(33);
  const old = mockPlayers[0];
  expect(old.volume).toBeCloseTo(0.2);
  setDucking(true);
  jest.advanceTimersByTime(33);
  expect(old.volume).toBeCloseTo(0.2 * (1 + ((0.4 - 1) * 33) / 50));
  jest.advanceTimersByTime(33);
  expect(old.volume).toBeCloseTo(0.2 * 0.4);
  setDucking(false);
  transitionToSoundscape("wind_ruins");
  jest.advanceTimersByTime(33);
  expect(old.removed).toBe(true);
  const retiredVolume = old.volume;
  jest.advanceTimersByTime(200);
  expect(old.volume).toBe(retiredVolume);
  expect(mockPlayers[1].volume).toBeCloseTo(0.2);
});

test("rapid transitions don't leak players", async () => {
  transitionToSoundscape("rural_town_uneasy");
  transitionToSoundscape("wind_ruins");
  transitionToSoundscape("guild_hall_bustle");

  expect(mockPlayers.length).toBe(3);

  await new Promise((r) => setTimeout(r, 50));
  expect(_getState()).toBe("playing");
  expect(mockPlayers.map(({ removeCalls }) => removeCalls)).toEqual([1, 1, 0]);
});

test("transition from playing to empty fades out", () => {
  transitionToSoundscape("rural_town_uneasy");
  transitionToSoundscape("");
  expect(_getState()).toBe("fadingOut");
});

test("same tag is no-op when already playing", () => {
  transitionToSoundscape("rural_town_uneasy");
  const count = mockPlayers.length;
  transitionToSoundscape("rural_town_uneasy");
  expect(mockPlayers.length).toBe(count); // no new player
});
