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
import { lookupTexture } from "@/audio/soundscape-registry";
import { DEFAULTS, setVolume } from "@/audio/volume";
import {
  authoredMedia,
  authoredSoundscapes,
  serveMedia,
  settleMedia,
} from "./soundscape-test-media";
import { bindMediaRelease } from "@/media/media-catalog";
import { sessionStore } from "@/stores/session-store";

packAcceptanceFile();

const catalog = await authoredSoundscapes();
const hollowBed = catalog.rowFor("hollow_wrongness");
const cleanBed = catalog.rowFor("harbor_quiet");
const music = await authoredMedia("music");
const track = (id: string) => music.find((row) => row.id === id)!;
const hollowCue = track("hollow_dissolution");
const { level: bedLevel = 1, duck: bedDuck = 0.4, dropout, drift: bedDrift } = hollowBed.mixing!;
const { level: cueLevel = 1, duck: cueDuck = 0.3, drift: cueDrift } = hollowCue.mixing!;
const { interval_ms: gapInterval, length_ms: gapLength } = dropout!;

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

function playerFor(asset: number | string) {
  const player = mockPlayers.findLast(({ source }) => source === asset);
  if (!player) throw new Error(`Missing player for ${asset}`);
  return player;
}

function expectDriftRange(player: (typeof mockPlayers)[number], depth: number) {
  const lowest = Math.min(...player.rateWrites);
  const highest = Math.max(...player.rateWrites);
  // The timer samples the wave, so its ticks may miss the exact peaks.
  expect(lowest).toBeGreaterThanOrEqual(1 - depth);
  expect(lowest).toBeLessThan(1 - 0.97 * depth);
  expect(highest).toBeLessThanOrEqual(1 + depth);
  expect(highest).toBeGreaterThan(1 + 0.97 * depth);
}

beforeEach(async () => {
  jest.useFakeTimers();
  serveMedia([...catalog.rows, ...music]);
  bindMediaRelease("1", catalog.beds);
  await settleMedia();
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

test("Hollow ambience keeps its authored level under speech and clean ambience ducks on arrival", async () => {
  setVolume("ambience", 1);
  moveTo("hollow_wrongness");
  startSoundscapeEngine();
  await settleMedia();
  jest.advanceTimersByTime(2600);
  const hollow = playerFor(hollowBed.url);
  expect(hollow.volume).toBeCloseTo(bedLevel);
  setDucking(true);
  jest.advanceTimersByTime(66);
  expect(hollow.volume).toBeCloseTo(bedLevel * bedDuck);
  expect(hollow.volume).toBeGreaterThan(0.4);
  setVolume("master", 0.5);
  expect(hollow.volume).toBeCloseTo(0.5 * bedLevel * bedDuck);
  setVolume("master", 0);
  expect(hollow.volume).toBe(0);
  setVolume("master", 1);
  moveTo("harbor_quiet");
  await settleMedia();
  jest.advanceTimersByTime(2600);
  expect(hollow.removed).toBe(true);
  expect(playerFor(cleanBed.url).volume).toBeCloseTo(0.4);
});

test("leaving for a place whose loop is already here fades the old loop out from its own gain", async () => {
  setVolume("ambience", 1);
  moveTo("market_bustle");
  startSoundscapeEngine();
  await settleMedia();
  jest.advanceTimersByTime(2600);
  const market = playerFor(catalog.rowFor("market_bustle").url);
  const before = market.volume;
  moveTo("harbor_quiet");
  jest.advanceTimersByTime(66);
  await settleMedia();
  const clean = playerFor(cleanBed.url);
  jest.advanceTimersByTime(33);
  expect(market.removed).toBe(false);
  expect(market.volume).toBeGreaterThan(0.9 * before);
  expect(clean.volume).toBeLessThan(0.1 * before);
  jest.advanceTimersByTime(1250);
  expect(market.volume).toBeGreaterThan(0.3 * before);
  jest.advanceTimersByTime(1300);
  expect(clean.volume).toBeCloseTo(before);
  expect(mockPlayers.filter(({ loop, removed }) => loop && !removed)).toEqual([clean]);
});

test("Hollow gaps cut live textures, preserve combat pause and recover current gain", async () => {
  spyOn(Math, "random").mockReturnValue(0);
  moveTo("hollow_wrongness");
  startSoundscapeEngine();
  await settleMedia();
  jest.advanceTimersByTime(gapInterval - 1);
  const hollow = playerFor(hollowBed.url);
  const wind = playerFor(lookupTexture("wind_gust")!);
  expect(hollow.volume).toBeGreaterThan(0);
  expect(wind.removed).toBe(false);
  jest.advanceTimersByTime(1);
  expect(hollow.volume).toBe(0);
  expect(wind.removeCalls).toBe(1);

  sessionStore.getState().setCombat(true);
  setDucking(true);
  setVolume("master", 0.5);
  jest.advanceTimersByTime(gapLength - 1);
  expect(hollow.volume).toBe(0);
  jest.advanceTimersByTime(1);
  expect(hollow.volume).toBeCloseTo(DEFAULTS.ambience * 0.5 * bedLevel * bedDuck);
  jest.advanceTimersByTime(gapInterval - gapLength - 1);
  expect(playerFor(lookupTexture("wind_gust")!)).toBe(wind);
  expect(hollow.volume).toBeCloseTo(DEFAULTS.ambience * 0.5 * bedLevel * bedDuck);
  jest.advanceTimersByTime(1);
  expect(hollow.volume).toBe(0);
  moveTo("harbor_quiet");
  await settleMedia();
  sessionStore.getState().setCombat(false);
  jest.advanceTimersByTime(1000);
  expect(hollow.removed).toBe(false);
  expect(hollow.volume).toBe(0);
  jest.advanceTimersByTime(11000);
  expect(playerFor(lookupTexture("wind_gust")!)).toBe(wind);
  const clean = playerFor(cleanBed.url);
  expect(clean.volume).toBeCloseTo(0.04);
  expect(playerFor(lookupTexture("water_drip")!).removed).toBe(false);
  expect(wind.removeCalls).toBe(1);
});

test("a drifting bed detunes above and below normal and resets before it leaves", async () => {
  moveTo("hollow_wrongness");
  startSoundscapeEngine();
  await settleMedia();
  jest.advanceTimersByTime(bedDrift!.period_ms);
  const hollow = playerFor(hollowBed.url);
  expect(hollow.pitchCorrectionAtPlay).toBe(false);
  expectDriftRange(hollow, bedDrift!.depth);

  moveTo("harbor_quiet");
  await settleMedia();
  jest.advanceTimersByTime(2600);
  const clean = playerFor(cleanBed.url);
  expect(clean.pitchCorrectionAtPlay).toBe(true);
  expect(clean.playbackRate).toBe(1);
  expect(clean.rateWrites).toEqual([]);
  expect(hollow.rateAtRemoval).toBe(1);
  const writes = hollow.rateWrites.length;
  stopSoundscapeEngine();
  jest.advanceTimersByTime(bedDrift!.period_ms);
  expect(hollow.rateWrites).toHaveLength(writes);
  expect(hollow.removeCalls).toBe(1);
});

test("corruption cues drift, duck less than normal, and expire into silence", async () => {
  startMusicEngine();
  sessionStore.getState().setCorruptionLevel(3);
  await settleMedia();
  playerFor(hollowCue.url).start();
  jest.advanceTimersByTime(3100);
  const cue = playerFor(hollowCue.url);
  expect(cue.loop).toBe(false);
  expect(cue.volume).toBeCloseTo(DEFAULTS.music * cueLevel);
  expect(cue.pitchCorrectionAtPlay).toBe(false);
  setMusicDucking(true);
  jest.advanceTimersByTime(cueDrift!.period_ms);
  expect(cue.volume).toBeCloseTo(DEFAULTS.music * cueLevel * cueDuck);
  expectDriftRange(cue, cueDrift!.depth);

  jest.advanceTimersByTime(hollowCue.duration_ms! + 2100 - 3100 - cueDrift!.period_ms);
  expect(_getMusicState()).toBe("silence");
  expect(cue.rateAtRemoval).toBe(1);
  const writes = cue.rateWrites.length;
  jest.advanceTimersByTime(20000);
  expect(cue.rateWrites).toHaveLength(writes);
  expect(cue.removeCalls).toBe(1);
});

test("a low-corruption cue returns to its clean track and combat can interrupt a replay", async () => {
  startMusicEngine();
  transitionToMusic("exploration");
  await settleMedia();
  jest.advanceTimersByTime(3100);
  overrideMusicState("hollow_dissolution");
  await settleMedia();
  playerFor(hollowCue.url).start();
  jest.advanceTimersByTime(hollowCue.duration_ms!);
  await settleMedia();
  jest.advanceTimersByTime(4100);
  expect(_getMusicState()).toBe("exploration");
  expect(playerFor(hollowCue.url).rateAtRemoval).toBe(1);
  expect(playerFor(track("exploration").url).rateWrites).toEqual([]);

  overrideMusicState("hollow_dissolution");
  await settleMedia();
  playerFor(hollowCue.url).start();
  jest.advanceTimersByTime(cueDrift!.period_ms / 4);
  const cue = playerFor(hollowCue.url);
  expect(cue.playbackRate).toBeGreaterThan(1);
  sessionStore.getState().setCombat(true);
  await settleMedia();
  jest.advanceTimersByTime(4100);
  expect(cue.rateAtRemoval).toBe(1);
  expect(playerFor(track("combat_standard").url).playbackRate).toBe(1);
  jest.advanceTimersByTime(hollowCue.duration_ms!);
  expect(_getMusicState()).toBe("combat_standard");
  expect(cue.removeCalls).toBe(1);
});

test.each(["stop", "reset"] as const)("%s cancels active drift and a pending gap", async (exit) => {
  spyOn(Math, "random").mockReturnValue(0);
  moveTo("hollow_wrongness");
  startSoundscapeEngine();
  await settleMedia();
  startMusicEngine();
  sessionStore.getState().setCorruptionLevel(3);
  await settleMedia();
  playerFor(hollowCue.url).start();
  jest.advanceTimersByTime(gapInterval);
  const bed = playerFor(hollowBed.url);
  const music = playerFor(hollowCue.url);
  expect(bed.volume).toBe(0);
  expect(bed.rateWrites.some((rate) => rate !== 1)).toBe(true);
  expect(music.rateWrites.some((rate) => rate !== 1)).toBe(true);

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
  bindMediaRelease("1", catalog.beds);
  moveTo("harbor_quiet");
  await settleMedia();
  startSoundscapeEngine();
  await settleMedia();
  startMusicEngine();
  jest.advanceTimersByTime(2 * gapInterval);
  for (const player of [bed, music]) {
    expect(player.rateAtRemoval).toBe(1);
    expect(player.rateWrites.at(-1)).toBe(1);
    expect(player.removeCalls).toBe(1);
  }
  expect(playerFor(cleanBed.url).volume).toBeCloseTo(0.2);
  expect(playerFor(lookupTexture("water_drip")!).removed).toBe(false);
});
