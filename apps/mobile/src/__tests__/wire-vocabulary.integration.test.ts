import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, expect, jest, spyOn, test } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";
import {
  CONDITION_NAMES,
  HOLLOW_ECHO_BANDS,
  MUSIC_STATES,
  RESONANCE_STATES,
} from "@divineruin/shared";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import * as E from "@/audio/event-types";
import {
  _getMusicState,
  _getState,
  _resetForTesting,
  _setDurationsForTesting,
} from "@/audio/music-player";
import { lookupMusic } from "@/audio/music-registry";
import { authStore } from "@/stores/auth-store";
import { HOLLOW_ECHO_DISPLAY, hudStore, RESONANCE_DISPLAY } from "@/stores/hud-store";
import { validateEncounterActionShape } from "../../../../packages/shared/src/entities/encounter";
import { mockPlayers } from "./audio-player.mock";
import { encode, resetStores } from "./use-game-events.helpers";

const capture = Bun.spawnSync(
  [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "apps/agent",
    "python",
    "apps/agent/tests/wire_vocabulary_packets.py",
  ],
  {
    cwd: fileURLToPath(new URL("../../../..", import.meta.url)),
    env: {
      ...process.env,
      PYTHONPATH: "apps/agent",
      GAME_PACK_DIR: process.env.GAME_PACK_DIR ?? "games/fixture",
      ALLOW_PAID_TESTS: "",
      REQUIRE_REAL_LLM: "",
    },
  },
);
if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());
const { packets: raw, conditionNames } = JSON.parse(capture.stdout.toString()) as {
  packets: unknown;
  conditionNames: string[];
};
if (!Array.isArray(raw) || !raw.length) throw new Error("Agent emitted no wire vocabulary packets");

const packets = raw.map((text: unknown) => {
  if (typeof text !== "string") throw new Error("Agent packet must be serialized text");
  return {
    bytes: new TextEncoder().encode(text),
    event: JSON.parse(text) as Record<string, unknown>,
  };
});
const agent = new Participant(
  "agent",
  "dm",
  undefined,
  undefined,
  undefined,
  undefined,
  ParticipantKind.AGENT,
);

beforeEach(() => {
  resetStores();
  jest.useFakeTimers();
  _resetForTesting();
  _setDurationsForTesting({ fadeInMs: 1, fadeOutMs: 1, crossfadeMs: 1 });
  mockPlayers.length = 0;
});
afterEach(() => {
  _resetForTesting();
  jest.useRealTimers();
});

function casesFor(type: string, property: string, ids: readonly string[]) {
  const cases = packets.filter(({ event }) => event.type === type);
  expect(cases.map(({ event }) => event[property]).sort()).toEqual([...ids].sort());
  return cases;
}

test("shared encounter validation accepts every installed Python condition", () => {
  expect(conditionNames.length).toBeGreaterThan(0);
  for (const name of conditionNames) {
    validateEncounterActionShape({ name, applies_condition: name, save: "wisdom", dc: 12 });
  }
  expect(conditionNames.toSorted()).toEqual(CONDITION_NAMES.toSorted());
});

test("agent Resonance packets drive each local HUD state and its qualitative display", () => {
  authStore.setState({ playerId: "wire-player" });
  for (const { bytes, event } of casesFor(E.RESONANCE_CHANGED, "state", RESONANCE_STATES)) {
    expect(event).toEqual({
      type: E.RESONANCE_CHANGED,
      state: event.state,
      caster_id: "wire-player",
    });
    handleGameEventMessage({ from: agent, payload: bytes });
    const state = hudStore.getState().resonanceState;
    if (typeof event.state !== "string") throw new Error("Resonance packet has no state");
    expect(state).toBe(event.state);
    if (!state) throw new Error("Resonance packet left the HUD empty");
    expect(RESONANCE_DISPLAY[state]?.label).toMatch(/\S/);
    expect(RESONANCE_DISPLAY[state]?.color).toMatch(/\S/);
  }
});

test("agent Hollow Echo packets create a fresh qualitative overlay for every band", () => {
  for (const { bytes, event } of casesFor(E.HOLLOW_ECHO_RESULT, "band", HOLLOW_ECHO_BANDS)) {
    expect(event).toEqual({ type: E.HOLLOW_ECHO_RESULT, band: event.band });
    hudStore.getState().reset();
    handleGameEventMessage({ from: agent, payload: bytes });
    const overlays = hudStore.getState().overlays;
    expect(overlays).toHaveLength(1);
    const overlay = overlays.at(0);
    expect(overlay).toMatchObject({ type: "hollow_echo", payload: { band: event.band } });
    const band = overlay?.payload.band;
    if (typeof band !== "string") throw new Error("Hollow Echo overlay has no band");
    expect(HOLLOW_ECHO_DISPLAY[band]?.label).toMatch(/\S/);
    expect(HOLLOW_ECHO_DISPLAY[band]?.color).toMatch(/\S/);
  }
});

test("agent music packets play each bundled track and fade to silence", () => {
  const cases = casesFor(E.SET_MUSIC_STATE, "music_state", MUSIC_STATES);
  for (const { bytes, event } of cases) {
    const id = event.music_state;
    if (typeof id !== "string") throw new Error("Music packet has no state");
    expect(event).toEqual({ type: E.SET_MUSIC_STATE, music_state: id });
    if (id === "silence") continue;
    const entry = lookupMusic(id);
    if (!entry) throw new Error(`Music state ${id} has no track`);
    const before = mockPlayers.length;
    handleGameEventMessage({ from: agent, payload: bytes });
    expect(_getMusicState()).toBe(id);
    expect(mockPlayers).toHaveLength(before + 1);
    expect(mockPlayers[before]).toMatchObject({
      source: entry.asset,
      playCalls: 1,
      removed: false,
    });
    jest.advanceTimersByTime(100);
  }
  const silence = cases.find(({ event }) => event.music_state === "silence");
  if (!silence) throw new Error("Agent did not publish silence");
  const previousPlayer = mockPlayers.at(-1);
  expect(previousPlayer?.removed).toBe(false);
  handleGameEventMessage({ from: agent, payload: silence.bytes });
  jest.advanceTimersByTime(100);
  expect(_getMusicState()).toBe("silence");
  expect(_getState()).toBe("idle");
  expect(previousPlayer?.removed).toBe(true);
});

test("invalid music messages preserve an active track and only unknown strings warn", () => {
  const playing = packets.find(({ event }) => event.music_state === "exploration");
  if (!playing) throw new Error("Agent did not publish exploration");
  handleGameEventMessage({ from: agent, payload: playing.bytes });
  jest.advanceTimersByTime(100);
  const player = mockPlayers.at(0);
  if (!player) throw new Error("Exploration packet did not create a player");
  expect(player.playCalls).toBe(1);
  const warn = spyOn(console, "warn").mockImplementation(() => {});
  try {
    for (const invalid of [{}, { music_state: 42 }, { music_state: "unknown_wire_music" }]) {
      handleGameEventMessage({
        from: agent,
        payload: encode({ type: E.SET_MUSIC_STATE, ...invalid }),
      });
      jest.advanceTimersByTime(100);
      expect(_getMusicState()).toBe("exploration");
      expect(mockPlayers).toEqual([player]);
      expect(player.removed).toBe(false);
    }
    expect(warn.mock.calls).toEqual([["[game-events] Invalid music_state:", "unknown_wire_music"]]);
  } finally {
    warn.mockRestore();
  }
});
