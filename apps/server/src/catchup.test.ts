import { test, expect, describe, mock, beforeEach } from "bun:test";

let mockQueryResults: (unknown[] | Error)[] = [];
let queryCallIndex = 0;

function mockTaggedTemplate(_strings: TemplateStringsArray, ..._values: unknown[]) {
  const result = mockQueryResults[queryCallIndex] ?? [];
  queryCallIndex++;
  // An Error entry lets a test simulate a query rejecting (e.g. the un-.catch'd
  // activities query timing out) rather than resolving with rows.
  if (result instanceof Error) return Promise.reject(result);
  return Promise.resolve(result);
}

void mock.module("./db.ts", () => {
  const mockSql = Object.assign(mockTaggedTemplate, {
    close: () => Promise.resolve(),
  });
  return { sql: mockSql };
});

const { handleGetCatchUpFeed } = await import("./catchup.ts");

function makeRequest(method: string, path: string): Request {
  return new Request(`http://localhost${path}`, { method });
}

// The first four queries run before the player read (#5). Idle chatter uses slot #6.
function withCompanion(
  four: (unknown[] | Error)[],
  archetype: string,
  companionId: string,
): (unknown[] | Error)[] {
  return [...four, [{ class: archetype, companion: JSON.stringify({ assigned_id: companionId }) }]];
}

beforeEach(() => {
  mockQueryResults = [];
  queryCallIndex = 0;
});

describe("handleGetCatchUpFeed", () => {
  test("omits the idle line when the companion cannot be resolved", async () => {
    mockQueryResults = [[], [], [], [], [{ class: null }]];

    const res = await handleGetCatchUpFeed(makeRequest("GET", "/api/catchup"), "player_1");
    expect(res.status).toBe(200);
    const body = (await res.json()) as { items: { type: string }[] };
    expect(body.items.map((i) => i.type)).not.toContain("companion_idle");
  });

  test("a rejected companion query drops the idle line, it does not 500 the feed", async () => {
    mockQueryResults = [[], [], [], [], new Error("ERR_POSTGRES_IDLE_TIMEOUT")];

    const res = await handleGetCatchUpFeed(makeRequest("GET", "/api/catchup"), "player_1");
    expect(res.status).toBe(200);
    const body = (await res.json()) as { items: { type: string }[] };
    expect(body.items.map((i) => i.type)).not.toContain("companion_idle");
  });
  test("a rejected chatter read preserves world news and omits idle chatter", async () => {
    mockQueryResults = [
      ...withCompanion(
        [[], [{ id: "quay_news", data: { summary: "The tide is rising." } }], [], []],
        "mage",
        "fixture_rook",
      ),
      new Error("ERR_POSTGRES_CHATTER_TIMEOUT"),
    ];

    const res = await handleGetCatchUpFeed(makeRequest("GET", "/api/catchup"), "player_1");
    expect(res.status).toBe(200);
    const body = (await res.json()) as { items: { id: string; type: string; summary: string }[] };
    expect(body.items).toHaveLength(1);
    expect(body.items[0]).toMatchObject({
      id: "quay_news",
      type: "world_news",
      summary: "The tide is rising.",
    });
  });

  test("god whispers appear in feed with top priority", async () => {
    mockQueryResults = withCompanion(
      [
        [], // activities
        [], // world_news
        [
          {
            id: "whisper_abc123",
            data: {
              deity_id: "kaelen",
              narration_text: "Your blade speaks louder than your words.",
              audio_url: "/api/audio/whisper_test.mp3",
              status: "pending",
            },
          },
        ], // god_whispers
        [], // training_activities
      ],
      "mage",
      "fixture_rook",
    );

    const req = makeRequest("GET", "/api/catchup");
    const res = await handleGetCatchUpFeed(req, "player_1");
    expect(res.status).toBe(200);
    const body = (await res.json()) as {
      items: { id: string; type: string; title: string; hasAudio: boolean }[];
    };
    expect(body.items[0]!.type).toBe("god_whisper");
    expect(body.items[0]!.title).toContain("Kaelen");
    expect(body.items[0]!.hasAudio).toBe(true);
  });

  test("god whisper suppresses companion idle", async () => {
    mockQueryResults = [
      ...withCompanion(
        [
          [], // activities
          [], // world_news
          [
            {
              id: "whisper_abc",
              data: {
                deity_id: "orenthel",
                narration_text: "Light endures.",
                status: "pending",
              },
            },
          ], // god_whispers
          [], // training_activities
        ],
        "mage",
        "fixture_rook",
      ),
      [{ companion_lines: ["Rook coils rope."], ambient_lines: ["A mooring rope creaks."] }],
    ];

    const req = makeRequest("GET", "/api/catchup");
    const res = await handleGetCatchUpFeed(req, "player_1");
    expect(res.status).toBe(200);
    const body = (await res.json()) as { items: { type: string }[] };
    const types = body.items.map((i) => i.type);
    expect(types).toContain("god_whisper");
    expect(types).not.toContain("companion_idle");
  });

  test("returns 500 when the primary activities query rejects", async () => {
    mockQueryResults = withCompanion(
      [
        new Error("ERR_POSTGRES_IDLE_TIMEOUT"), // activities query rejects
        [],
        [],
        [],
      ],
      "mage",
      "fixture_rook",
    );

    const req = makeRequest("GET", "/api/catchup");
    const res = await handleGetCatchUpFeed(req, "player_1");
    expect(res.status).toBe(500);
    const body = (await res.json()) as { error: string };
    expect(body.error).toBe("Internal server error");
  });
});
