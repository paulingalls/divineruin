import { receiveGameEvent } from "./use-game-events.receipt";
import { test, expect, beforeEach, spyOn } from "bun:test";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { authStore } from "@/stores/auth-store";
import { panelStore } from "@/stores/panel-store";
import { sessionStore } from "@/stores/session-store";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import wire from "../../../../packages/shared/fixtures/event_wire.json";
import favorEvents from "./fixtures/favor-neglect-event.json";
import { SAMPLE_CHARACTER, encode, resetStores } from "./use-game-events.helpers";

beforeEach(resetStores);

test("neglect event updates the local favor bar and overlay, but not a teammate's", () => {
  characterStore.getState().setCharacter({
    ...SAMPLE_CHARACTER,
    playerId: favorEvents.primary.player_id,
  });
  characterStore.getState().updateDivineFavor(12, 100);
  receiveGameEvent(favorEvents.primary);
  expect(characterStore.getState().divineFavorLevel).toBe(7);
  expect(characterStore.getState().divineFavorMax).toBe(100);
  expect(hudStore.getState().overlays).toHaveLength(1);
  expect(hudStore.getState().overlays[0].type).toBe("divine_favor");
  expect(hudStore.getState().overlays[0].payload.amount).toBe(-5);
  expect(hudStore.getState().overlays[0].payload.patronId).toBe("kaelen");

  hudStore.getState().dismissAllOverlays();
  receiveGameEvent(favorEvents.joiner);
  expect(characterStore.getState().divineFavorLevel).toBe(7);
  expect(hudStore.getState().overlays).toHaveLength(0);
});

test("location_changed updates session and character stores", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  const raw =
    process.env.NYTHERA_GATEWAY_EVENT ??
    JSON.stringify({
      type: "location_changed",
      new_location: "accord_market_square",
      location_name: "Market Square",
      atmosphere: "noisy, chaotic",
      region: "Accord",
      ambient_sounds: "market_bustle",
      time_of_day: "morning",
      tags: ["market"],
      connections: ["accord_guild_hall"],
    });
  const event = JSON.parse(raw) as Record<string, unknown>;
  expect(event.type).toBe("location_changed");
  expect(typeof event.new_location).toBe("string");
  expect(typeof event.location_name).toBe("string");
  handleGameEventMessage({
    payload: new TextEncoder().encode(raw),
    from: { isAgent: true },
  } as Parameters<typeof handleGameEventMessage>[0]);
  expect(sessionStore.getState().locationContext).toMatchObject({
    locationId: event.new_location,
    locationName: event.location_name,
    atmosphere: event.atmosphere,
    region: event.region,
    ambientSounds: event.ambient_sounds,
    tags: event.tags,
    timeOfDay: event.time_of_day,
  });
  const node = panelStore
    .getState()
    .mapProgress.find((node) => node.locationId === event.new_location);
  expect(node).toMatchObject({
    locationId: event.new_location,
    visited: true,
    connections: event.connections,
  });
  expect(characterStore.getState().character).toMatchObject({
    locationId: event.new_location,
    locationName: event.location_name,
  });
});

test("location_changed without location_name falls back to id", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  receiveGameEvent({
    type: "location_changed",
    new_location: "some_place",
  });
  const loc = sessionStore.getState().locationContext!;
  expect(loc.locationName).toBe("some_place");
});

test("location_changed without new_location is no-op", () => {
  receiveGameEvent({ type: "location_changed" });
  expect(sessionStore.getState().locationContext).toBeNull();
});

test("combat_started sets inCombat true and plays sfx", () => {
  receiveGameEvent({ type: "combat_started" });
  expect(sessionStore.getState().inCombat).toBe(true);
});

test("combat_ended sets inCombat false", () => {
  sessionStore.getState().setCombat(true);
  receiveGameEvent({ type: "combat_ended" });
  expect(sessionStore.getState().inCombat).toBe(false);
});

test("xp_awarded updates character store", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  receiveGameEvent({ type: "xp_awarded", new_xp: 600, new_level: 4 });
  const char = characterStore.getState().character!;
  expect(char.xp).toBe(600);
  expect(char.level).toBe(4);
});

test("xp_awarded with non-number fields is no-op", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  receiveGameEvent({ type: "xp_awarded", new_xp: "not a number", new_level: "bad" });
  expect(characterStore.getState().character!.xp).toBe(450);
});

test("hp_changed missing max leaves all HP unchanged", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    handleGameEventMessage({
      payload: encode({ type: "hp_changed", current: 10, temp_hp: 6 }),
      from: { isAgent: true },
    } as Parameters<typeof handleGameEventMessage>[0]);

    expect(characterStore.getState().character).toBe(SAMPLE_CHARACTER);
    expect(error).toHaveBeenCalledWith(
      "[game-events] Invalid hp_changed:",
      "wire/hp_changed.schema.json: /: must have required property 'max'",
    );
  } finally {
    error.mockRestore();
  }
});

test("hollow_corruption_changed updates session store corruptionLevel", () => {
  receiveGameEvent({ type: "hollow_corruption_changed", level: 2 });
  expect(sessionStore.getState().corruptionLevel).toBe(2);
});

test("hollow_corruption_changed only updates the local player's HUD", () => {
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  sessionStore.getState().setCorruptionLevel(1);
  receiveGameEvent({ type: "hollow_corruption_changed", player_id: "foreign-player", level: 3 });
  expect(sessionStore.getState().corruptionLevel).toBe(1);
  receiveGameEvent({
    type: "hollow_corruption_changed",
    player_id: SAMPLE_CHARACTER.playerId,
    level: 2,
  });
  expect(sessionStore.getState().corruptionLevel).toBe(2);
});

test("hollow_corruption_changed ignores non-number level", () => {
  sessionStore.getState().setCorruptionLevel(1);
  receiveGameEvent({ type: "hollow_corruption_changed", level: "high" });
  expect(sessionStore.getState().corruptionLevel).toBe(1);
});

test("hollow_corruption_changed clamps negative values to 0", () => {
  receiveGameEvent({ type: "hollow_corruption_changed", level: -5 });
  expect(sessionStore.getState().corruptionLevel).toBe(0);
});

test("hollow_corruption_changed clamps values above 3", () => {
  receiveGameEvent({ type: "hollow_corruption_changed", level: 99 });
  expect(sessionStore.getState().corruptionLevel).toBe(3);
});

test("hollow_corruption_changed floors float values", () => {
  receiveGameEvent({ type: "hollow_corruption_changed", level: 2.7 });
  expect(sessionStore.getState().corruptionLevel).toBe(2);
});

test.each(["moderate", "hard"] as const)(
  "combat_started with %s sets combatDifficulty in store",
  (difficulty) => {
    sessionStore.setState({ combatDifficulty: difficulty === "moderate" ? "hard" : "moderate" });
    receiveGameEvent({ type: "combat_started", difficulty });
    expect(sessionStore.getState().combatDifficulty).toBe(difficulty);
    expect(sessionStore.getState().inCombat).toBe(true);
  },
);

test("combat_started without difficulty keeps default", () => {
  receiveGameEvent({ type: "combat_started" });
  expect(sessionStore.getState().combatDifficulty).toBe("moderate");
  expect(sessionStore.getState().inCombat).toBe(true);
});

test("divine_favor_changed updates character store", () => {
  receiveGameEvent({
    type: "divine_favor_changed",
    new_level: 30,
    max: 100,
    amount: 5,
  });
  expect(characterStore.getState().divineFavorLevel).toBe(30);
  expect(characterStore.getState().divineFavorMax).toBe(100);
});

test("character identity routes patron updates before authentication resolves", () => {
  const initial = wire.events.patron_session_init;
  const local = initial.character.player_id;
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: local });
  receiveGameEvent(initial);
  receiveGameEvent(wire.patron_spent_snapshot);
  expect(panelStore.getState().patronSnapshot?.patron_revision).toBe(
    wire.patron_spent_snapshot.patron_revision,
  );
  const before = panelStore.getState();
  receiveGameEvent({
    ...wire.patron_spent_snapshot,
    patron_revision: wire.patron_spent_snapshot.patron_revision + 1,
    player_id: "someone_else",
  });
  expect(panelStore.getState()).toBe(before);
});

test("patron snapshots respect session recipients and the unbound projection", () => {
  const initial = wire.events.patron_session_init;
  const local = initial.character.player_id;
  authStore.setState({ playerId: local });
  receiveGameEvent(initial);
  const before = panelStore.getState();
  receiveGameEvent({ ...initial, character: { ...initial.character, player_id: "foreign" } });
  expect(panelStore.getState()).toBe(before);

  characterStore.setState({ character: null });
  authStore.setState({ playerId: null });
  const withoutLocalIdentity = panelStore.getState();
  receiveGameEvent(wire.patron_spent_snapshot);
  expect(panelStore.getState()).toBe(withoutLocalIdentity);

  authStore.setState({ playerId: local });
  receiveGameEvent({
    ...initial,
    patron_revision: initial.patron_revision + 1,
    character: { ...initial.character, divine_favor: { patron: "none", level: 0, max: 61 } },
    abilities: [],
  });
  expect(panelStore.getState().characterDetail).toMatchObject({
    divineFavor: { patron: "none", level: 0, max: 61 },
    abilities: [],
  });
});
