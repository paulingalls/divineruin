import { Platform } from "react-native";
import { test, expect, beforeEach, afterEach, jest } from "bun:test";
import { bindMediaRelease, type MediaRow } from "@/media/media-catalog";
import { serveMedia, settleMedia } from "./soundscape-test-media";
import { playSfx, releaseAllPlayers } from "@/audio/sfx-player";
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

const tracks = ["exploration", "combat_standard", "combat_boss", "tension", "wonder", "sorrow"].map(
  (id, index): MediaRow => {
    const sha256 = String(index).repeat(64);
    return {
      id,
      kind: "music",
      sha256,
      url: `https://media.example.test/${sha256}.mp3`,
      loop: id !== "wonder" && id !== "sorrow",
      duration_ms: 1000,
    };
  },
);
const track = (id: string) => tracks.find((row) => row.id === id)!;
let release = 100;

async function bind(rows = tracks, pending?: Promise<void>) {
  serveMedia(rows, pending);
  bindMediaRelease(String(++release));
  await settleMedia();
}

beforeEach(async () => {
  _resetForTesting();
  // Collapse fades to ~1 tick so tests don't sleep out real fade durations.
  _setDurationsForTesting({ crossfadeMs: 1, fadeInMs: 1, fadeOutMs: 1 });
  mockPlayers.length = 0;
  sessionStore.getState().reset();
  await bind();
});

afterEach(() => {
  _resetForTesting();
  bindMediaRelease();
  releaseAllPlayers();
  jest.restoreAllMocks();
  jest.useRealTimers();
});

test("transitionToMusic to exploration creates a player", async () => {
  transitionToMusic("exploration");
  await settleMedia();
  expect(_getState()).toBe("playing");
  expect(_getMusicState()).toBe("exploration");
  expect(mockPlayers.length).toBe(1);
  expect(mockPlayers[0].loop).toBe(true);
  expect(mockPlayers[0].playCalls).toBe(1);
});

test("a first catalog failure retries and starts the requested music", async () => {
  jest.useFakeTimers();
  serveMedia(tracks).mockRejectedValueOnce(new Error("offline"));
  bindMediaRelease(String(++release));
  transitionToMusic("exploration");
  await settleMedia();
  expect(mockPlayers).toHaveLength(0);

  jest.advanceTimersByTime(500);
  await settleMedia();
  expect(mockPlayers.map(({ source }) => source)).toEqual([track("exploration").url]);
});

test("transitionToMusic to combat creates a player once its source resolves", async () => {
  transitionToMusic("combat_standard");
  await settleMedia();
  expect(_getState()).toBe("playing");
  expect(_getMusicState()).toBe("combat_standard");
  expect(mockPlayers.length).toBe(1);
});

test("transitionToMusic to silence fades out", async () => {
  transitionToMusic("exploration");
  await settleMedia();
  transitionToMusic("silence");
  await settleMedia();
  expect(_getState()).toBe("fadingOut");
});

test("same-state transition is no-op", async () => {
  transitionToMusic("exploration");
  await settleMedia();
  const count = mockPlayers.length;
  transitionToMusic("exploration");
  await settleMedia();
  expect(mockPlayers.length).toBe(count);
});

test("crossfade between states creates new player, releases old", async () => {
  transitionToMusic("exploration");
  await settleMedia();
  expect(mockPlayers.length).toBe(1);

  transitionToMusic("combat_standard");
  await settleMedia();
  expect(_getState()).toBe("crossfading");
  expect(mockPlayers.length).toBe(2);

  // Let the (test-shrunk) crossfade complete in one tick.
  await new Promise((r) => setTimeout(r, 50));
  expect(_getState()).toBe("playing");
  expect(mockPlayers[0].removed).toBe(true);
});

test("default duck ramps and releases without writing to a retired player", async () => {
  jest.useFakeTimers();
  transitionToMusic("exploration");
  await settleMedia();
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
  await settleMedia();
  jest.advanceTimersByTime(33);
  expect(old.removed).toBe(true);
  const retiredVolume = old.volume;
  jest.advanceTimersByTime(200);
  expect(old.volume).toBe(retiredVolume);
  expect(mockPlayers[1].volume).toBeCloseTo(0.3);
});

test("speech changes multiply the gain envelope throughout fades", async () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ fadeInMs: 330, crossfadeMs: 330, fadeOutMs: 330 });
  transitionToMusic("exploration");
  await settleMedia();
  jest.advanceTimersByTime(99);
  const old = mockPlayers[0];
  expect(old.volume).toBeCloseTo(0.09);
  setMusicDucking(true);
  jest.advanceTimersByTime(66);
  expect(old.volume).toBeCloseTo(0.3 * 0.3 * 0.5);
  jest.advanceTimersByTime(165);
  expect(old.volume).toBeCloseTo(0.09);

  transitionToMusic("combat_standard");
  await settleMedia();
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
  await settleMedia();
  setMusicDucking(true);
  jest.advanceTimersByTime(66);
  expect(next.volume).toBeCloseTo(0.3 * 0.3 * 0.8);
  jest.advanceTimersByTime(264);
  expect(next.volume).toBe(0);
  expect(next.removeCalls).toBe(1);
});

test("speech that ends before its first ramp tick leaves the track at full gain", async () => {
  jest.useFakeTimers();
  transitionToMusic("exploration");
  await settleMedia();
  jest.advanceTimersByTime(33);
  setMusicDucking(true);
  setMusicDucking(false);
  jest.advanceTimersByTime(300);
  expect(mockPlayers[0].volume).toBeCloseTo(0.3);
});

test("stopping mid-crossfade releases both tracks", async () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ crossfadeMs: 330 });
  transitionToMusic("exploration");
  await settleMedia();
  jest.advanceTimersByTime(33);
  transitionToMusic("combat_standard");
  await settleMedia();
  jest.advanceTimersByTime(99);
  stopMusicEngine();
  jest.advanceTimersByTime(330);
  expect(mockPlayers.map(({ removeCalls }) => removeCalls)).toEqual([1, 1]);
});

test("a one-shot that interrupts a fade to silence returns to silence", async () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ fadeOutMs: 330 });
  transitionToMusic("combat_standard");
  await settleMedia();
  jest.advanceTimersByTime(33);
  transitionToMusic("silence");
  await settleMedia();
  jest.advanceTimersByTime(99);
  transitionToMusic("wonder");
  await settleMedia();
  mockPlayers.at(-1)?.start();
  jest.advanceTimersByTime(120000);
  expect(_getMusicState()).toBe("silence");
  expect(mockPlayers).toHaveLength(2);
});

test("a track authored as a one-shot returns to the previous track", async () => {
  jest.useFakeTimers();
  await bind();
  transitionToMusic("exploration");
  await settleMedia();
  transitionToMusic("wonder");
  await settleMedia();
  transitionToMusic("sorrow");
  await settleMedia();
  const cue = mockPlayers[2];
  expect(cue.loop).toBe(false);
  cue.finish();
  cue.buffer();
  jest.advanceTimersByTime(2000);
  await settleMedia();
  expect(_getMusicState()).toBe("sorrow");
  cue.start(0.1);
  jest.advanceTimersByTime(800);
  cue.start();
  jest.advanceTimersByTime(99);
  await settleMedia();
  expect(_getMusicState()).toBe("sorrow");
  jest.advanceTimersByTime(1);
  await settleMedia();
  expect(mockPlayers.at(-1)?.source).toBe(track("exploration").url);
});

test("combat interrupts one-shot", async () => {
  transitionToMusic("exploration");
  await settleMedia();
  transitionToMusic("wonder");
  await settleMedia();
  expect(_getMusicState()).toBe("wonder");

  transitionToMusic("combat_standard");
  await settleMedia();
  expect(_getMusicState()).toBe("combat_standard");
});

test("rapid transitions don't leak players", async () => {
  transitionToMusic("exploration");
  await settleMedia();
  transitionToMusic("tension");
  await settleMedia();
  transitionToMusic("combat_standard");
  await settleMedia();

  expect(mockPlayers.length).toBe(3);

  await new Promise((r) => setTimeout(r, 50));
  expect(_getState()).toBe("playing");
  expect(mockPlayers.map(({ removeCalls }) => removeCalls)).toEqual([1, 1, 0]);
});

test("overrideMusicState sets music and prevents auto-inference", async () => {
  overrideMusicState("sorrow");
  await settleMedia();
  expect(_getMusicState()).toBe("sorrow");
});

test("store subscription: inCombat triggers combat music", async () => {
  startMusicEngine();
  sessionStore.getState().setCombat(true);
  await settleMedia();
  expect(_getMusicState()).toBe("combat_standard");
  stopMusicEngine();
});

test("store subscription: hard difficulty triggers boss music", async () => {
  startMusicEngine();
  sessionStore.getState().setCombatDifficulty("hard");
  sessionStore.getState().setCombat(true);
  await settleMedia();
  expect(_getMusicState()).toBe("combat_boss");
  stopMusicEngine();
});

test("store subscription: corruptionLevel >= 1 triggers tension", async () => {
  startMusicEngine();
  sessionStore.getState().setCorruptionLevel(1);
  await settleMedia();
  expect(_getMusicState()).toBe("tension");
  stopMusicEngine();
});

test.each(["tension", "silence", "stop", "combat end", "new release"] as const)(
  "a held track cannot play after %s supersedes it",
  async (replacement) => {
    const pending = Promise.withResolvers<void>();
    await bind(tracks, pending.promise);
    startMusicEngine();
    if (replacement === "combat end") sessionStore.getState().setCombat(true);
    else transitionToMusic("exploration");
    if (replacement === "stop") stopMusicEngine();
    else if (replacement === "combat end") sessionStore.getState().setCombat(false);
    else if (replacement === "new release") {
      const exploration = track("exploration");
      const replacement = { ...exploration, url: exploration.url.replace("media.", "new.") };
      await bind([replacement]);
      expect(mockPlayers.map(({ source }) => source)).toEqual([replacement.url]);
    } else transitionToMusic(replacement);
    pending.resolve();
    await settleMedia();
    if (replacement === "tension")
      expect(mockPlayers.map(({ source }) => source)).toEqual([track("tension").url]);
    else if (replacement !== "new release") expect(mockPlayers).toHaveLength(0);
    expect(mockPlayers.some(({ source }) => source === track("exploration").url)).toBe(false);
  },
);

test("music requested before the pin plays as soon as the pin supplies it", async () => {
  bindMediaRelease();
  sessionStore.getState().setCorruptionLevel(1);
  startMusicEngine();
  expect(mockPlayers).toHaveLength(0);
  await bind();
  expect(mockPlayers.map(({ source }) => source)).toEqual([track("tension").url]);
});

test("a one-shot returns to a loop still pending when it was requested", async () => {
  jest.useFakeTimers();
  const pending = Promise.withResolvers<void>();
  await bind(tracks, pending.promise);
  transitionToMusic("exploration");
  transitionToMusic("wonder");
  jest.advanceTimersByTime(2000);
  expect(mockPlayers).toHaveLength(0);
  pending.resolve();
  await settleMedia();
  expect(mockPlayers.map(({ source }) => source)).toEqual([track("wonder").url]);
  mockPlayers[0].start();
  jest.advanceTimersByTime(1000);
  await settleMedia();
  expect(mockPlayers.at(-1)?.source).toBe(track("exploration").url);
});

test("a ready combat source crossfades from the old channel's current gain", async () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ crossfadeMs: 330, fadeOutMs: 2000 });
  startMusicEngine();
  transitionToMusic("exploration");
  await settleMedia();
  jest.advanceTimersByTime(33);
  const old = mockPlayers[0];
  sessionStore.getState().setCombat(true);
  jest.advanceTimersByTime(99);
  const before = old.volume;
  await settleMedia();
  expect(old.removed).toBe(false);
  expect(old.volume).toBe(before);
  jest.advanceTimersByTime(33);
  expect(old.volume).toBeCloseTo(before * 0.9);
  expect(mockPlayers[1].source).toBe(track("combat_standard").url);
});

test("combat fades both tracks of an unfinished crossfade from their current gains", async () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ crossfadeMs: 330, fadeOutMs: 330 });
  startMusicEngine();
  transitionToMusic("exploration");
  await settleMedia();
  jest.advanceTimersByTime(33);
  transitionToMusic("tension");
  await settleMedia();
  jest.advanceTimersByTime(99);
  sessionStore.getState().setCombat(true);
  jest.advanceTimersByTime(33);
  expect(mockPlayers[0].volume).toBeCloseTo(0.3 * 0.7 * 0.9);
  expect(mockPlayers[1].volume).toBeCloseTo(0.3 * 0.3 * 0.9);
});

test("a one-shot asked for again before its replacement arrives still returns", async () => {
  jest.useFakeTimers();
  transitionToMusic("exploration");
  await settleMedia();
  transitionToMusic("wonder");
  await settleMedia();
  mockPlayers[1].start();
  transitionToMusic("tension");
  transitionToMusic("wonder");
  await settleMedia();
  mockPlayers.at(-1)!.start();
  jest.advanceTimersByTime(1000);
  await settleMedia();
  expect(mockPlayers.at(-1)?.source).toBe(track("tension").url);
});

test("a track asked for again while it fades out plays on", async () => {
  jest.useFakeTimers();
  _setDurationsForTesting({ fadeOutMs: 330 });
  transitionToMusic("exploration");
  await settleMedia();
  jest.advanceTimersByTime(33);
  transitionToMusic("silence");
  jest.advanceTimersByTime(99);
  transitionToMusic("exploration");
  await settleMedia();
  jest.advanceTimersByTime(330);
  expect(mockPlayers.at(-1)).toMatchObject({ source: track("exploration").url, removed: false });
  expect(mockPlayers.at(-1)?.volume).toBeCloseTo(0.3);
});

test("a one-shot that starts late does not displace the loop asked for after it", async () => {
  jest.useFakeTimers();
  transitionToMusic("exploration");
  await settleMedia();
  transitionToMusic("wonder");
  await settleMedia();
  const pending = Promise.withResolvers<void>();
  await bind(tracks, pending.promise);
  transitionToMusic("tension");
  mockPlayers[1].start();
  jest.advanceTimersByTime(1000);
  pending.resolve();
  await settleMedia();
  expect(mockPlayers.at(-1)?.source).toBe(track("tension").url);
});

test("a missing combat track retires exploration and leaves combat hits audible", async () => {
  jest.useFakeTimers();
  await bind(tracks.filter(({ id }) => id !== "combat_standard"));
  startMusicEngine();
  transitionToMusic("exploration");
  await settleMedia();
  sessionStore.getState().setCombat(true);
  playSfx("weapon_hit");
  await settleMedia();
  jest.advanceTimersByTime(66);
  expect(mockPlayers[0].removed).toBe(true);
  expect(mockPlayers).toHaveLength(2);
  expect(mockPlayers[1].playCalls).toBe(1);
  expect(mockPlayers[1].volume).toBeGreaterThan(0);
});

test("a boss fight already under way starts boss music on connect", async () => {
  sessionStore.getState().setCombatDifficulty("hard");
  sessionStore.getState().setCombat(true);
  startMusicEngine();
  await settleMedia();
  expect(mockPlayers.map(({ source }) => source)).toEqual([track("combat_boss").url]);
});

test("returning to an audible track disposes the browser player still waiting for bytes", async () => {
  const native = Platform.OS;
  Reflect.set(Platform, "OS", "web");
  try {
    transitionToMusic("exploration");
    await settleMedia();
    mockPlayers[0].start(0.2);
    transitionToMusic("tension");
    await settleMedia();
    const pending = mockPlayers[1];
    pending.buffer();
    transitionToMusic("exploration");
    await settleMedia();
    pending.start(0.2);
    expect(pending.removed).toBe(true);
    expect(mockPlayers.filter(({ removed }) => !removed)).toEqual([mockPlayers[0]]);
  } finally {
    Reflect.set(Platform, "OS", native);
  }
});
