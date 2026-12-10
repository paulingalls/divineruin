import { test, expect, describe, beforeEach, mock } from "bun:test";
import { dbMockFactory, setQueryStubs, resetMockDb, makeRequest } from "./activities-test-mock.ts";

void mock.module("./db.ts", dbMockFactory);

const { handleCreateActivity } = await import("./activity_create.ts");

const { setupDangerLevelFixture } = await import("./test-fixtures/danger-levels.ts");
const { setupErrandTemplatesFixture } = await import("./test-fixtures/errand-templates.ts");

// Stub fragments are matched by SQL substring, order-independent; only row-returning
// queries need one. Errand dispatch derives the ASSIGNED companion from the player's class
// via the companions catalog (`data->'complements'`): warrior -> Lira, beastcaller -> Sable.
const playerWarrior = {
  match: "FROM players",
  result: [{ location_id: "millhaven", class: "warrior", flags: { companion_met: true } }],
};
const playerBeastcaller = {
  match: "FROM players",
  result: [{ location_id: "millhaven", class: "beastcaller", flags: { companion_met: true } }],
};
const companionLira = { match: "FROM companions", result: [{ id: "companion_lira" }] };
const companionSable = { match: "FROM companions", result: [{ id: "companion_sable" }] };
const slotClaim = { match: "claim_activity_slot", result: [{ slot: "companion" }] };

beforeEach(() => {
  resetMockDb();
  setupDangerLevelFixture();
  setupErrandTemplatesFixture();
});

describe("handleCreateActivity — companion errands", () => {
  test("creates companion errand", async () => {
    setQueryStubs([playerWarrior, companionLira, slotClaim]);

    const req = makeRequest("POST", "/api/activities", {
      type: "companion_errand",
      parameters: { errand_type: "scout", destination: "millhaven" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(200);
    const body = (await res.json()) as { activity_id: string; status: string };
    expect(body.status).toBe("in_progress");
  });

  test("rejects errand without errand_type", async () => {
    const req = makeRequest("POST", "/api/activities", {
      type: "companion_errand",
      parameters: { destination: "millhaven" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("errand_type");
  });

  test("rejects errand with invalid destination", async () => {
    const req = makeRequest("POST", "/api/activities", {
      type: "companion_errand",
      parameters: { errand_type: "scout", destination: "narnia" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("Invalid destination");
  });

  test("rejects a social errand for a Sable-assigned player", async () => {
    setQueryStubs([playerBeastcaller, companionSable, slotClaim]);
    const req = makeRequest("POST", "/api/activities", {
      type: "companion_errand",
      parameters: { errand_type: "social", destination: "millhaven_inn" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("companion_sable");
  });

  test("a caller naming Kael cannot smuggle a Sable player past the social block", async () => {
    setQueryStubs([playerBeastcaller, companionSable, slotClaim]);
    const req = makeRequest("POST", "/api/activities", {
      type: "companion_errand",
      parameters: {
        errand_type: "social",
        destination: "millhaven_inn",
        companion_id: "companion_kael",
      },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("assigned companion is companion_sable");
  });

  test("rejects an errand for a player with no class", async () => {
    setQueryStubs([
      { match: "FROM players", result: [{ location_id: "millhaven", class: null }] },
      slotClaim,
    ]);
    const req = makeRequest("POST", "/api/activities", {
      type: "companion_errand",
      parameters: { errand_type: "scout", destination: "millhaven" },
    });
    const res = await handleCreateActivity(req, "player_1");
    expect(res.status).toBe(400);
    const body = (await res.json()) as { error: string };
    expect(body.error).toContain("no class");
  });
});
