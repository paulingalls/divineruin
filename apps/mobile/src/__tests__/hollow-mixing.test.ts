import { afterEach, beforeEach, expect, jest, spyOn, test } from "bun:test";
import { packAcceptanceFile } from "../../../../packages/shared/fixtures/pack-file";
import { mockPlayers } from "./audio-player.mock";
import {
  _getMusicState,
  _resetForTesting as resetMusic,
  overrideMusicState,
  setMusicDucking,
  startMusicEngine,
  stopMusicEngine,
  transitionToMusic,
} from "@/audio/music-player";
import {
  _resetForTesting as resetSoundscape,
  setDucking,
  startSoundscapeEngine,
  stopSoundscapeEngine,
} from "@/audio/soundscape-player";
import { DEFAULTS, setVolume } from "@/audio/volume";
import { sessionStore } from "@/stores/session-store";

packAcceptanceFile();

function moveTo(ambientSounds: string) {
  sessionStore.getState().setLocationContext({
    locationId: ambientSounds,
    locationName: ambientSounds,
    atmosphere: "",
    region: "",
    tags: [],
    ambientSounds,
    timeOfDay: "day",
  });
}

function playerFor(asset: string) {
  const player = mockPlayers.findLast(({ source }) => String(source).endsWith(`/${asset}.mp3`));
  if (!player) throw new Error(`Missing player for ${asset}`);
  return player;
}

beforeEach(() => {
  jest.useFakeTimers();
});

afterEach(() => {
  resetMusic();
  resetSoundscape();
  sessionStore.getState().reset();
  mockPlayers.length = 0;
  for (const bus of ["master", "ambience", "music"] as const) setVolume(bus, DEFAULTS[bus]);
  jest.advanceTimersByTime(500);
  jest.restoreAllMocks();
  jest.useRealTimers();
});

test("Hollow ambience keeps its authored level under speech and clean ambience ducks on arrival", () => {
  setVolume("ambience", 1);
  moveTo("hollow_wrongness");
  startSoundscapeEngine();
  jest.advanceTimersByTime(2600);
  const hollow = playerFor("soundscapes/hollow_wrongness");
  expect(hollow.volume).toBeCloseTo(0.6);
  setDucking(true);
  jest.advanceTimersByTime(66);
  expect(hollow.volume).toBeCloseTo(0.6);
  expect(hollow.volume).toBeGreaterThan(0.4);
  setVolume("master", 0.5);
  expect(hollow.volume).toBeCloseTo(0.3);
  setVolume("master", 0);
  expect(hollow.volume).toBe(0);
  setVolume("master", 1);
  moveTo("harbor_quiet");
  jest.advanceTimersByTime(2600);
  expect(hollow.removed).toBe(true);
  expect(playerFor("soundscapes/harbor_quiet").volume).toBeCloseTo(0.4);
});

test("Hollow gaps cut live textures, preserve combat pause and recover current gain", () => {
  spyOn(Math, "random").mockReturnValue(0);
  moveTo("hollow_wrongness");
  startSoundscapeEngine();
  jest.advanceTimersByTime(11999);
  const hollow = playerFor("soundscapes/hollow_wrongness");
  const wind = playerFor("textures/wind_gust");
  expect(hollow.volume).toBeGreaterThan(0);
  expect(wind.removed).toBe(false);
  jest.advanceTimersByTime(1);
  expect(hollow.volume).toBe(0);
  expect(wind.removeCalls).toBe(1);

  sessionStore.getState().setCombat(true);
  setDucking(true);
  setVolume("master", 0.5);
  jest.advanceTimersByTime(749);
  expect(hollow.volume).toBe(0);
  jest.advanceTimersByTime(1);
  expect(hollow.volume).toBeCloseTo(0.06);
  jest.advanceTimersByTime(11249);
  expect(playerFor("textures/wind_gust")).toBe(wind);
  expect(hollow.volume).toBeCloseTo(0.06);
  jest.advanceTimersByTime(1);
  expect(hollow.volume).toBe(0);
  moveTo("harbor_quiet");
  sessionStore.getState().setCombat(false);
  jest.advanceTimersByTime(1000);
  expect(hollow.removed).toBe(false);
  expect(hollow.volume).toBe(0);
  jest.advanceTimersByTime(11000);
  expect(playerFor("textures/wind_gust")).toBe(wind);
  const clean = playerFor("soundscapes/harbor_quiet");
  expect(clean.volume).toBeCloseTo(0.04);
  expect(playerFor("textures/water_drip").removed).toBe(false);
  expect(wind.removeCalls).toBe(1);
});

test("a drifting bed detunes above and below normal and resets before it leaves", () => {
  moveTo("hollow_wrongness");
  startSoundscapeEngine();
  jest.advanceTimersByTime(4000);
  const hollow = playerFor("soundscapes/hollow_wrongness");
  expect(hollow.pitchCorrectionAtPlay).toBe(false);
  expect(hollow.playbackRate).toBeCloseTo(1.02, 5);
  jest.advanceTimersByTime(8000);
  expect(hollow.playbackRate).toBeCloseTo(0.98, 5);
  expect(Math.min(...hollow.rateWrites)).toBeGreaterThanOrEqual(0.98);
  expect(Math.max(...hollow.rateWrites)).toBeLessThanOrEqual(1.02);

  moveTo("harbor_quiet");
  jest.advanceTimersByTime(2600);
  const clean = playerFor("soundscapes/harbor_quiet");
  expect(clean.pitchCorrectionAtPlay).toBe(true);
  expect(clean.playbackRate).toBe(1);
  expect(clean.rateWrites).toEqual([]);
  expect(hollow.rateAtRemoval).toBe(1);
  const writes = hollow.rateWrites.length;
  stopSoundscapeEngine();
  jest.advanceTimersByTime(16000);
  expect(hollow.rateWrites).toHaveLength(writes);
  expect(hollow.removeCalls).toBe(1);
});

test("corruption cues drift, duck less than normal, and expire into silence", () => {
  startMusicEngine();
  sessionStore.getState().setCorruptionLevel(3);
  jest.advanceTimersByTime(5000);
  const cue = playerFor("music/hollow_dissolution");
  expect(cue.loop).toBe(false);
  expect(cue.volume).toBeCloseTo(0.3);
  expect(cue.pitchCorrectionAtPlay).toBe(false);
  expect(cue.playbackRate).toBeCloseTo(1.04, 5);
  setMusicDucking(true);
  jest.advanceTimersByTime(10000);
  expect(cue.volume).toBeCloseTo(0.15);
  expect(cue.playbackRate).toBeCloseTo(0.96, 5);
  expect(Math.min(...cue.rateWrites)).toBeGreaterThanOrEqual(0.96);
  expect(Math.max(...cue.rateWrites)).toBeLessThanOrEqual(1.04);

  jest.advanceTimersByTime(47050);
  expect(_getMusicState()).toBe("silence");
  expect(cue.rateAtRemoval).toBe(1);
  const writes = cue.rateWrites.length;
  jest.advanceTimersByTime(20000);
  expect(cue.rateWrites).toHaveLength(writes);
  expect(cue.removeCalls).toBe(1);
});

test("a low-corruption cue returns to its clean track and combat can interrupt a replay", () => {
  startMusicEngine();
  transitionToMusic("exploration");
  jest.advanceTimersByTime(3100);
  overrideMusicState("hollow_dissolution");
  jest.advanceTimersByTime(64100);
  expect(_getMusicState()).toBe("exploration");
  expect(playerFor("music/hollow_dissolution").rateAtRemoval).toBe(1);
  expect(playerFor("music/exploration").rateWrites).toEqual([]);

  overrideMusicState("hollow_dissolution");
  jest.advanceTimersByTime(5000);
  const cue = playerFor("music/hollow_dissolution");
  expect(cue.playbackRate).toBeCloseTo(1.04, 5);
  sessionStore.getState().setCombat(true);
  jest.advanceTimersByTime(4100);
  expect(cue.rateAtRemoval).toBe(1);
  expect(playerFor("music/combat_standard").playbackRate).toBe(1);
  jest.advanceTimersByTime(60000);
  expect(_getMusicState()).toBe("combat_standard");
  expect(cue.removeCalls).toBe(1);
});

test.each(["stop", "reset"] as const)("%s cancels active drift and a pending gap", (exit) => {
  spyOn(Math, "random").mockReturnValue(0);
  moveTo("hollow_wrongness");
  startSoundscapeEngine();
  startMusicEngine();
  sessionStore.getState().setCorruptionLevel(3);
  jest.advanceTimersByTime(12000);
  const bed = playerFor("soundscapes/hollow_wrongness");
  const music = playerFor("music/hollow_dissolution");
  expect(bed.volume).toBe(0);
  expect(bed.playbackRate).not.toBe(1);
  expect(music.playbackRate).not.toBe(1);

  if (exit === "stop") {
    stopSoundscapeEngine();
    stopMusicEngine();
  } else {
    resetSoundscape();
    resetMusic();
  }
  expect(bed.playbackRate).toBe(1);
  expect(music.playbackRate).toBe(1);
  sessionStore.getState().reset();
  moveTo("harbor_quiet");
  startSoundscapeEngine();
  startMusicEngine();
  jest.advanceTimersByTime(24000);
  for (const player of [bed, music]) {
    expect(player.rateAtRemoval).toBe(1);
    expect(player.rateWrites.at(-1)).toBe(1);
    expect(player.removeCalls).toBe(1);
  }
  expect(playerFor("soundscapes/harbor_quiet").volume).toBeCloseTo(0.2);
  expect(playerFor("textures/water_drip").removed).toBe(false);
});
