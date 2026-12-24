import { beforeEach, expect, jest, spyOn, test } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import * as E from "@/audio/event-types";
import { composeWireEvents } from "../../../../packages/shared/fixtures/event-wire";
import schema from "../../../../schema/wire/game_event.schema.json";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { sessionStore } from "@/stores/session-store";
import { transcriptStore } from "@/stores/transcript-store";
import { encode, resetStores } from "./use-game-events.helpers";

const capture = Bun.spawnSync(
  [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "apps/agent",
    "python",
    "apps/agent/tests/wire_game_event_packets.py",
  ],
  {
    cwd: new URL("../../../..", import.meta.url).pathname,
    env: { ...process.env, PYTHONPATH: "apps/agent", ALLOW_PAID_TESTS: "", REQUIRE_REAL_LLM: "" },
  },
);
if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());
const results = JSON.parse(capture.stdout.toString()) as {
  packets: string[];
  session_packets: Record<string, string>;
  cancellation: string;
  reveal: unknown;
  refusals: { error: string; bus: number; room: number }[];
};
const agent = new Participant(
  "agent",
  "dm",
  undefined,
  undefined,
  undefined,
  undefined,
  ParticipantKind.AGENT,
);
const stores = [
  authStore,
  characterStore,
  hudStore,
  panelStore,
  portraitStore,
  sessionStore,
  transcriptStore,
];

beforeEach(resetStores);

test("Python refuses malformed envelopes and payloads before either destination", () => {
  const diagnostics = [
    "wire/game_event.schema.json: /type: unknown event type 'unregistered_event'",
    "wire/game_event.schema.json: /type: payload must not supply its own type",
    "wire/game_event.schema.json: /type: payload must not supply its own type",
    "wire/game_event.schema.json: /type: payload must not supply its own type",
    "wire/events/combat.schema.json#/$defs/statusEffect: /: [] is not of type 'object'",
    "wire/inventory_snapshot.schema.json: /inventory_revision: required property is missing",
    "wire/session_summary.schema.json: /summary: required property is missing",
  ];
  expect(results.refusals).toEqual(diagnostics.map((error) => ({ error, bus: 0, room: 0 })));
});

test.each([
  [{}, "undefined", "must have required property 'type'"],
  [{ type: null }, "null", 'tag "type" must be string'],
  [{ type: 42 }, "42", 'tag "type" must be string'],
  [{ type: "unregistered_event" }, "unregistered_event", "must be in oneOf"],
  [{ type: "hidden_revealed" }, "hidden_revealed", "must be in oneOf"],
  [{ type: "fennick_echo_warning" }, "fennick_echo_warning", "must be in oneOf"],
] as const)(
  "mobile refuses discriminator %j before changing stores",
  (packet, type, diagnostic) => {
    const before = stores.map((store) => store.getState());
    const error = spyOn(console, "error").mockImplementation(() => {});
    try {
      handleGameEventMessage({ from: agent, payload: encode(packet) });
      expect(error).toHaveBeenCalledWith(
        `[game-events] Invalid ${type}:`,
        expect.stringMatching(new RegExp(`^wire/game_event[.]schema[.]json: .*:`)),
      );
      expect(error.mock.calls[0][1]).toContain(diagnostic);
      stores.forEach((store, index) => expect(store.getState()).toBe(before[index]));
    } finally {
      error.mockRestore();
    }
  },
);

const encoder = new TextEncoder();
const send = (packet: string) =>
  handleGameEventMessage({ from: agent, payload: encoder.encode(packet) });
const packetType = (packet: string) => (JSON.parse(packet) as { type: string }).type;

test("Python publishes every named session sample with the composed values", () => {
  const expected = Object.fromEntries(
    Object.entries(composeWireEvents()).filter(([, event]) => event.type === E.SESSION_INIT),
  );
  expect(results.session_packets).toBeDefined();
  const decoded = Object.fromEntries(
    Object.entries(results.session_packets).map(([name, packet]) => [name, JSON.parse(packet)]),
  );
  expect(decoded).toEqual(expected);
});

test("each client event captured from Python is admitted by mobile", () => {
  const expected = schema.$defs.clientEvent.oneOf.map(({ $ref }) => {
    const definition = $ref.slice("#/$defs/".length) as keyof typeof schema.$defs;
    const entry = schema.$defs[definition];
    if (!("properties" in entry) || !("type" in entry.properties))
      throw new Error(`Missing discriminator in ${$ref}`);
    return entry.properties.type.const;
  });
  expect(expected.length).toBeGreaterThan(0);
  expect(results.packets.map(packetType).sort()).toEqual(expected.sort());

  jest.useFakeTimers();
  const log = spyOn(console, "log").mockImplementation(() => {});
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    for (const packet of [...results.packets, ...Object.values(results.session_packets)]) {
      resetStores();
      log.mockClear();
      send(packet);
      expect(log).toHaveBeenCalledWith("[game-events] received:", packetType(packet));
    }
    expect(error).not.toHaveBeenCalled();
  } finally {
    jest.useRealTimers();
    log.mockRestore();
    error.mockRestore();
  }
});

test("guest summary and cancellation apply only to the addressed player", () => {
  const summary = results.packets.find((packet) => packetType(packet) === E.SESSION_END);
  if (!summary) throw new Error("Missing guest summary");
  const guest = JSON.parse(summary) as { player_id: string; summary: string };
  authStore.setState({ playerId: "wire-host" });
  sessionStore.getState().setPhase("active");
  const host = sessionStore.getState();
  send(summary);
  send(results.cancellation);
  expect(sessionStore.getState()).toBe(host);

  authStore.setState({ playerId: guest.player_id });
  send(summary);
  expect(sessionStore.getState().phase).toBe("summary");
  expect(sessionStore.getState().sessionSummary?.summary).toBe(guest.summary);
  send(results.cancellation);
  expect(sessionStore.getState().phase).toBe("active");
  expect(sessionStore.getState().sessionSummary).toBeNull();
});

test("the discovery reveal reaches the background consumer without a room send", () => {
  expect(results.reveal).toEqual({ rebuild: true, reveals: ["wire-discovery"], room: 0 });
});

test.each([
  { player_id: 42, cancelled: true, path: "/player_id", expected: "string" },
  { player_id: "wire-guest", cancelled: 1, path: "/cancelled", expected: "boolean" },
])(
  "invalid session-end envelope refuses $path before changing stores",
  ({ path, expected, ...packet }) => {
    const before = sessionStore.getState();
    const error = spyOn(console, "error").mockImplementation(() => {});
    try {
      handleGameEventMessage({ from: agent, payload: encode({ type: E.SESSION_END, ...packet }) });
      expect(error).toHaveBeenCalledWith(
        `[game-events] Invalid ${E.SESSION_END}:`,
        `wire/game_event.schema.json: ${path}: must be ${expected}`,
      );
      expect(sessionStore.getState()).toBe(before);
    } finally {
      error.mockRestore();
    }
  },
);

test("session end with a false cancellation flag still requires a summary", () => {
  const before = sessionStore.getState();
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    handleGameEventMessage({
      from: agent,
      payload: encode({ type: E.SESSION_END, cancelled: false }),
    });
    expect(error).toHaveBeenCalledWith(
      "[game-events] Invalid session_end:",
      "wire/session_summary.schema.json: /: must have required property 'summary'",
    );
    expect(sessionStore.getState()).toBe(before);
  } finally {
    error.mockRestore();
  }
});
