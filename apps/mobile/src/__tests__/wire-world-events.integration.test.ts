import { types, type DispositionChanged, type GameEvent } from "@divineruin/shared/wire/game_event";
import { lookupSound } from "@/audio/sound-registry";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import { panelStore, type MapPosition } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { sessionStore } from "@/stores/session-store";
import { transcriptStore } from "@/stores/transcript-store";
import { expect, jest, spyOn, test } from "bun:test";
import { _getMusicState, _resetForTesting } from "@/audio/music-player";
import * as files from "@/media/media-cache";
import { bindMediaRelease } from "@/media/media-catalog";
import { serveMedia, settleMedia } from "./soundscape-test-media";
import { releaseAllPlayers } from "@/audio/sfx-player";
import { mockPlayers } from "./audio-player.mock";
import {
  checkPacketClosure,
  eventGroup,
  expectReceiptRefusal,
  replay,
  runPython,
  startReplay,
} from "./wire-replay";

const world = runPython("wire_world_event_packets") as {
  playerId: string;
  packets: string[];
  prefetch: { playerId: string; raw: string; release_id: string };
  location: {
    name: string;
    atmosphere: string;
    region: string;
    tags: string[];
    map_position: MapPosition;
    corruption_level: number;
  };
  companion: { name: string; voiceId: string };
  classOptions: { id: string; name: string }[];
  chosenClass: string;
  portraitUrl: string;
  savedDisposition: DispositionChanged["new"];
  disposition: Pick<DispositionChanged, "npc_id" | "npc_name" | "reason" | "previous" | "new">;
};
const music = packetsOf("set_music_state").at(0);
if (music === undefined) throw new Error("Creation music was not published");
const invalidMusic = { ...music.packet, music_state: "wire_unknown" };
const arrivalForRefusal = packetsOf("location_changed")[0];
const invalidPeriod = { ...arrivalForRefusal.packet, time_of_day: "invalid-period" };
const nightfall = packetsOf("time_of_day_changed")[0];
const invalidNightfall = { ...nightfall.packet, time_of_day: "invalid-period" };
const [musicRefusal, periodRefusal, nightfallRefusal] = checkPacketClosure(
  eventGroup("world"),
  world.packets,
  world.playerId,
  [invalidMusic, invalidPeriod, invalidNightfall],
);

test("the schema refuses unknown music before replacing an active track", async () => {
  const sha256 = "a".repeat(64);
  const url = `https://wire.test/${sha256}.mp3`;
  const fetchCatalog = serveMedia([
    { id: "exploration", kind: "music", url, sha256, loop: true, duration_ms: 1000 },
  ]);
  jest.useFakeTimers();
  try {
    startReplay(world.playerId);
    bindMediaRelease("902");
    replay(music.raw);
    await settleMedia();
    expect(_getMusicState()).toBe("exploration");
    const player = mockPlayers.at(-1);
    expect(player?.source).toBe(url);
    expectReceiptRefusal(
      "set_music_state",
      JSON.stringify(invalidMusic),
      "wire/events/world.schema.json#/$defs/setMusicState: /music_state: must be equal to one of the allowed values",
    );
    await settleMedia();
    expect(mockPlayers.at(-1)).toBe(player);
    expect(player?.removed).toBe(false);
    expect(musicRefusal.error).toMatch(
      /^wire\/events\/world\.schema\.json#\/\$defs\/setMusicState: \/music_state:/,
    );
    expect(musicRefusal).toMatchObject({
      room: 0,
      bus: 0,
    });
  } finally {
    _resetForTesting();
    bindMediaRelease();
    fetchCatalog.mockRestore();
    releaseAllPlayers();
    jest.useRealTimers();
  }
});

test("the publisher refuses an invalid arrival period before delivery", () => {
  expect(periodRefusal.error).toMatch(
    /^wire\/events\/world\.schema\.json#\/\$defs\/locationChanged: \/time_of_day:/,
  );
  expect(periodRefusal).toMatchObject({ room: 0, bus: 0 });
});

test("receipt refuses an invalid arrival period before replacing the projection", () => {
  jest.useFakeTimers();
  try {
    startReplay(world.playerId);
    replay(arrivalForRefusal.raw);
    expectReceiptRefusal(
      "location_changed",
      JSON.stringify(invalidPeriod),
      "wire/events/world.schema.json#/$defs/locationChanged: /time_of_day: must be equal to one of the allowed values",
    );
  } finally {
    jest.useRealTimers();
  }
});

function packetsOf<Type extends GameEvent["type"]>(type: Type) {
  return world.packets
    .map((raw) => ({ raw, packet: JSON.parse(raw) as GameEvent }))
    .filter(
      (entry): entry is { raw: string; packet: Extract<GameEvent, { type: Type }> } =>
        entry.packet.type === type,
    );
}

test("seeded world and creation packets reach the mobile HUD and audio players", () => {
  jest.useFakeTimers();
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    startReplay(world.playerId);
    const arrivals = packetsOf("location_changed");
    const [path, arrival, returnTrip] = arrivals;
    replay(path.raw);
    replay(arrival.raw);
    const location = arrival.packet;
    expect(sessionStore.getState().locationContext).toEqual({
      locationId: location.new_location,
      locationName: world.location.name,
      atmosphere: world.location.atmosphere,
      region: world.location.region,
      tags: world.location.tags,
      ambientSounds: location.ambient_sounds,
      timeOfDay: location.time_of_day,
    });
    expect(characterStore.getState().character).toMatchObject({
      locationId: location.new_location,
      locationName: world.location.name,
    });
    expect(panelStore.getState().mapProgress).toContainEqual({
      locationId: location.new_location,
      visited: true,
      connections: location.connections,
    });
    expect(location.connections.length).toBeGreaterThan(0);
    for (const connection of location.connections) {
      expect(panelStore.getState().mapProgress.some((node) => node.locationId === connection)).toBe(
        true,
      );
    }
    expect(panelStore.getState().mapLocations.get(location.new_location)).toEqual(
      world.location.map_position,
    );

    const [corruption, clearedCorruption] = packetsOf("hollow_corruption_changed");
    authStore.setState({ playerId: "teammate" });
    replay(corruption.raw);
    expect(sessionStore.getState().corruptionLevel).toBe(0);
    authStore.setState({ playerId: world.playerId });
    replay(corruption.raw);
    expect(sessionStore.getState().corruptionLevel).toBe(world.location.corruption_level);
    replay(returnTrip.raw);
    replay(clearedCorruption.raw);
    expect(sessionStore.getState().corruptionLevel).toBe(0);

    const [cue] = packetsOf("companion_cue");
    portraitStore.getState().setCompanionIdentity(world.companion.name, world.companion.voiceId);
    portraitStore.getState().setCompanionPortraits("/api/assets/images/fixture_rook", null);
    replay(cue.raw);
    expect(portraitStore.getState().companionVisible).toBe(true);
    jest.advanceTimersByTime(5000);
    expect(portraitStore.getState().companionVisible).toBe(false);

    transcriptStore.getState().clear();
    for (const { raw } of packetsOf("transcript_entry")) replay(raw);
    expect(transcriptStore.getState().entries.map(({ id: _id, ...entry }) => entry)).toEqual(
      packetsOf("transcript_entry").map(({ packet }) => ({
        speaker: packet.speaker,
        playerId: packet.player_id,
        character: packet.character,
        emotion: packet.emotion,
        text: packet.text,
        timestamp: packet.timestamp,
      })),
    );
    expect(transcriptStore.getState().entries.map(({ speaker }) => speaker)).toEqual([
      "player",
      "npc",
      "dm",
      "tool",
    ]);

    const [race, calling, clear] = packetsOf("creation_cards");
    replay(race.raw);
    expect(hudStore.getState().creationCards[0]?.category).toBe("race");
    replay(calling.raw);
    expect(hudStore.getState().creationCards.map(({ imageUrl: _image, ...card }) => card)).toEqual(
      calling.packet.cards.map((card, index) => ({
        id: world.classOptions[index]?.id,
        title: world.classOptions[index]?.name,
        description: card.description,
        category: "class",
      })),
    );
    for (const [index, card] of hudStore.getState().creationCards.entries()) {
      expect(card.imageUrl).toMatch(/^https?:\/\//);
      expect(new URL(card.imageUrl!).pathname).toBe(calling.packet.cards[index].image_url!);
    }
    replay(packetsOf("creation_card_selected")[0].raw);
    expect(hudStore.getState().selectedCreationCard).toBe(world.chosenClass);
    replay(clear.raw);
    expect(hudStore.getState()).toMatchObject({ creationCards: [], selectedCreationCard: null });

    replay(packetsOf("player_portrait_ready")[0].raw);
    expect(characterStore.getState().character?.portraitUrl).toBe(world.portraitUrl);
    expect(portraitStore.getState().playerPortraitUrl).toBe(world.portraitUrl);
    const [sound] = packetsOf("play_sound");
    replay(sound.raw);
    expect(mockPlayers.at(-1)).toMatchObject({
      source: lookupSound(sound.packet.sound_name),
      playCalls: 1,
    });

    const [disposition] = packetsOf("disposition_changed");
    expect(disposition.packet).toEqual({
      type: "disposition_changed",
      ...world.disposition,
      new: world.savedDisposition,
    });
    const [whisper] = packetsOf("world_event");
    expect(whisper.packet.event_id).toBe("god_whisper:player_patron");
    replay(disposition.raw);
    replay(whisper.raw);
    expect(error).not.toHaveBeenCalled();
  } finally {
    error.mockRestore();
    _resetForTesting();
    releaseAllPlayers();
    jest.useRealTimers();
  }
});

test("replays a night arrival at the quay and replaces it with a morning arrival", () => {
  jest.useFakeTimers();
  try {
    startReplay(world.playerId);
    const arrivals = packetsOf("location_changed");
    replay(arrivals.at(-1)!.raw);
    expect(sessionStore.getState().locationContext).toMatchObject({
      locationId: "fixture_quay",
      timeOfDay: "night",
      atmosphere: "windswept and still",
      ambientSounds: "wind_ruins",
    });
    replay(arrivals.at(-3)!.raw);
    expect(sessionStore.getState().locationContext).toMatchObject({
      timeOfDay: "morning",
      atmosphere: "windworn",
      ambientSounds: "harbor_quiet",
    });
  } finally {
    jest.useRealTimers();
  }
});

test("replays the room's nightfall at the quay, including after a delayed morning arrival", () => {
  jest.useFakeTimers();
  try {
    startReplay(world.playerId);
    const morning = packetsOf("location_changed").at(-3)!;
    replay(morning.raw);
    const scene = sessionStore.getState().locationContext;
    if (!scene) throw new Error("Quay arrival did not initialize the scene");
    expect(scene).toMatchObject({ locationId: "fixture_quay", timeOfDay: "morning" });

    for (const raw of [nightfall.raw, morning.raw, nightfall.raw]) replay(raw);
    expect(sessionStore.getState().locationContext).toEqual({
      ...scene,
      timeOfDay: "night",
      atmosphere: "windswept and still",
      ambientSounds: "wind_ruins",
    });
    expectReceiptRefusal(
      "time_of_day_changed",
      JSON.stringify(invalidNightfall),
      "wire/events/world.schema.json#/$defs/timeOfDayChanged: /time_of_day: must be equal to one of the allowed values",
    );
    expect(nightfallRefusal.error).toMatch(
      /^wire\/events\/world\.schema\.json#\/\$defs\/timeOfDayChanged: \/time_of_day:/,
    );
    expect(nightfallRefusal).toMatchObject({ room: 0, bus: 0 });
  } finally {
    jest.useRealTimers();
  }
});

const shapes = {
  playSound: { sound_name: "string" },
  setMusicState: { music_state: "enum" },
  locationChanged: {
    previous_location: "string,null",
    new_location: "string",
    location_name: "string",
    atmosphere: "string",
    region: "string",
    ambient_sounds: "string",
    time_of_day: "string",
    connections: "array",
    tags: "array",
    map_locations: "array",
  },
  hollowCorruptionChanged: {
    player_id: "string",
    location_id: "string",
    level: "integer",
    previous: "integer",
  },
  dispositionChanged: {
    npc_id: "string",
    npc_name: "string",
    reason: "string",
    previous: "enum",
    new: "enum",
  },
  worldEvent: { event_id: "string" },
  transcriptEntry: {
    speaker: "enum",
    character: "string,null",
    emotion: "string,null",
    player_id: "string,null",
    text: "string",
    timestamp: "number",
  },
  companionCue: { voice_id: "string" },
  creationCards: { cards: "array" },
  creationCardSelected: { category: "string", value: "string" },
  playerPortraitReady: { url: "string" },
};

type Edit = { definition: keyof typeof shapes; path: string[]; value?: unknown; message: string };
const typeMessage = (type: string) =>
  type === "enum" ? "must be equal to one of the allowed values" : `must be ${type}`;
const fields = (
  definition: Edit["definition"],
  path: string[],
  types: Record<string, string>,
): Edit[] =>
  Object.entries(types).flatMap(([key, type]) => [
    { definition, path: [...path, key], message: `must have required property '${key}'` },
    ...(definition === "setMusicState"
      ? []
      : [
          {
            definition,
            path: [...path, key],
            value: type === "integer" ? 1.5 : false,
            message: typeMessage(type),
          },
        ]),
  ]);
const edits: Edit[] = [
  ...Object.entries(shapes).flatMap(([definition, types]) =>
    fields(definition as Edit["definition"], [], types),
  ),
  ...fields("locationChanged", ["map_locations", "0"], {
    location_id: "string",
    x: "number",
    y: "number",
    label: "string",
    region: "string",
  }),
  ...fields("creationCards", ["cards", "0"], {
    id: "string",
    title: "string",
    description: "string",
    category: "string",
  }),
  {
    definition: "creationCards",
    path: ["cards", "0", "image_url"],
    value: false,
    message: "must be string",
  },
  {
    definition: "playSound",
    path: ["sound_name"],
    value: "",
    message: "must NOT have fewer than 1 characters",
  },
  ...["connections", "tags"].map((key): Edit => ({
    definition: "locationChanged",
    path: [key, "0"],
    value: false,
    message: "must be string",
  })),
  ...(
    [
      ["locationChanged", "map_locations"],
      ["creationCards", "cards"],
    ] as const
  ).flatMap(([definition, key]): Edit[] => [
    { definition, path: [key, "0"], value: false, message: "must be object" },
    {
      definition,
      path: [key, "0", "wire_extra_probe"],
      value: true,
      message: "must NOT have additional properties",
    },
  ]),
  ...["level", "previous"].flatMap((key): Edit[] => [
    { definition: "hollowCorruptionChanged", path: [key], value: -1, message: "must be >= 0" },
    { definition: "hollowCorruptionChanged", path: [key], value: 4, message: "must be <= 3" },
  ]),
];

for (const { definition, path, value, message } of edits) {
  test(`${definition} refuses ${path.join(".")} = ${JSON.stringify(value)}`, () => {
    const type = types[definition];
    const raw = packetsOf(type).at(0)?.raw;
    if (raw === undefined) throw new Error(`No producer packet for ${type}`);
    const packet = JSON.parse(raw) as Record<string, unknown>;
    const property = path.at(-1)!;
    const parentPath = path.slice(0, -1);
    const parent = parentPath.reduce((node, key) => node[key] as Record<string, unknown>, packet);
    if (value === undefined) delete parent[property];
    else parent[property] = value;
    const pointer = value === undefined || property === "wire_extra_probe" ? parentPath : path;
    jest.useFakeTimers();
    try {
      expectReceiptRefusal(
        type,
        JSON.stringify(packet),
        `wire/events/world.schema.json#/$defs/${definition}: /${pointer.join("/")}: ${message}`,
      );
    } finally {
      jest.useRealTimers();
    }
  });
}

test("a validated Python arrival offers noncurrent art to the file cache", async () => {
  const { playerId, raw, release_id } = world.prefetch;
  const sha256 = "b".repeat(64);
  const art = {
    id: "fixture_quay",
    kind: "location_art",
    sha256,
    url: `https://wire.test/${sha256}.png`,
  };
  const fetchCatalog = serveMedia([art]);
  const replace = spyOn(files, "replaceMediaPrefetch");
  jest.useFakeTimers();
  try {
    startReplay(playerId);
    bindMediaRelease(release_id);
    replay(raw);
    await settleMedia();
    expect(replace).toHaveBeenLastCalledWith([art]);
    expect(sessionStore.getState().locationContext?.locationId).toBe("fixture_path");
    const count = replace.mock.calls.length;
    expectReceiptRefusal(
      "location_changed",
      JSON.stringify({ ...JSON.parse(raw), media_prefetch: [17] }),
      "wire/events/world.schema.json#/$defs/locationChanged: /media_prefetch/0: must be string",
    );
    expect(replace).toHaveBeenCalledTimes(count);
  } finally {
    bindMediaRelease();
    replace.mockRestore();
    fetchCatalog.mockRestore();
    jest.useRealTimers();
  }
});
