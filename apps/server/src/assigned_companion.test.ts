import { test, expect, describe, beforeEach, mock } from "bun:test";
import { dbMockFactory, setQueryStubs, resetMockDb } from "./activities-test-mock.ts";

void mock.module("./db.ts", dbMockFactory);

const { resolveAssignedCompanion } = await import("./assigned_companion.ts");

beforeEach(resetMockDb);

describe("resolveAssignedCompanion", () => {
  test("an unknown player row is a 400", async () => {
    setQueryStubs([]);

    const result = await resolveAssignedCompanion("player_ghost");
    expect(result).toMatchObject({ ok: false, status: 400 });
  });
});
