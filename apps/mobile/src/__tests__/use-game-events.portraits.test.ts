import { sessionInitFixture, sessionLocation } from "./session-init-fixture";
import { test, expect, beforeEach } from "bun:test";
import { handleGameEvent } from "@/audio/game-event-handler";
import { characterStore } from "@/stores/character-store";
import { portraitStore } from "@/stores/portrait-store";
import { SAMPLE_CHARACTER, resetStores } from "./use-game-events.helpers";

beforeEach(resetStores);

test("session_init populates portrait store from portraits field", () => {
  handleGameEvent(
    sessionInitFixture(
      {
        player_id: "p1",
        name: "Test",
        class: "warrior",
        level: 1,
        xp: 0,
        location_id: "loc1",
        hp: { current: 10, max: 10 },
        portrait_url: "/api/assets/images/img_player",
      },
      {
        location: sessionLocation({ id: "loc1", name: "Town" }),
        portraits: {
          companion: {
            primary: "/api/assets/images/img_comp1",
            alert: "/api/assets/images/img_comp2",
          },
          npcs: {
            GUILDMASTER_TORIN: {
              name: "Guildmaster Torin",
              url: "/api/assets/images/img_torin",
            },
          },
        },
      },
    ),
  );

  const ps = portraitStore.getState();
  expect(ps.companionPrimaryUrl).toBe("/api/assets/images/img_comp1");
  expect(ps.companionAlertUrl).toBe("/api/assets/images/img_comp2");
  expect(ps.npcPortraitMap.GUILDMASTER_TORIN).toEqual({
    name: "Guildmaster Torin",
    url: "/api/assets/images/img_torin",
  });

  const cs = characterStore.getState();
  expect(cs.character?.portraitUrl).toBe("/api/assets/images/img_player");
});

test("transcript_entry with an NPC voice tag shows the authored portrait", () => {
  portraitStore.getState().setNpcPortraitMap({
    GUILDMASTER_TORIN: {
      name: "Guildmaster Torin",
      url: "/api/assets/images/img_torin",
    },
  });

  handleGameEvent({
    type: "transcript_entry",
    player_id: null,
    emotion: null,
    timestamp: 1,
    speaker: "npc",
    character: "GUILDMASTER_TORIN",
    text: "Welcome, traveler.",
  });

  expect(portraitStore.getState().activeNpc).toEqual({
    name: "Guildmaster Torin",
    url: "/api/assets/images/img_torin",
  });
});

test("a faceless NPC clears the previous NPC portrait", () => {
  portraitStore.getState().setNpcPortraitMap({
    GUILDMASTER_TORIN: {
      name: "Guildmaster Torin",
      url: "/api/assets/images/img_torin",
    },
  });

  handleGameEvent({
    type: "transcript_entry",
    player_id: null,
    emotion: null,
    timestamp: 1,
    speaker: "npc",
    character: "GUILDMASTER_TORIN",
    text: "Welcome, traveler.",
  });
  handleGameEvent({
    type: "transcript_entry",
    player_id: null,
    emotion: null,
    timestamp: 1,
    speaker: "npc",
    character: "DRATHIAN_HESSA",
    text: "Hold the line.",
  });

  expect(portraitStore.getState().activeNpc).toBeNull();
});

test("transcript_entry with dm speaker clears NPC portrait", () => {
  portraitStore.getState().setActiveNpc("Torin", "/api/assets/images/img_torin");

  handleGameEvent({
    type: "transcript_entry",
    player_id: null,
    character: null,
    emotion: null,
    timestamp: 1,
    speaker: "dm",
    text: "The guildmaster nods.",
  });

  expect(portraitStore.getState().activeNpc).toBeNull();
});

// --- Companion portrait keys on the voice tag the parser actually emits ---
//
// transcript_entry.character always carries the UPPERCASE voice tag: the value comes from
// dialogue_parser.TAG_PATTERN (`\[([A-Z_]+),\s*([a-z]+)\]:\s*"`) via base_agent's
// buffered_character and transcript._publish. Matching it against a display name ("Kael") was
// false for every player including Kael's — the companion portrait was dead code, not
// Kael-specific code. So the pin's input must be built in the emitted format or it goes green
// while production stays broken.

test("companion speech shows the portrait, keyed on the emitted voice tag", () => {
  portraitStore
    .getState()
    .setCompanionPortraits("/api/assets/images/p.png", "/api/assets/images/a.png");
  portraitStore.getState().setCompanionIdentity("Lira", "COMPANION_LIRA");

  handleGameEvent({
    type: "transcript_entry",
    player_id: null,
    emotion: null,
    timestamp: 1,
    speaker: "npc",
    character: "COMPANION_LIRA",
    text: "The road bends ahead.",
  });

  expect(portraitStore.getState().companionVisible).toBe(true);
});

test("a different companion's tag does not show this player's companion", () => {
  portraitStore
    .getState()
    .setCompanionPortraits("/api/assets/images/p.png", "/api/assets/images/a.png");
  portraitStore.getState().setCompanionIdentity("Lira", "COMPANION_LIRA");

  handleGameEvent({
    type: "transcript_entry",
    player_id: null,
    emotion: null,
    timestamp: 1,
    speaker: "npc",
    character: "COMPANION_KAEL",
    text: "Not your companion.",
  });

  expect(portraitStore.getState().companionVisible).toBe(false);
});

test("a display name does not show the companion — that was the dead gate", () => {
  portraitStore
    .getState()
    .setCompanionPortraits("/api/assets/images/p.png", "/api/assets/images/a.png");
  portraitStore.getState().setCompanionIdentity("Kael", "COMPANION_KAEL");

  handleGameEvent({
    type: "transcript_entry",
    player_id: null,
    emotion: null,
    timestamp: 1,
    speaker: "npc",
    character: "Kael",
    text: "A name the parser never emits.",
  });

  expect(portraitStore.getState().companionVisible).toBe(false);
});

test("player_portrait_ready rejects URLs without /api/assets/ prefix", () => {
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER });

  handleGameEvent({
    type: "player_portrait_ready",
    url: "https://evil.com/image.png",
  });

  expect(characterStore.getState().character?.portraitUrl).toBeNull();
});

test("player_portrait_ready rejects URLs with path traversal", () => {
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER });

  handleGameEvent({
    type: "player_portrait_ready",
    url: "/api/assets/../../../etc/passwd",
  });

  expect(characterStore.getState().character?.portraitUrl).toBeNull();
});
