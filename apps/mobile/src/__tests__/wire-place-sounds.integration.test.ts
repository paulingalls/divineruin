import type { GameEvent } from "@divineruin/shared/wire/game_event";
import { afterEach, beforeEach, expect, jest, test } from "bun:test";
import { _resetForTesting, startSoundscapeEngine } from "@/audio/soundscape-player";
import { releaseAllPlayers } from "@/audio/sfx-player";
import { packAcceptanceFile } from "../../../../packages/shared/fixtures/pack-file";
import { bindMediaRelease } from "@/media/media-catalog";
import { authoredSoundscapes, settleMedia } from "./soundscape-test-media";
import { mockPlayers } from "./audio-player.mock";
import { resetStores } from "./use-game-events.helpers";
import { replay, runPython, startReplay } from "./wire-replay";

packAcceptanceFile();

const catalog = await authoredSoundscapes();

const { packets, playerId } = runPython("wire_place_sound_packets") as {
  packets: string[];
  playerId: string;
};

function packetFor(type: "location_changed" | "time_of_day_changed", destination: string) {
  const raw = packets.find((raw) => {
    const packet = JSON.parse(raw) as GameEvent;
    if (type === "location_changed") {
      return packet.type === type && packet.new_location === destination;
    }
    return (
      packet.type === type && packet.location_id === destination && packet.time_of_day === "night"
    );
  });
  if (raw === undefined) throw new Error(`Missing ${type} from the room for ${destination}`);
  return raw;
}

function loop(name: string) {
  const player = mockPlayers.findLast(
    ({ loop, source }) =>
      loop &&
      (String(source).endsWith(`/soundscapes/${name}.mp3`) ||
        catalog.rows.some((row) => row.id === name && row.url === source)),
  );
  if (!player) throw new Error(`No looping player for ${name}`);
  return player;
}

beforeEach(async () => {
  jest.useFakeTimers();
  startReplay(playerId);
  catalog.serve();
  bindMediaRelease("1", catalog.beds);
  await settleMedia();
  startSoundscapeEngine();
});

afterEach(() => {
  _resetForTesting();
  releaseAllPlayers();
  resetStores();
  mockPlayers.length = 0;
  jest.restoreAllMocks();
  jest.useRealTimers();
});

test("a daytime forge arrival plays the forge loop", async () => {
  replay(packetFor("location_changed", "accord_forge"));
  await settleMedia();
  jest.advanceTimersByTime(2600);
  const forge = loop("forge_hammering");
  expect(forge.playCalls).toBe(1);
  expect(forge.volume).toBeGreaterThan(0);
});

test("stationary Millhaven nightfall crossfades the day and village night loop", async () => {
  replay(packetFor("location_changed", "millhaven"));
  jest.advanceTimersByTime(2600);
  const day = loop("rural_town_uneasy");
  const settled = day.volume;
  expect(settled).toBeGreaterThan(0);

  replay(packetFor("time_of_day_changed", "millhaven"));
  await settleMedia();
  const night = loop("village_night");
  expect(night.playCalls).toBe(1);
  expect(night.volume).toBe(0);
  expect(day.removed).toBe(false);

  jest.advanceTimersByTime(1250);
  expect(day.volume).toBeCloseTo(settled / 2, 2);
  expect(night.volume).toBeCloseTo(settled / 2, 2);

  jest.advanceTimersByTime(1350);
  expect(day.removed).toBe(true);
  expect(night.removed).toBe(false);
  expect(night.volume).toBeCloseTo(settled);
});
