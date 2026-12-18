import { afterEach, beforeEach, expect, test } from "bun:test";
import { sql } from "./db.ts";
import { request } from "./session-room-process.fixture.ts";
import { handleRequest } from "./index.ts";

const player = () => crypto.randomUUID();
const owner = player();
const other = player();
const recap = {
  summary: "Bells rang.",
  key_events: ["Rang a bell"],
  decisions: [],
  locations_visited: ["Bell tower"],
  xp_earned: 12,
  items_found: ["a key"],
  quest_progress: ["found the door"],
  duration: 120,
  next_hooks: ["open the door"],
  story_moments: [{ moment_key: "bell", description: "A bell rang.", image_url: null }],
};

const outcomeKey = (id: string) => `session_outcome:${id}`;
const getRecap = (id: string, query = "") => request(id, `recap${query}`, {});
const seedOutcome = (id: string, state: string) =>
  Bun.redis.set(outcomeKey(id), JSON.stringify({ session_id: "original", state }), "EX", 60);
const seedRecap = (
  id: string,
  sessionId = "original",
  created = "2026-01-01",
  xp: number | string = recap.xp_earned,
) =>
  sql`INSERT INTO session_summaries (player_id, session_id, data, created_at)
      VALUES (${id}, ${sessionId}, ${JSON.stringify({ ...recap, xp_earned: xp, player_id: id })}, ${created})`;

beforeEach(async () => {
  await sql`INSERT INTO players (player_id, data) VALUES (${owner}, '{}'), (${other}, '{}')`;
});

afterEach(async () => {
  await Bun.redis.del(outcomeKey(owner), outcomeKey(other));
  await sql`DELETE FROM session_summaries WHERE player_id IN (${owner}, ${other})`;
  await sql`DELETE FROM players WHERE player_id IN (${owner}, ${other})`;
});

test("returns the authenticated player's saved recap", async () => {
  await seedRecap(owner);
  await seedOutcome(owner, "saved");
  expect(await getRecap(owner)).toEqual({
    status: 200,
    body: { ...recap, player_id: owner, session_id: "original" },
  });
  expect((await getRecap(other, `?player_id=${owner}&session_id=original`)).status).toBe(404);
  await seedOutcome(other, "saved");
  expect((await getRecap(other)).status).toBe(404);
  await Bun.redis.del(outcomeKey(other));
  await seedRecap(other);
  expect((await getRecap(other, `?player_id=${owner}`)).status).toBe(404);
});

test("refuses an invalid outcome state with the outcome schema diagnostic", async () => {
  await seedOutcome(owner, "done");
  return expect(getRecap(owner)).rejects.toThrow(
    `valkey/session_keys.schema.json: ${owner}: /state:`,
  );
});

test("refuses malformed stored XP with the recap schema diagnostic", async () => {
  await seedRecap(owner, "original", "2026-01-01", "12");
  await seedOutcome(owner, "saved");
  return expect(getRecap(owner)).rejects.toThrow(
    `wire/session_summary.schema.json: ${owner}: /xp_earned: must be integer`,
  );
});

test.each([undefined, "Bearer invalid"])("requires authentication (%s)", async (authorization) => {
  const response = await handleRequest(
    new Request("http://localhost/api/session/recap", {
      headers: authorization ? { Authorization: authorization } : {},
    }),
    player(),
  );
  expect(response.status).toBe(401);
});

test.each([
  ["live", 202],
  ["failed", 404],
  [undefined, 404],
] as const)("a matching row with outcome %s returns %d", async (state, status) => {
  await seedRecap(owner);
  if (state) await seedOutcome(owner, state);
  expect((await getRecap(owner)).status).toBe(status);
});

test("an older matching row cannot answer once a newer summary exists", async () => {
  await seedOutcome(owner, "saved");
  await seedRecap(owner);
  await seedRecap(owner, "newer", "2026-01-02");
  expect((await getRecap(owner)).status).toBe(404);
});
