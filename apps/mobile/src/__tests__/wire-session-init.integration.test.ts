import type { SessionInit } from "@divineruin/shared/wire/game_event";
import { afterEach, beforeEach, expect, jest, spyOn, test } from "bun:test";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { sessionStore } from "@/stores/session-store";
import {
  expectReceiptRefusal,
  expectUnchanged,
  replay,
  runPython,
  snapshotStores,
} from "./wire-replay";
import { resetStores } from "./use-game-events.helpers";

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

const captures = runPython("wire_session_init_packets") as Record<string, string>;

function capture(name: string): SessionInit {
  return JSON.parse(captures[name]) as SessionInit;
}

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
  expect(panel.inventory).toEqual(
    packet.inventory.map((item) => ({
      id: item.id,
      name: item.name,
      type: item.type,
      rarity: item.rarity ?? "common",
      description: item.description ?? "",
      weight: item.weight ?? 0,
      effects: item.effects ?? [],
      lore: item.lore ?? "",
      value_base: item.value_base ?? 0,
      quantity: item.slot_info.quantity ?? 1,
      equipped: item.slot_info.equipped ?? false,
      tainted: item.tainted,
      stolen_from: item.stolen_from,
      ...(item.image_url === undefined ? {} : { imageUrl: item.image_url }),
    })),
  );
  expect(panel.quests).toEqual(
    packet.quests.map((quest) => ({
      questId: quest.quest_id,
      questName: quest.quest_name,
      currentStage: quest.current_stage,
      hints: quest.hints,
      status: "active",
      stages: quest.stages.map((stage, index) => ({
        id: stage.id,
        name: stage.name,
        objective: stage.objective,
        completed: index < quest.current_stage,
        ...(stage.target_location_id === undefined
          ? {}
          : { targetLocationId: stage.target_location_id }),
      })),
    })),
  );
  expect(panel.mapLocations).toEqual(
    new Map(packet.map_locations.map(({ location_id, ...position }) => [location_id, position])),
  );
  const visited = new Map(packet.map_progress.map((row) => [row.location_id, row.connections]));
  if (packet.location && !visited.has(packet.location.id)) {
    visited.set(
      packet.location.id,
      Object.values(packet.location.exits)
        .map((exit) => exit.destination)
        .filter(Boolean),
    );
  }
  const connected = new Set([...visited.values()].flat());
  expect(panel.mapProgress).toHaveLength(new Set([...visited.keys(), ...connected]).size);
  for (const [locationId, connections] of visited) {
    expect(panel.mapProgress).toContainEqual({ locationId, visited: true, connections });
  }
  for (const locationId of connected) {
    if (!visited.has(locationId)) {
      expect(panel.mapProgress).toContainEqual({ locationId, visited: false, connections: [] });
    }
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
        locationName: character.location_name,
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
  quest.stages.push({ ...quest.stages[0], id: "next", name: "Next watch" });
  quest.stages[0].target_location_id = location.id;
  location.exits = { east: { destination: "exit-stub" }, west: { destination: "" } };
  packet.map_progress = [
    { location_id: "first", connections: ["second", location.id] },
    { location_id: "second", connections: ["progress-stub"] },
  ];
  replay(JSON.stringify(packet));
  expectPanel(packet);
});

const sessionSchema = "wire/events/session.schema.json#/$defs/sessionInit";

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
