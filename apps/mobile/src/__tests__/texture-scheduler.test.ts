import { afterEach, beforeEach, expect, jest, spyOn, test } from "bun:test";
import { lookupSoundscape } from "@/audio/soundscape-registry";
import { mockPlayers } from "./audio-player.mock";

import { startTextures, stopTextures, _activeTimerCount } from "@/audio/texture-scheduler";

beforeEach(() => {
  stopTextures();
});

test("startTextures schedules timers for bundled configs", () => {
  startTextures(lookupSoundscape("rural_town_uneasy")!.textures);
  expect(_activeTimerCount()).toBeGreaterThan(0);
});

test("startTextures with an empty list schedules no timers", () => {
  startTextures([]);
  expect(_activeTimerCount()).toBe(0);
});

test("stopTextures clears all timers", () => {
  startTextures(lookupSoundscape("rural_town_uneasy")!.textures);
  expect(_activeTimerCount()).toBeGreaterThan(0);
  stopTextures();
  expect(_activeTimerCount()).toBe(0);
});

test("startTextures clears previous timers before scheduling new ones", () => {
  startTextures(lookupSoundscape("rural_town_uneasy")!.textures);
  const count1 = _activeTimerCount();
  startTextures(lookupSoundscape("wind_ruins")!.textures);
  expect(_activeTimerCount()).toBeGreaterThan(0);
  expect(_activeTimerCount()).toBeLessThanOrEqual(count1 + 3);
});

test("finished and stopped textures release once, including past their safety deadline", () => {
  jest.useFakeTimers();
  spyOn(Math, "random").mockReturnValue(0);
  startTextures(lookupSoundscape("wind_ruins")!.textures);
  jest.advanceTimersByTime(60000);
  expect(mockPlayers[0].removeCalls).toBe(1);
  const live = mockPlayers.filter(({ removed }) => !removed);
  expect(live.length).toBeGreaterThanOrEqual(2);
  live[0].finish();
  expect(live[0].removeCalls).toBe(1);
  stopTextures();
  for (const player of live) expect(player.removed).toBe(true);
  const stoppedAt = mockPlayers.length;
  jest.advanceTimersByTime(30000);
  expect(mockPlayers).toHaveLength(stoppedAt);
  for (const player of live) expect(player.removeCalls).toBe(1);
});

afterEach(() => {
  stopTextures();
  jest.restoreAllMocks();
  jest.useRealTimers();
  mockPlayers.length = 0;
});
