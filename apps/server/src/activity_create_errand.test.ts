import { test, expect, describe, beforeEach, mock } from "bun:test";
import { dbMockFactory, setQueryStubs, resetMockDb, makeRequest } from "./activities-test-mock.ts";

void mock.module("./db.ts", dbMockFactory);

const { handleCreateActivity } = await import("./activity_create.ts");

const playerBeastcaller = {
  match: "FROM players",
  result: [{ location_id: "millhaven", class: "beastcaller", flags: { companion_met: true } }],
};
const companionSable = { match: "FROM companions", result: [{ id: "companion_sable" }] };

beforeEach(resetMockDb);

describe("handleCreateActivity — companion errands", () => {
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

  test("a caller naming Kael cannot smuggle a Sable player past the social block", async () => {
    setQueryStubs([playerBeastcaller, companionSable]);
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
    setQueryStubs([{ match: "FROM players", result: [{ location_id: "millhaven", class: null }] }]);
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
