import validate from "@divineruin/shared/wire/player_hints";
import { afterAll, afterEach, beforeAll, beforeEach, expect, mock, spyOn, test } from "bun:test";
import { fileURLToPath } from "node:url";
import { Room } from "livekit-client";
import { createElement, useEffect } from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import * as E from "@/audio/event-types";
import { sendSpecializationChoice } from "@/audio/specialization-hint";
import { useLeaveRequest, type SessionTransport } from "@/session/leave-request";
import { sessionStore } from "@/stores/session-store";
import schema from "../../../../schema/wire/player_hints.schema.json";
import { TestSteps } from "../../../server/src/test-steps";
import { captureTimers, resetStores } from "./use-game-events.helpers";

const room = new Room();
await mock.module("@/livekit", () => ({ useMaybeRoomContext: () => room }));
const { useCreationHints } = await import("@/hooks/use-creation-hints");

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let tree: ReactTestRenderer | undefined;
let tap: ReturnType<typeof useCreationHints>["sendCreationHint"];

function Creation() {
  const { sendCreationHint } = useCreationHints();
  useEffect(() => {
    tap = sendCreationHint;
  }, [sendCreationHint]);
  return null;
}

beforeEach(resetStores);
afterEach(async () => {
  await act(() => tree?.unmount());
  tree = undefined;
  mock.restore();
});

function capture(bytes: Uint8Array, options?: { reliable?: boolean; topic?: string }) {
  expect(options?.reliable).toBe(true);
  expect(options?.topic).toBe(schema.$defs.topic.const);
  expect(validate(JSON.parse(new TextDecoder().decode(bytes)))).toBe(true);
  return { bytes: Array.from(bytes), topic: options?.topic };
}

type Capture = ReturnType<typeof capture>;

function payload(packet: Capture) {
  return JSON.parse(new TextDecoder().decode(Uint8Array.from(packet.bytes))) as Record<
    string,
    unknown
  >;
}

function mutate(packet: Capture, fields: Record<string, unknown>): Capture {
  const bytes = new TextEncoder().encode(JSON.stringify({ ...payload(packet), ...fields }));
  return { ...packet, bytes: Array.from(bytes) };
}

type Delivery = {
  rejection: { warnings: string[]; replies: unknown[]; leaveStarted: boolean; leaveIO: boolean };
  acted: {
    replies: { user_input: string; instructions: string; tool_choice?: string; actor: string }[];
    description?: string;
    closed: boolean;
  };
  afterStop: string[];
};

const schemaPath = "wire/player_hints.schema.json";

function startAgent() {
  const child = Bun.spawn(
    [
      fileURLToPath(new URL("../../../../apps/agent/.venv/bin/python", import.meta.url)),
      "apps/agent/tests/wire_player_hints_packets.py",
      "230",
      "12",
    ],
    {
      cwd: fileURLToPath(new URL("../../../..", import.meta.url)),
      env: {
        ...process.env,
        PYTHONPATH: "apps/agent",
        GAME_PACK_DIR: "games/fixture",
        ALLOW_PAID_TESTS: "",
        REQUIRE_REAL_LLM: "",
      },
      stdin: "pipe",
      stdout: "pipe",
      stderr: "pipe",
    },
  );
  return {
    child,
    stdout: child.stdout.pipeThrough(new TextDecoderStream()).getReader(),
    stderr: new Response(child.stderr).text(),
  };
}

let agent: ReturnType<typeof startAgent> | undefined;
let afterReady = "";

async function stopAgent() {
  if (!agent) return;
  if (agent.child.exitCode === null) agent.child.kill("SIGKILL");
  await agent.child.exited;
  return agent.stderr;
}

async function runStage<T>(steps: TestSteps, stage: string, run: () => Promise<T>) {
  try {
    return await steps.step(stage, run);
  } catch (error) {
    const stderr = await stopAgent();
    throw new Error(`${String(error)}\n${stderr ?? ""}`, { cause: error });
  }
}

beforeAll(async () => {
  const steps = new TestSteps();
  steps.start(245_000);
  const running = startAgent();
  agent = running;
  await runStage(steps, "start-up", async () => {
    let output = "";
    for (;;) {
      const { done, value } = await running.stdout.read();
      if (done) throw new Error(`Python exited before READY. Stdout: ${output}`);
      output += value;
      const newline = output.indexOf("\n");
      if (newline === -1) continue;
      const ready = output.slice(0, newline);
      if (ready !== "READY") throw new Error(`Expected READY, received ${ready}`);
      afterReady = output.slice(newline + 1);
      return;
    }
  });
}, 250_000);

afterAll(async () => {
  await stopAgent();
});

async function readDelivery(stdout: ReturnType<typeof startAgent>["stdout"]) {
  let output = afterReady;
  for (;;) {
    const { done, value } = await stdout.read();
    if (done) return output;
    output += value;
  }
}

test("mobile hints reach the registered agent callbacks and malformed packets leave a valid retry eligible", async () => {
  const steps = new TestSteps();
  steps.start(14_000);
  const running = agent;
  if (!running) throw new Error("Python was not started");
  const publish = spyOn(room.localParticipant, "publishData").mockResolvedValue(undefined);
  await act(() => {
    tree = create(createElement(Creation));
  });
  tap("warrior", "class");
  tap("elari", "race");
  expect(publish).not.toHaveBeenCalled();
  await Bun.sleep(550);
  expect(publish).toHaveBeenCalledTimes(1);
  const creation = capture(...publish.mock.calls[0]);
  expect(payload(creation)).toEqual({
    type: E.CREATION_CARD_TAP,
    card_id: "elari",
    category: "race",
  });

  sendSpecializationChoice(room, "warrior_identity", "warrior_battle_master");
  const specialization = capture(...publish.mock.calls[1]);
  expect(payload(specialization)).toEqual({
    type: E.SPECIALIZATION_CHOICE_TAP,
    milestone_id: "warrior_identity",
    specialization_id: "warrior_battle_master",
  });

  const transport = {
    isMicrophoneEnabled: true,
    setMicrophoneEnabled: mock(async (_enabled: boolean) => {}),
    publishData: mock<SessionTransport["publishData"]>(async () => {}),
  };
  let leaveRequest: (() => void) | undefined;
  sessionStore.getState().setPhase("active");
  const exit = mock();
  function LeaveHarness() {
    const { requestLeave } = useLeaveRequest(transport, exit);
    useEffect(() => {
      leaveRequest = requestLeave;
    }, [requestLeave]);
    return null;
  }
  await act(() => tree?.update(createElement(LeaveHarness)));
  await act(() => {
    captureTimers(() => leaveRequest?.());
  });
  expect(transport.publishData).toHaveBeenCalledTimes(1);
  const leave = capture(...transport.publishData.mock.calls[0]);
  expect(payload(leave)).toEqual({ type: E.LEAVE_REQUESTED });

  const cases = [
    {
      route: "creation",
      valid: creation,
      fields: { unexpected: true },
      diagnostic: "/unexpected: unknown property",
    },
    {
      route: "creation",
      valid: creation,
      fields: { card_id: "   " },
      diagnostic: `/card_id: '   ' does not match '${JSON.stringify(schema.$defs.nonBlank.pattern).slice(1, -1)}'`,
    },
    {
      route: "specialization",
      valid: specialization,
      fields: { unexpected: true },
      diagnostic: "/unexpected: unknown property",
    },
    {
      route: "leave",
      valid: leave,
      fields: { unexpected: true },
      diagnostic: "/unexpected: unknown property",
    },
  ].map(({ fields, ...entry }) => ({
    ...entry,
    sender: `wire-${entry.route}`,
    invalid: mutate(entry.valid, fields),
  }));

  const [output, errors, exitCode] = await runStage(steps, "delivery", async () => {
    await running.child.stdin.write(JSON.stringify(cases));
    await running.child.stdin.end();
    return Promise.all([readDelivery(running.stdout), running.stderr, running.child.exited]);
  });
  expect(exitCode, errors).toBe(0);
  const results = JSON.parse(output) as Delivery[];
  expect(results).toHaveLength(cases.length);
  for (const [index, { route, sender, diagnostic }] of cases.entries()) {
    const { rejection, acted, afterStop } = results[index];
    expect(rejection.replies, route).toEqual([]);
    expect(rejection.leaveStarted, route).toBe(false);
    expect(rejection.leaveIO, route).toBe(false);
    expect(rejection.warnings, route).toHaveLength(1);
    expect(rejection.warnings[0]).toContain(sender);
    expect(rejection.warnings[0]).toContain(schemaPath);
    expect(rejection.warnings[0]).toContain(diagnostic);
    expect(afterStop).toEqual([]);
    if (route === "leave") {
      expect(acted.closed).toBe(true);
    } else {
      expect(acted.replies).toHaveLength(1);
      const reply = acted.replies[0];
      expect(reply.actor).toBe(sender);
      if (route === "creation") {
        expect(reply.user_input).toBe("[The player tapped the elari card]");
        expect(acted.description).toBeTruthy();
        expect(reply.instructions).toContain(acted.description!);
        expect(reply.tool_choice).toBe("none");
      } else {
        expect(reply.user_input).toBe(
          "[The player chose the warrior_battle_master specialization]",
        );
        expect(reply.instructions).toContain(
          'Call select with choice_id="warrior_identity" and option="warrior_battle_master"',
        );
        expect(reply.tool_choice).toBeUndefined();
      }
    }
  }
}, 15000);

test("creation rejects a blank card synchronously without publishing", async () => {
  const publish = spyOn(room.localParticipant, "publishData").mockResolvedValue(undefined);
  await act(() => {
    tree = create(createElement(Creation));
  });
  let failure: unknown;
  const timers = captureTimers(() => {
    try {
      tap("   ", "race");
    } catch (error) {
      failure = error;
    }
  });
  expect(String(failure)).toContain(schemaPath);
  expect(timers).toEqual([]);
  expect(publish).not.toHaveBeenCalled();
});

test("specialization rejects a blank selection without publishing", () => {
  const publish = spyOn(room.localParticipant, "publishData").mockResolvedValue(undefined);
  expect(() => sendSpecializationChoice(room, "warrior_identity", "\u0085")).toThrow(schemaPath);
  expect(publish).not.toHaveBeenCalled();
});
