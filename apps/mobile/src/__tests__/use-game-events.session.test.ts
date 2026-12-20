import { sessionInitFixture, sessionLocation } from "./session-init-fixture";
import { receiveGameEvent } from "./use-game-events.receipt";
import { test, expect, beforeEach, spyOn } from "bun:test";
import { handleGameEvent } from "@/audio/game-event-handler";
import { sessionStore } from "@/stores/session-store";
import { characterStore } from "@/stores/character-store";
import { authStore } from "@/stores/auth-store";
import { hudStore } from "@/stores/hud-store";
import { resetStores } from "./use-game-events.helpers";

beforeEach(resetStores);

test("session_init populates character and session stores", () => {
  handleGameEvent(
    sessionInitFixture(
      {
        player_id: "player-1",
        name: "Kael",
        level: 3,
        xp: 450,
        location_id: "accord_guild_hall",
        location_name: "Guild Hall",
        hp: { current: 25, max: 30 },
      },
      {
        inventory_revision: "0",
        location: sessionLocation({
          id: "accord_guild_hall",
          name: "Guild Hall",
          atmosphere: "busy, purposeful",
          region: "Accord",
          tags: ["guild"],
          ambient_sounds: "guild_hall_bustle",
        }),
        quests: [],
        inventory: [],
      },
    ),
  );

  const char = characterStore.getState().character;
  expect(char).not.toBeNull();
  expect(char!.playerId).toBe("player-1");
  expect(char!.name).toBe("Kael");
  expect(char!.level).toBe(3);
  expect(char!.hpCurrent).toBe(25);
  expect(char!.hpMax).toBe(30);

  const loc = sessionStore.getState().locationContext;
  expect(loc).not.toBeNull();
  expect(loc!.locationId).toBe("accord_guild_hall");
  expect(loc!.locationName).toBe("Guild Hall");
  expect(loc!.atmosphere).toBe("busy, purposeful");
  expect(loc!.ambientSounds).toBe("guild_hall_bustle");
});

const guestSummary = {
  type: "session_end" as const,
  player_id: "guest",
  summary: "Guest leaves.",
  key_events: [],
  decisions: [],
  next_hooks: [],
  story_moments: [],
  xp_earned: 0,
  items_found: [],
  quest_progress: [],
  locations_visited: [],
  duration: 0,
};

test("session_end for another player leaves this player's session untouched", () => {
  handleGameEvent(
    sessionInitFixture(
      { player_id: "host", name: "Host" },
      {
        inventory_revision: "0",
        location: null,
        quests: [],
        inventory: [],
      },
    ),
  );
  sessionStore.getState().setPhase("active");
  hudStore.getState().setResonanceState("flickering");
  const before = sessionStore.getState();
  const character = characterStore.getState().character;
  const hud = hudStore.getState();
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    handleGameEvent(guestSummary);
    expect(error).not.toHaveBeenCalled();
  } finally {
    error.mockRestore();
  }
  expect(sessionStore.getState().phase).toBe(before.phase);
  expect(sessionStore.getState().sessionSummary).toBe(before.sessionSummary);
  expect(characterStore.getState().character).toBe(character);
  expect(hudStore.getState()).toBe(hud);
});

test("another member's room-wide init cannot replace the authenticated recipient", () => {
  authStore.setState({ playerId: "guest" });
  handleGameEvent(sessionInitFixture({ player_id: "host", name: "Host" }));
  expect(characterStore.getState().character).toBeNull();
  handleGameEvent(sessionInitFixture({ player_id: "guest", name: "Guest" }));
  expect(characterStore.getState().character?.playerId).toBe("guest");
  handleGameEvent(sessionInitFixture({ player_id: "host", name: "Host" }));
  handleGameEvent({ ...guestSummary, player_id: "host", summary: "Host leaves." });
  expect(characterStore.getState().character?.playerId).toBe("guest");
  expect(sessionStore.getState().phase).not.toBe("summary");
  authStore.setState({ playerId: null });
});

test("session_end for the local player shows their summary", () => {
  handleGameEvent(
    sessionInitFixture(
      { player_id: "guest", name: "Guest" },
      {
        inventory_revision: "0",
        location: null,
        quests: [],
        inventory: [],
      },
    ),
  );
  sessionStore.getState().setPhase("active");
  handleGameEvent(guestSummary);
  expect(sessionStore.getState().phase).toBe("summary");
  expect(sessionStore.getState().sessionSummary?.summary).toBe("Guest leaves.");
});

test("failed guest departure restores the local active session", () => {
  handleGameEvent(
    sessionInitFixture(
      { player_id: "guest", name: "Guest" },
      {
        inventory_revision: "0",
        location: null,
        quests: [],
        inventory: [],
      },
    ),
  );
  sessionStore.getState().setPhase("active");
  handleGameEvent(guestSummary);
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    handleGameEvent({ type: "session_end", player_id: "guest", cancelled: true });
    expect(error).not.toHaveBeenCalled();
  } finally {
    error.mockRestore();
  }
  expect(sessionStore.getState().phase).toBe("active");
  expect(sessionStore.getState().sessionSummary).toBeNull();
});

test("a quiet session accepts zero metrics and empty lists", () => {
  sessionStore.getState().setPhase("active");
  handleGameEvent({
    type: "session_end",
    summary: "A quiet session.",
    key_events: [],
    decisions: [],
    locations_visited: [],
    story_moments: [],
    xp_earned: 0,
    items_found: [],
    quest_progress: [],
    duration: 0,
    next_hooks: [],
  });

  const s = sessionStore.getState().sessionSummary;
  expect(s).not.toBeNull();
  expect(s!.storyMoments).toEqual([]);
});

const SUMMARY_EVENT = {
  type: "session_end",
  summary: "You cleared the mill.",
  key_events: [],
  decisions: [],
  locations_visited: [],
  story_moments: [],
  xp_earned: 100,
  items_found: [],
  quest_progress: [],
  duration: 900,
  next_hooks: [],
};

/** A session with two fights. `endPerFight` reproduces the defect: before story-025 the
 *  agent's on_exit published session_end on the handoff INTO each fight. */
function twoFights(opts: { endPerFight: boolean }): object[] {
  const fight = [
    {
      type: "combat_started",
      combat_id: "fight",
      encounter_id: "test",
      difficulty: "moderate",
      initiative_order: [],
    },
    ...(opts.endPerFight ? [SUMMARY_EVENT] : []),
    { type: "combat_ended", combat_id: "fight", outcome: "victory", xp_total: 0 },
  ];
  return [sessionInitFixture(), ...fight, ...fight, SUMMARY_EVENT];
}

/** The phase after each event in turn — so a "summary" that arrives EARLY is visible as a
 *  position, not just as a value. A change-only log cannot see it: a second setPhase("summary")
 *  changes nothing. */
function phaseAfterEach(events: object[]): string[] {
  return events.map((event) => {
    receiveGameEvent(event);
    return sessionStore.getState().phase;
  });
}

test("two fights reach the summary phase exactly once, at the end", () => {
  sessionStore.getState().setPhase("active");

  const phases = phaseAfterEach(twoFights({ endPerFight: false }));

  expect(phases.filter((p) => p === "summary")).toHaveLength(1);
  expect(phases[phases.length - 1]).toBe("summary");
});

test("a session_end per fight strands the player on the summary screen from fight one", () => {
  // The injection for the guard above, kept as documentation: the client has no defence
  // against a mid-session session_end, and session.tsx:109-113 then navigates off the live
  // session screen for good. The fix is and must stay upstream, in apps/agent/session_end.py.
  sessionStore.getState().setPhase("active");

  const phases = phaseAfterEach(twoFights({ endPerFight: true }));

  expect(phases.indexOf("summary")).toBe(2); // the FIRST combat_started's session_end
  expect(phases.filter((p) => p === "summary").length).toBeGreaterThan(1);
});
