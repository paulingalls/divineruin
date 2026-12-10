import { mediaDir } from "./media-dir.ts";
import { test, expect, describe, beforeEach, mock } from "bun:test";
import { dbMockFactory, setQueryStubs, resetMockDb, makeRequest } from "./activities-test-mock.ts";

void mock.module("./db.ts", dbMockFactory);

const { handleListActivities, handleGetActivity, handleActivityDecision, handleAudioFile } =
  await import("./activities.ts");

beforeEach(() => {
  resetMockDb();
});

describe("handleListActivities", () => {
  test("returns empty list", async () => {
    const req = makeRequest("GET", "/api/activities");
    const res = await handleListActivities(req, "player_1");
    expect(res.status).toBe(200);
    const body = (await res.json()) as { activities: unknown[] };
    expect(body.activities).toEqual([]);
  });
});

describe("handleGetActivity", () => {
  test("returns 404 for non-existent", async () => {
    const req = makeRequest("GET", "/api/activities/nonexistent");
    const res = await handleGetActivity(req, "player_1", "nonexistent");
    expect(res.status).toBe(404);
  });

  test("returns 404 for wrong owner", async () => {
    setQueryStubs([
      {
        match: "FROM async_activities",
        result: [{ id: "act_1", player_id: "player_2", data: { status: "in_progress" } }],
      },
    ]);

    const req = makeRequest("GET", "/api/activities/act_1");
    const res = await handleGetActivity(req, "player_1", "act_1");
    expect(res.status).toBe(404);
  });
});

describe("handleActivityDecision", () => {
  test("rejects missing decision_id", async () => {
    const req = makeRequest("POST", "/api/activities/act_1/decide", {});
    const res = await handleActivityDecision(req, "player_1", "act_1");
    expect(res.status).toBe(400);
  });

  test("rejects decision on non-existent activity", async () => {
    const req = makeRequest("POST", "/api/activities/act_1/decide", { decision_id: "keep" });
    const res = await handleActivityDecision(req, "player_1", "act_1");
    expect(res.status).toBe(404);
  });
});

describe("handleAudioFile", () => {
  test("rejects invalid filename with path traversal", async () => {
    const res = await handleAudioFile("../../../etc/passwd");
    expect(res.status).toBe(400);
  });

  test("rejects encoded path traversal", async () => {
    const res = await handleAudioFile("..%2F..%2Fetc%2Fpasswd");
    expect(res.status).toBe(400);
  });

  test("returns 404 for nonexistent file", async () => {
    const res = await handleAudioFile("nonexistent_file.wav");
    expect(res.status).toBe(404);
  });

  test("serves existing wav file with wav content type", async () => {
    const audioDir = `${mediaDir()}/audio`;
    const testFile = `${audioDir}/test_audio_serve.wav`;
    await Bun.write(testFile, "fake-wav-data");
    try {
      const res = await handleAudioFile("test_audio_serve.wav");
      expect(res.headers.get("Content-Type")).toBe("audio/wav");
    } finally {
      const fs = await import("node:fs");
      try {
        fs.unlinkSync(testFile);
      } catch {
        /* cleanup best-effort */
      }
    }
  });
});
