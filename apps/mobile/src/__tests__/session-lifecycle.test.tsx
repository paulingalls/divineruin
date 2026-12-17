import { afterEach, beforeEach, expect, mock, spyOn, test } from "bun:test";
import { ConnectionState } from "livekit-client";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import { handleGameEvent } from "@/audio/game-event-handler";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { sessionStore } from "@/stores/session-store";
import { resetStores, SAMPLE_CHARACTER } from "./use-game-events.helpers";

const childFlag = "DIVINERUIN_SESSION_LIFECYCLE_CHILD";
if (process.env[childFlag] !== "1") {
  test("session lifecycle recovery in an isolated router context", async () => {
    const child = Bun.spawn(["bun", "test", import.meta.path], {
      env: { ...process.env, [childFlag]: "1" },
      stdout: "pipe",
      stderr: "pipe",
    });
    const [stdout, stderr, exit] = await Promise.all([
      new Response(child.stdout).text(),
      new Response(child.stderr).text(),
      child.exited,
    ]);
    expect(exit, stdout + stderr).toBe(0);
  });
} else {
  const router = { replace: mock(), back: mock() };
  void mock.module("expo-router", () => ({ useRouter: () => router }));
  const { useSessionLifecycle } = await import("@/session/session-lifecycle");
  const onLeave = mock();
  const recap = {
    summary: "Bells rang.",
    key_events: [],
    decisions: [],
    locations_visited: [],
    xp_earned: 12,
    items_found: ["key"],
    quest_progress: ["found door"],
    duration: 120,
    next_hooks: ["open door"],
    story_moments: [{ moment_key: "bell", description: "A bell rang.", image_url: null }],
  };
  const packet = () => handleGameEvent({ ...recap, type: "session_end", summary: "Packet recap." });
  const fetchMock = mock<(url: string, init: RequestInit) => Promise<Response>>();
  const { fetch, setTimeout, clearTimeout } = globalThis;
  const timers = new Map<number, { callback: () => void; at: number }>();
  let now = 0;
  let timerId = 0;
  let tree: ReactTestRenderer | undefined;

  function Harness({ state }: { state: ConnectionState }) {
    useSessionLifecycle(state, onLeave);
    return null;
  }

  async function render(state: ConnectionState) {
    await act(() => {
      if (tree) tree.update(<Harness state={state} />);
      else tree = create(<Harness state={state} />);
    });
  }

  async function disconnect() {
    await render(ConnectionState.Connected);
    await render(ConnectionState.Disconnected);
  }

  async function tick(ms: number) {
    await act(() => {
      now += ms;
      for (const [id, { callback, at }] of timers) {
        if (at > now) continue;
        timers.delete(id);
        callback();
      }
    });
  }

  beforeEach(() => {
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT =
      true;
    resetStores();
    authStore.setState({ phase: "authenticated", playerId: "player-1", token: "test-token" });
    characterStore.getState().setCharacter(SAMPLE_CHARACTER);
    onLeave.mockClear();
    fetchMock.mockReset();
    router.replace.mockClear();
    now = 0;
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    globalThis.setTimeout = ((callback: () => void, ms: number) => {
      if (ms !== 250 && ms !== 2000) return setTimeout(callback, ms);
      timers.set(--timerId, { callback, at: now + ms });
      return timerId;
    }) as typeof setTimeout;
    globalThis.clearTimeout = ((id: ReturnType<typeof setTimeout>) => {
      if (Number(id) < 0) timers.delete(Number(id));
      else clearTimeout(id);
    }) as typeof clearTimeout;
  });

  afterEach(async () => {
    await act(() => tree?.unmount());
    tree = undefined;
    Object.assign(globalThis, { fetch, setTimeout, clearTimeout });
    timers.clear();
  });

  test("retries a live outcome and keeps the REST recap when a later packet arrives", async () => {
    fetchMock.mockResolvedValueOnce(Response.json({}, { status: 202 }));
    fetchMock.mockResolvedValueOnce(Response.json(recap));
    await disconnect();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toEndWith("/api/session/recap");
    expect(fetchMock.mock.calls[0][1].headers).toEqual({ Authorization: "Bearer test-token" });
    await act(() => sessionStore.getState().setCorruptionLevel(1));
    await tick(250);
    expect(sessionStore.getState().sessionSummary).toEqual({
      summary: recap.summary,
      xpEarned: 12,
      itemsFound: ["key"],
      questProgress: ["found door"],
      duration: 120,
      nextHooks: ["open door"],
      lastLocationId: SAMPLE_CHARACTER.locationId,
      storyMoments: [{ momentKey: "bell", description: "A bell rang.", imageUrl: null }],
    });
    await act(packet);
    expect(sessionStore.getState().sessionSummary?.summary).toBe(recap.summary);
    expect(sessionStore.getState().phase).toBe("summary");
    expect(router.replace).toHaveBeenCalledWith("/session-summary");
    await tick(1750);
    expect(onLeave).not.toHaveBeenCalled();
  });

  test.each([
    ["string XP", { ...recap, xp_earned: "12" }, "/xp_earned: must be integer"],
    ['the JSON string "live"', "live", "/: must be object"],
  ])(
    "a REST recap with %s leaves the session ended until the exit deadline",
    async (_, payload, diagnostic) => {
      const error = spyOn(console, "error").mockImplementation(() => {});
      try {
        fetchMock.mockResolvedValueOnce(Response.json(payload));
        await disconnect();
        expect(sessionStore.getState().sessionSummary).toBeNull();
        expect(sessionStore.getState().phase).toBe("ended");
        expect(error).toHaveBeenCalledWith(
          "[session-summary] Invalid session summary:",
          `wire/session_summary.schema.json: ${diagnostic}`,
        );
        expect(router.replace).not.toHaveBeenCalled();
        await tick(1999);
        expect(onLeave).not.toHaveBeenCalled();
        await tick(1);
        expect(onLeave).toHaveBeenCalledTimes(1);
        expect(fetchMock).toHaveBeenCalledTimes(1);
      } finally {
        error.mockRestore();
      }
    },
  );

  test.each([404, 500, "offline", "pending", 202])(
    "exits on deadline when recap is %s",
    async (status) => {
      fetchMock.mockImplementation(async () => {
        if (status === "offline") throw new Error("offline");
        if (status === "pending") return new Promise(() => {});
        return Response.json({}, { status });
      });
      await disconnect();
      for (let retry = 1; retry <= 7; retry++) await tick(250);
      await tick(249);
      expect(fetchMock).toHaveBeenCalledTimes(status === 202 ? 8 : 1);
      expect(onLeave).not.toHaveBeenCalled();
      await tick(1);
      expect(sessionStore.getState().phase).toBe("ended");
      expect(onLeave).toHaveBeenCalledTimes(1);
    },
  );

  test.each(["packet", "reset", "unmount", "identity", "credentials", "deadline"])(
    "ignores a late REST recap after %s",
    async (event) => {
      const response = Promise.withResolvers<Response>();
      fetchMock.mockReturnValue(response.promise);
      await disconnect();
      expect(fetchMock).toHaveBeenCalledTimes(1);
      await act(() => {
        if (event === "packet") packet();
        if (event === "reset") sessionStore.getState().reset();
        if (event === "unmount") {
          tree?.unmount();
          tree = undefined;
        }
        if (event === "identity") authStore.setState({ playerId: "another-player" });
        if (event === "credentials") authStore.setState({ token: "new-token" });
      });
      if (event === "deadline") await tick(2000);
      await act(() => response.resolve(Response.json(recap)));
      expect(sessionStore.getState().sessionSummary?.summary).toBe(
        event === "packet" ? "Packet recap." : undefined,
      );
      await tick(2000);
      expect(onLeave).toHaveBeenCalledTimes(event === "deadline" ? 1 : 0);
    },
  );

  test("only recovers after an active session with no recap", async () => {
    await render(ConnectionState.Disconnected);
    await tick(2000);
    await render(ConnectionState.Connected);
    await act(packet);
    await render(ConnectionState.Disconnected);
    await tick(2000);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(onLeave).not.toHaveBeenCalled();
  });
}
