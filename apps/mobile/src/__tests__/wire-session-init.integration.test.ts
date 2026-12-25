import type { SessionInit } from "@divineruin/shared/wire/game_event";
import { afterEach, beforeEach, expect, jest, spyOn, test } from "bun:test";
import { parseInventoryItems } from "@/audio/game-event-parsing";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { sessionStore } from "@/stores/session-store";
import * as files from "@/media/media-cache";
import { bindMediaRelease, mediaRelease } from "@/media/media-catalog";
import {
  expectReceiptRefusal,
  expectUnchanged,
  replay,
  runPython,
  snapshotStores,
} from "./wire-replay";
import { resetStores } from "./use-game-events.helpers";
import { settleMedia } from "./soundscape-test-media";

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

const captures = runPython("wire_session_init_packets") as Record<string, string>;

function capture(name: string): SessionInit {
  return JSON.parse(captures[name]) as SessionInit;
}

test("the real creation cue selects its pin before hydration supplies the authored beds", async () => {
  resetStores();
  const init = capture("creation_init");
  authStore.setState({ playerId: init.character.player_id, token: "wire-creation-token" });
  const requests: { url: string; auth: string | null }[] = [];
  const sha256 = "c".repeat(64);
  const loop = {
    id: "dungeon_ancient_hum",
    kind: "soundscape",
    sha256,
    url: `https://wire.test/${sha256}.mp3`,
  };
  const replace = spyOn(files, "replaceMediaPrefetch");
  const fetchCatalog = spyOn(globalThis, "fetch").mockImplementation(
    Object.assign(
      (input: RequestInfo | URL, options?: RequestInit) => {
        requests.push({
          url: input instanceof Request ? input.url : String(input),
          auth: new Headers(options?.headers).get("authorization"),
        });
        return Promise.resolve(Response.json({ media: [loop] }));
      },
      { preconnect: fetch.preconnect },
    ),
  );
  try {
    const badInit = { ...init, player_id: "different-player" };
    const errors = spyOn(console, "error").mockImplementation(() => {});
    try {
      replay(JSON.stringify(badInit));
      const cue = JSON.parse(captures.creation_cue) as Record<string, unknown>;
      replay(JSON.stringify({ ...cue, release_id: "01" }));
      await settleMedia();
      expect(mediaRelease()).toBeUndefined();
      expect(requests).toEqual([]);
    } finally {
      errors.mockRestore();
    }

    replay(captures.creation_cue);
    await settleMedia();
    const release = mediaRelease();
    expect(release?.id).toBe(init.release_id);
    expect(release?.beds).toEqual({});
    expect(requests).toHaveLength(1);
    expect(new URL(requests[0].url).searchParams.get("release_id")).toBe(init.release_id!);
    expect(requests[0].auth).toBe("Bearer wire-creation-token");

    replay(captures.creation_init);
    await settleMedia();
    expect(mediaRelease()).toBe(release);
    expect(release?.beds).toMatchObject({ dungeon_ancient_hum: "wind_ruins" });
    expect(init.location?.ambient_sounds).not.toBe(loop.id);
    expect(replace).toHaveBeenLastCalledWith([loop]);
    const count = replace.mock.calls.length;
    expectReceiptRefusal(
      "session_init",
      JSON.stringify({ ...init, media_prefetch: [17] }),
      "wire/events/session.schema.json#/$defs/sessionInit: /media_prefetch/0: must be string",
    );
    expect(replace).toHaveBeenCalledTimes(count);
    expect(requests).toHaveLength(1);
  } finally {
    bindMediaRelease();
    replace.mockRestore();
    fetchCatalog.mockRestore();
    resetStores();
  }
});

function expectPanel(packet: SessionInit) {
  const panel = panelStore.getState();
  const { character } = packet;
  expect(panel.patronSnapshot).toEqual({
    player_id: character.player_id,
    patron_revision: packet.patron_revision,
    divine_favor: character.divine_favor,
    abilities: packet.abilities,
  });
  expect(panel.characterDetail).toEqual({
    abilities: packet.abilities,
    race: character.race,
    attributes: character.attributes,
    ac: character.ac,
    proficiencies: character.proficiencies,
    savingThrowProficiencies: character.saving_throw_proficiencies,
    equipment: character.equipment,
    gold: character.gold,
    divineFavor: character.divine_favor,
    spells: packet.spells,
  });
  expect(panel.inventoryOwner).toBe(character.player_id);
  expect(panel.inventoryRevision).toBe(packet.inventory_revision);
  expect(panel.inventory).toEqual(parseInventoryItems(packet.inventory));
  expect(panel.quests.map(({ questId }) => questId)).toEqual(
    packet.quests.map(({ quest_id }) => quest_id),
  );
  expect(panel.mapLocations.size).toBe(packet.map_locations.length);
  for (const { location_id, x, y, label, region } of packet.map_locations) {
    expect(panel.mapLocations.get(location_id)).toEqual({ x, y, label, region });
  }
  for (const { location_id, connections } of packet.map_progress) {
    expect(panel.mapProgress).toContainEqual({
      locationId: location_id,
      visited: true,
      connections,
    });
  }
  if (!packet.location && packet.map_progress.length === 0) {
    expect(panel.mapProgress).toEqual([]);
  }
}

function expectPortraits(packet: SessionInit, playerPortraitUrl = packet.character.portrait_url) {
  expect(portraitStore.getState()).toMatchObject({
    companionName: packet.companion?.name ?? null,
    companionVoiceId: packet.companion?.voice_id ?? null,
    companionPrimaryUrl: packet.portraits.companion?.primary ?? null,
    companionAlertUrl: packet.portraits.companion?.alert ?? null,
    npcPortraitMap: packet.portraits.npcs,
    playerPortraitUrl,
  });
  expect(portraitStore.getState().npcPortraitMap).toEqual(packet.portraits.npcs);
}

test.each(["caster", "wanderer", "native", "choir"])(
  "applies the exact Python session init bytes for %s",
  (name) => {
    const packet = capture(name);
    const { character, location } = packet;
    if (name === "caster") {
      expect(location?.name).toBeTruthy();
      expect(packet.inventory.length).toBeGreaterThan(0);
      expect(packet.quests[0]?.stages.length).toBeGreaterThan(0);
      expect(packet.map_locations.length).toBeGreaterThan(0);
      expect(packet.map_progress.length).toBeGreaterThan(0);
      expect(packet.spells.core.some((spell) => spell.focus_cost === 0)).toBe(true);
      expect(packet.spells.learned.length).toBeGreaterThan(0);
      expect(character.gold % 1).not.toBe(0);
      expect(character.temp_hp).toBeGreaterThan(0);
      expect(character.divine_favor).not.toBeNull();
      expect(packet.companion).not.toBeNull();
      expect(packet.portraits.companion).not.toBeNull();
    }
    if (name === "choir") {
      expect(character.player_id).toBe(capture("caster").character.player_id);
      expect(packet.player_id).toBe(character.player_id);
      expect(character.hp).toEqual({ current: 28, max: 33 });
    }
    resetStores();
    if (name !== "wanderer") authStore.setState({ playerId: character.player_id });
    const error = spyOn(console, "error").mockImplementation(() => {});
    try {
      replay(captures[name]);
      expect(characterStore.getState().character).toEqual({
        playerId: character.player_id,
        name: character.name,
        race: character.race,
        className: character.class,
        level: character.level,
        xp: character.xp,
        locationId: character.location_id,
        locationName: location?.name ?? "",
        hpCurrent: character.hp.current,
        hpMax: character.hp.max,
        tempHp: character.temp_hp,
        deity: character.deity ?? "",
        portraitUrl: character.portrait_url,
      });
      expect(sessionStore.getState().locationContext).toEqual(
        location && {
          locationId: location.id,
          locationName: location.name,
          atmosphere: location.atmosphere,
          region: location.region,
          tags: location.tags,
          ambientSounds: location.ambient_sounds ?? "",
          timeOfDay: packet.world_state.time,
        },
      );
      expectPanel(packet);
      expectPortraits(packet);
      expect(error).not.toHaveBeenCalled();
    } finally {
      error.mockRestore();
    }
  },
);

test("a named companion without assets clears both URLs and keeps its identity", () => {
  resetStores();
  const packet = capture("caster");
  authStore.setState({ playerId: packet.character.player_id });
  const portraitUrl = "/api/assets/images/wire-player";
  packet.character.portrait_url = portraitUrl;
  replay(JSON.stringify(packet));
  expectPortraits(packet);
  expect(characterStore.getState().character?.portraitUrl).toBe(portraitUrl);
  packet.portraits.companion = null;
  packet.character.portrait_url = null;
  replay(JSON.stringify(packet));
  expectPortraits(packet, portraitUrl);
  expect(characterStore.getState().character?.portraitUrl).toBeNull();
});

test("the next recipient's init replaces panel and companion data across nullable fields", () => {
  resetStores();
  const caster = capture("caster");
  const wanderer = capture("wanderer");
  authStore.setState({ playerId: caster.character.player_id });
  replay(captures.caster);
  const previousLocation = sessionStore.getState().locationContext;
  authStore.setState({ playerId: wanderer.character.player_id });
  replay(captures.wanderer);
  expect(wanderer.companion).toBeNull();
  expect(wanderer.location).toBeNull();
  expectPanel(wanderer);
  expectPortraits(wanderer, wanderer.character.portrait_url ?? caster.character.portrait_url);
  expect(sessionStore.getState().locationContext).toBe(previousLocation);
});

test("an admitted init for a foreign recipient leaves the local stores untouched", () => {
  resetStores();
  authStore.setState({ playerId: capture("caster").character.player_id });
  replay(captures.caster);
  const before = snapshotStores();
  const foreign = capture("wanderer");
  // The inventory still matches auth, so only the character recipient filter can refuse it.
  foreign.player_id = capture("caster").character.player_id;
  replay(JSON.stringify(foreign));
  expectUnchanged(before);
});

test("hydrates completed stages, target locations, and visited and connected map nodes", () => {
  resetStores();
  const packet = capture("caster");
  const location = packet.location!;
  const quest = packet.quests[0];
  quest.current_stage = 1;
  quest.hints = ["Listen at the gate."];
  const { completion_conditions, on_complete } = quest.stages[0];
  const stageRules = { completion_conditions, on_complete };
  quest.stages = [
    {
      ...stageRules,
      id: "watch",
      name: "First watch",
      objective: "Listen at the gate.",
      target_location_id: location.id,
    },
    { ...stageRules, id: "next", name: "Next watch", objective: "Return to the gate." },
  ];
  location.exits = { east: { destination: "exit-stub" }, west: { destination: "" } };
  packet.map_progress = [
    { location_id: "first", connections: ["second", location.id] },
    { location_id: "second", connections: ["progress-stub"] },
  ];
  replay(JSON.stringify(packet));
  const panel = panelStore.getState();
  expect(panel.quests[0]).toEqual({
    questId: quest.quest_id,
    questName: quest.quest_name,
    status: "active",
    currentStage: 1,
    hints: ["Listen at the gate."],
    stages: [
      {
        id: "watch",
        name: "First watch",
        objective: "Listen at the gate.",
        completed: true,
        targetLocationId: location.id,
      },
      { id: "next", name: "Next watch", objective: "Return to the gate.", completed: false },
    ],
  });
  expect(panel.mapProgress).toEqual([
    { locationId: "first", visited: true, connections: ["second", location.id] },
    { locationId: "second", visited: true, connections: ["progress-stub"] },
    { locationId: location.id, visited: true, connections: ["exit-stub"] },
    { locationId: "progress-stub", visited: false, connections: [] },
    { locationId: "exit-stub", visited: false, connections: [] },
  ]);
});

test("replaces the quay's night projection with its morning conditions", () => {
  resetStores();
  authStore.setState({ playerId: capture("caster").character.player_id });
  replay(captures.night);
  expect(sessionStore.getState().locationContext).toMatchObject({
    timeOfDay: "night",
    atmosphere: "windswept and still",
    ambientSounds: "wind_ruins",
  });
  replay(captures.caster);
  expect(sessionStore.getState().locationContext).toMatchObject({
    timeOfDay: "morning",
    atmosphere: "windworn",
    ambientSounds: "harbor_quiet",
  });
});

const sessionSchema = "wire/events/session.schema.json#/$defs/sessionInit";

const invalidPeriod = { ...capture("caster"), world_state: { time: "invalid-period" } };
const sessionPeriodRefusals = runPython("wire_event_refusals", JSON.stringify([invalidPeriod])) as {
  direct: { error: string | null; room: number; bus: number }[];
};

test("the publisher refuses an invalid session period before delivery", () => {
  expect(sessionPeriodRefusals.direct[0].error).toMatch(
    /^wire\/events\/session\.schema\.json#\/\$defs\/sessionInit: \/world_state\/time:/,
  );
  expect(sessionPeriodRefusals.direct[0]).toMatchObject({ room: 0, bus: 0 });
});

test("receipt refuses an invalid session period before replacing the projection", () => {
  resetStores();
  authStore.setState({ playerId: capture("caster").character.player_id });
  replay(captures.caster);
  expectReceiptRefusal(
    "session_init",
    JSON.stringify(invalidPeriod),
    `${sessionSchema}: /world_state/time: must be equal to one of the allowed values`,
  );
});

test.each([
  [
    "class",
    (packet: SessionInit) => {
      Reflect.deleteProperty(packet.character, "class");
    },
    "/character: must have required property 'class'",
  ],
  [
    "quest stage name",
    (packet: SessionInit) => {
      Reflect.deleteProperty(packet.quests[0].stages[0], "name");
    },
    "/quests/0/stages/0: must have required property 'name'",
  ],
] as const)("refuses missing %s before hydrating stores", (_label, mutate, diagnostic) => {
  resetStores();
  replay(captures.caster);
  const packet = capture("caster");
  mutate(packet);
  expectReceiptRefusal("session_init", JSON.stringify(packet), `${sessionSchema}: ${diagnostic}`);
});

test.each([
  ["missing tier", "spell_tier", undefined, ": must have required property 'spell_tier'"],
  [
    "unknown tier",
    "spell_tier",
    "mythic",
    "/spell_tier: must be equal to one of the allowed values",
  ],
  ["numeric id", "spell_id", 7, "/spell_id: must be string"],
  ["null name", "name", null, "/name: must be string"],
  ["text Focus cost", "focus_cost", "x", "/focus_cost: must be integer"],
  ["text preparation flag", "is_prepared", "yes", "/is_prepared: must be boolean"],
] as const)(
  "refuses a spell with %s before hydrating stores",
  (_label, field, value, diagnostic) => {
    resetStores();
    replay(captures.caster);
    const packet = capture("caster");
    Object.assign(packet.spells.core[0], { [field]: value });
    expectReceiptRefusal(
      "session_init",
      JSON.stringify(packet),
      `${sessionSchema}: /spells/core/0${diagnostic}`,
    );
  },
);

test.each(["location", "exit"] as const)(
  "refuses an authored gate on a session-init %s",
  (site) => {
    resetStores();
    const packet = capture("caster");
    const location = packet.location;
    if (!location) throw new Error("Expected the fixture's current location");
    authStore.setState({ playerId: packet.character.player_id });
    replay(captures.caster);
    const [direction, exit] = Object.entries(location.exits)[0];
    Object.assign(site === "location" ? location : exit, {
      requires: { level_at_least: 3 },
      blocked_hint: "The watch bars the road.",
      open_hint: "The watch lifts the bar.",
    });
    const suffix = site === "location" ? "" : `/exits/${direction}`;
    expectReceiptRefusal(
      "session_init",
      JSON.stringify(packet),
      `${sessionSchema}: /location${suffix}/requires: boolean schema is false`,
    );
  },
);
