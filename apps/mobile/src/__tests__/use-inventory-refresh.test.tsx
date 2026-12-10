import { afterEach, beforeEach, expect, mock, test } from "bun:test";
import React from "react";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import { authStore } from "../stores/auth-store";
import { panelStore } from "../stores/panel-store";
let appState = "active";
let listener: ((state: string) => void) | undefined;
const { AppState } = await import("react-native");
Object.defineProperty(AppState, "currentState", { get: () => appState, configurable: true });
AppState.addEventListener = ((_: string, callback: typeof listener) => {
  listener = callback;
  return {
    remove: () => {
      listener = undefined;
    },
  };
}) as typeof AppState.addEventListener;
const { useInventoryRefresh } = await import("../hooks/use-inventory-refresh");
const originalFetch = globalThis.fetch;
const originalInterval = globalThis.setInterval;
const originalClear = globalThis.clearInterval;
const originalTimeout = globalThis.setTimeout;
const originalClearTimeout = globalThis.clearTimeout;
let deadline: { callback: () => void; at: number } | undefined;
let now = 0;
let interval: { callback: () => void; next: number; ms: number } | undefined;
let requests: {
  resolve: (response: Response) => void;
  reject: (error: Error) => void;
  signal?: AbortSignal | null;
}[];
let tree: ReactTestRenderer | undefined;
const item = (id: string) => ({ id, name: id, slot_info: { quantity: 1 } });
const snapshot = (id: string, owner = "A", revision = "7") =>
  Response.json({ player_id: owner, inventory_revision: revision, inventory: [item(id)] });
function Harness() {
  useInventoryRefresh();
  return null;
}
const flush = (fn: () => void = () => {}) =>
  act(async () => {
    fn();
    await Promise.resolve();
  });
async function mount() {
  await act(() => {
    tree = create(<Harness />);
  });
}
async function tick(ms: number) {
  await flush(() => {
    now += ms;
    if (interval && now >= interval.next) {
      interval.next += interval.ms;
      interval.callback();
    }
    if (deadline && now >= deadline.at) {
      const callback = deadline.callback;
      deadline = undefined;
      callback();
    }
  });
}
beforeEach(() => {
  (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  now = 0;
  interval = undefined;
  deadline = undefined;
  globalThis.setTimeout = ((callback: () => void, ms: number) => {
    if (ms !== 10000) return originalTimeout(callback, ms);
    deadline = { callback, at: now + ms };
    return -1;
  }) as unknown as typeof setTimeout;
  globalThis.clearTimeout = ((id: ReturnType<typeof setTimeout>) => {
    if (Number(id) === -1) deadline = undefined;
    else originalClearTimeout(id);
  }) as typeof clearTimeout;
  requests = [];
  appState = "active";
  panelStore.getState().reset();
  authStore.setState({ phase: "authenticated", playerId: "A", token: "token-A" });
  globalThis.fetch = mock(
    (_url: unknown, options?: RequestInit) =>
      new Promise<Response>((resolve, reject) => {
        requests.push({ resolve, reject, signal: options?.signal });
      }),
  ) as unknown as typeof fetch;
  // Capture only the hook's 5 s poll: other test files' audio fades keep real
  // timers alive in this process, and one landing here would replace the poll.
  globalThis.setInterval = ((callback: () => void, ms: number) => {
    if (ms !== 5000) return originalInterval(callback, ms);
    interval = { callback, ms, next: now + ms };
    return -1;
  }) as unknown as typeof setInterval;
  globalThis.clearInterval = ((id: ReturnType<typeof setInterval>) => {
    if (Number(id) === -1) interval = undefined;
    else originalClear(id);
  }) as typeof clearInterval;
});
afterEach(async () => {
  await act(() => {
    tree?.unmount();
  });
  tree = undefined;
  globalThis.fetch = originalFetch;
  globalThis.setInterval = originalInterval;
  globalThis.clearInterval = originalClear;
  globalThis.setTimeout = originalTimeout;
  globalThis.clearTimeout = originalClearTimeout;
});
test("opening any HUD refreshes, foreground polls at five seconds and allows one in-flight", async () => {
  await mount();
  expect(requests).toHaveLength(0);
  await flush(() => panelStore.getState().openPanel("quests"));
  expect(requests).toHaveLength(1);
  await tick(5000);
  expect(requests).toHaveLength(1);
  await flush(() => requests[0].resolve(snapshot("first")));
  expect(panelStore.getState().inventory[0]?.id).toBe("first");
  await tick(4999);
  expect(requests).toHaveLength(1);
  await tick(1);
  expect(requests).toHaveLength(2);
});
test("background/close/unmount stop polling, resume refreshes and ignored abort cannot apply", async () => {
  panelStore.getState().openPanel();
  await mount();
  expect(requests).toHaveLength(1);
  await flush(() => listener!("background"));
  expect(interval).toBeUndefined();
  await flush(() => requests[0].resolve(snapshot("obsolete")));
  expect(panelStore.getState().inventory).toEqual([]);
  await flush(() => listener!("active"));
  expect(requests).toHaveLength(2);
  await flush(() => panelStore.getState().closePanel());
  expect(interval).toBeUndefined();
  await flush(() => requests[1].resolve(snapshot("closed")));
  expect(panelStore.getState().inventory).toEqual([]);
  await flush(() => panelStore.getState().openPanel());
  expect(requests).toHaveLength(3);
  await act(() => {
    tree!.unmount();
  });
  tree = undefined;
  expect(listener).toBeUndefined();
  expect(interval).toBeUndefined();
  await flush(() => requests[2].resolve(snapshot("unmounted")));
  expect(panelStore.getState().inventory).toEqual([]);
});
test.each(["agent", "mutation"])(
  "newer %s snapshot discards pending GET and fetches fresh",
  async () => {
    panelStore.getState().openPanel();
    await mount();
    await flush(() =>
      panelStore
        .getState()
        .acceptInventory(authStore.getState().playerId!, "8", [{ id: "newer" } as never]),
    );
    await flush(() => requests[0].resolve(snapshot("old")));
    expect(panelStore.getState().inventory[0]?.id).toBe("newer");
    expect(requests).toHaveLength(2);
    await flush(() => requests[1].resolve(snapshot("fresh", "A", "9")));
    expect(panelStore.getState().inventory[0]?.id).toBe("fresh");
    expect(requests).toHaveLength(2);
  },
);
test("logout and player ABA invalidate pending identity even when credentials return", async () => {
  panelStore.getState().openPanel();
  await mount();
  await flush(() => {
    authStore.setState({ playerId: "B", token: "B" });
    authStore.setState({ playerId: "A", token: "token-A" });
  });
  await flush(() => requests[0].resolve(snapshot("old-A")));
  expect(panelStore.getState().inventory).toEqual([]);
  expect(requests).toHaveLength(2);
  await flush(() => authStore.setState({ phase: "unauthenticated", token: null, playerId: null }));
  await flush(() => requests[1].resolve(snapshot("logged-out")));
  expect(panelStore.getState().inventory).toEqual([]);
  expect(interval).toBeUndefined();
});
test.each(["http", "network", "malformed"])(
  "%s failure preserves data, reports error and retries on scheduled poll",
  async (kind) => {
    panelStore
      .getState()
      .acceptInventory(authStore.getState().playerId!, "1", [{ id: "cached" } as never]);
    panelStore.getState().openPanel();
    await mount();
    await flush(() => {
      if (kind === "network") requests[0].reject(new Error("offline"));
      else
        requests[0].resolve(
          kind === "http" ? new Response("bad", { status: 500 }) : Response.json({ inventory: [] }),
        );
    });
    expect(panelStore.getState().inventory[0]?.id).toBe("cached");
    expect(panelStore.getState().inventoryRefreshError).toContain("Inventory refresh failed");
    expect(requests).toHaveLength(1);
    await tick(5000);
    expect(requests).toHaveLength(2);
    await flush(() => requests[1].resolve(snapshot("recovered")));
    expect(panelStore.getState().inventoryRefreshError).toBeNull();
  },
);
test("background and unauthenticated mount do not fetch", async () => {
  appState = "background";
  panelStore.getState().openPanel();
  await mount();
  expect(requests).toHaveLength(0);
  await flush(() => {
    authStore.setState({ phase: "unauthenticated" });
    listener!("active");
  });
  expect(requests).toHaveLength(0);
});

test.each([
  { player_id: "B", inventory_revision: "7", inventory: [] },
  { player_id: "A", inventory_revision: "7", inventory: null },
  { player_id: "A", inventory_revision: "7", inventory: "" },
  { player_id: "A", inventory_revision: "7", inventory: [null] },
  { player_id: "A", inventory_revision: "7", inventory: [{ name: "missing-id", slot_info: {} }] },
  { player_id: "A", inventory_revision: "7", inventory: [{ id: "missing-name", slot_info: {} }] },
  {
    player_id: "A",
    inventory_revision: "7",
    inventory: [{ id: "missing-slot", name: "missing-slot" }],
  },
  {
    player_id: "A",
    inventory_revision: "7",
    inventory: [{ id: "null-slot", name: "null-slot", slot_info: null }],
  },
  {
    player_id: "A",
    inventory_revision: "7",
    inventory: [{ id: "invalid-slot", name: "invalid-slot", slot_info: true }],
  },
  {
    player_id: "A",
    inventory_revision: "7",
    inventory: [{ id: "array-slot", name: "array-slot", slot_info: [] }],
  },
  {
    player_id: "A",
    inventory_revision: "7",
    inventory: [{ id: "bad-quantity", name: "bad", slot_info: { quantity: -1 } }],
  },
  {
    player_id: "A",
    inventory_revision: "7",
    inventory: [{ id: "zero-quantity", name: "bad", slot_info: { quantity: 0 } }],
  },
  {
    player_id: "A",
    inventory_revision: "7",
    inventory: [{ id: "string-quantity", name: "bad", slot_info: { quantity: "2" } }],
  },
])("invalid HTTP snapshot preserves data and surfaces failure: %j", async (data) => {
  panelStore
    .getState()
    .acceptInventory(authStore.getState().playerId!, "1", [{ id: "cached" } as never]);
  panelStore.getState().openPanel();
  await mount();
  await flush(() => requests[0].resolve(Response.json(data)));
  expect(panelStore.getState().inventory[0]?.id).toBe("cached");
  expect(panelStore.getState().inventoryRefreshError).toContain("Inventory refresh failed");
});

test.each(["background", "close"])(
  "%s then reopen rejects the still-pending old lifecycle response",
  async (kind) => {
    panelStore.getState().openPanel();
    await mount();
    await flush(() => {
      if (kind === "background") {
        listener!("background");
        listener!("active");
      } else {
        panelStore.getState().closePanel();
        panelStore.getState().openPanel();
      }
    });
    expect(requests).toHaveLength(1);
    await flush(() => requests[0].resolve(snapshot("old-lifecycle")));
    expect(panelStore.getState().inventory).toEqual([]);
    expect(requests).toHaveLength(2);
  },
);

test.each([{ playerId: "B" }, { token: "rotated" }, { phase: "loading" as const }])(
  "a single auth transition rejects the pending GET: %j",
  async (change) => {
    panelStore.getState().openPanel();
    await mount();
    await flush(() => authStore.setState(change));
    await flush(() => requests[0].resolve(snapshot("obsolete")));
    expect(panelStore.getState().inventory).toEqual([]);
    expect(requests).toHaveLength(change.phase ? 1 : 2);
  },
);

test("failure of a superseded GET fetches fresh without reporting a stale error", async () => {
  panelStore.getState().openPanel();
  await mount();
  await flush(() =>
    panelStore
      .getState()
      .acceptInventory(authStore.getState().playerId!, "8", [{ id: "newer" } as never]),
  );
  await flush(() => requests[0].reject(new Error("old request failed")));
  expect(panelStore.getState().inventory[0]?.id).toBe("newer");
  expect(panelStore.getState().inventoryRefreshError).toBeNull();
  expect(requests).toHaveLength(2);
});

test("HTTP failure with a well-formed snapshot still preserves inventory and reports error", async () => {
  panelStore
    .getState()
    .acceptInventory(authStore.getState().playerId!, "1", [{ id: "cached" } as never]);
  panelStore.getState().openPanel();
  await mount();
  await flush(() =>
    requests[0].resolve(
      Response.json(
        { player_id: "A", inventory_revision: "7", inventory: [item("refused")] },
        { status: 500 },
      ),
    ),
  );
  expect(panelStore.getState().inventory[0]?.id).toBe("cached");
  expect(panelStore.getState().inventoryRefreshError).toContain("Inventory refresh failed");
});

test("a phase-only auth ABA rejects the pending GET", async () => {
  panelStore.getState().openPanel();
  await mount();
  await flush(() => {
    authStore.setState({ phase: "loading" });
    authStore.setState({ phase: "authenticated" });
  });
  await flush(() => requests[0].resolve(snapshot("obsolete")));
  expect(panelStore.getState().inventory).toEqual([]);
  expect(requests).toHaveLength(2);
});

test("accepted prior-owner inventory and error are cleared across real logout and failed new-owner refresh", async () => {
  panelStore
    .getState()
    .acceptInventory(authStore.getState().playerId!, "1", [{ id: "private_A" } as never]);
  panelStore.getState().setInventoryRefreshError("A error");
  await authStore.getState().logout();
  expect(panelStore.getState().inventory).toEqual([]);
  expect(panelStore.getState().inventoryRefreshError).toBeNull();
  await authStore.getState().setAuthenticated("token-B", "account-B", "B");
  panelStore.getState().openPanel();
  await mount();
  await flush(() => requests[0].reject(new Error("offline")));
  expect(panelStore.getState().inventory).toEqual([]);
  expect(panelStore.getState().inventoryRefreshError).toContain("Inventory refresh failed");
});

test.each(["fetch", "body"])(
  "never-settling %s has a deadline and scheduled retry",
  async (stage) => {
    panelStore.getState().openPanel();
    await mount();
    if (stage === "body") {
      await flush(() =>
        requests[0].resolve({ ok: true, json: () => new Promise(() => {}) } as Response),
      );
    }
    await tick(5000);
    expect(requests).toHaveLength(1);
    await tick(5000);
    expect(panelStore.getState().inventoryRefreshError).toContain("Inventory refresh failed");
    expect(requests[0].signal?.aborted).toBe(true);
    await tick(5000);
    expect(requests).toHaveLength(2);
    await flush(() => requests[1].resolve(snapshot("recovered")));
    expect(panelStore.getState().inventory[0]?.id).toBe("recovered");
    expect(panelStore.getState().inventoryRefreshError).toBeNull();
    if (stage === "fetch") {
      await flush(() => requests[0].resolve(snapshot("late")));
      expect(panelStore.getState().inventory[0]?.id).toBe("recovered");
    }
  },
);

test("direct player transition clears accepted prior-owner contents and error", async () => {
  panelStore
    .getState()
    .acceptInventory(authStore.getState().playerId!, "1", [{ id: "private_A" } as never]);
  panelStore.getState().setInventoryRefreshError("A error");
  await authStore.getState().setAuthenticated("token-B", "account-B", "B");
  expect(panelStore.getState().inventory).toEqual([]);
  expect(panelStore.getState().inventoryRefreshError).toBeNull();
});

test.each(["loading", "unauthenticated"] as const)(
  "leaving authentication for %s clears accepted data without a player-id change",
  (phase) => {
    panelStore
      .getState()
      .acceptInventory(authStore.getState().playerId!, "1", [{ id: "private_A" } as never]);
    panelStore.getState().setInventoryRefreshError("A error");
    authStore.setState({ phase });
    expect(panelStore.getState().inventory).toEqual([]);
    expect(panelStore.getState().inventoryRefreshError).toBeNull();
  },
);

test("newer GET advances after an intervening agent update", async () => {
  panelStore.getState().openPanel();
  await mount();
  await flush(() => panelStore.getState().acceptInventory("A", "1", [{ id: "agent" } as never]));
  await flush(() => requests[0].resolve(snapshot("newer-http", "A", "2")));
  expect(panelStore.getState().inventory[0]?.id).toBe("newer-http");
  expect(panelStore.getState().inventoryRevision).toBe("2");
  expect(requests).toHaveLength(1);
});
