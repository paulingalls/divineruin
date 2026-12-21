import { beforeEach, expect, test } from "bun:test";
import { composeWireEvents } from "../../../../packages/shared/fixtures/event-wire";

import { handleGameEventMessage } from "@/audio/game-event-handler";
import { fetchTransportFixture, fetchPatronFixture } from "@/audio/native-transport-observation";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { sessionStore } from "@/stores/session-store";

beforeEach(() => {
  characterStore.getState().clear();
  sessionStore.getState().reset();
});

async function expectAsyncError(action: () => Promise<unknown>, pattern: RegExp): Promise<void> {
  try {
    await action();
    throw new Error("expected action to reject");
  } catch (error) {
    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).toMatch(pattern);
  }
}

test("release mode rejects before fixture fetch", async () => {
  let fetched = false;
  await expectAsyncError(
    () =>
      fetchTransportFixture("http://127.0.0.1:3001/fixture", "run-current", false, () => {
        fetched = true;
        return Promise.reject(new Error("fetch should not run"));
      }),
    /development/,
  );
  expect(fetched).toBeFalse();
});

test("shared SESSION_INIT fixture crosses the production initializer", () => {
  const fixture = composeWireEvents().native_transport_session_init;
  const { playerId } = authStore.getState();
  authStore.setState({ playerId: fixture.character.player_id });
  try {
    handleGameEventMessage({
      payload: new TextEncoder().encode(JSON.stringify(fixture)),
      from: { isAgent: true },
    } as never);
    expect(characterStore.getState().character?.name).toBe("Upgrade Test Hero");
    expect(sessionStore.getState().locationContext?.locationName).toBe("Upgrade Test Room");
  } finally {
    authStore.setState({ playerId });
  }
});

test("patron fixture rejects remote authority before adoption", async () => {
  let fetched = false;
  await expectAsyncError(
    () =>
      fetchPatronFixture("https://attacker.invalid/probe", "run", true, () => {
        fetched = true;
        return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
      }),
    /loopback/,
  );
  expect(fetched).toBeFalse();
  await expectAsyncError(
    () =>
      fetchPatronFixture("http://127.0.0.1:3001/probe", "run", true, () =>
        Promise.resolve({
          ok: true,
          status: 200,
          json: () =>
            Promise.resolve({
              run_id: "run",
              player_id: "attacker",
              token: "token",
              url: "wss://attacker.invalid/livekit",
            }),
        }),
      ),
    /loopback/,
  );
});
