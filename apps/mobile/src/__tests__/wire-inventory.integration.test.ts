import { checkPacketClosure, expectReceiptRefusal } from "./wire-replay";
import { fileURLToPath } from "node:url";
import { beforeEach, expect, jest, mock, spyOn, test } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";
import { createElement } from "react";
import { FlatList } from "react-native";
import { act, create, type ReactTestRenderer } from "react-test-renderer";
import {
  applyInventorySnapshot,
  applyMutationInventory,
  inventoryRequestContext,
  parseHttpInventory,
} from "@/audio/inventory-refresh";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { panelStore, type InventoryItem } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { sessionStore } from "@/stores/session-store";
import { encode, resetStores } from "./use-game-events.helpers";

void mock.module("@/components/cached-image", () => ({ CachedImage: () => null }));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const { InventoryPanel } = await import("@/components/hud/panels/inventory-panel");
const { handleGameEventMessage } = await import("@/audio/game-event-handler");
const capture = Bun.spawnSync(
  [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "apps/agent",
    "python",
    "apps/agent/tests/wire_inventory_packets.py",
  ],
  {
    cwd: fileURLToPath(new URL("../../../..", import.meta.url)),
    env: { ...process.env, PYTHONPATH: "apps/agent", ALLOW_PAID_TESTS: "", REQUIRE_REAL_LLM: "" },
  },
);
if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());

type Projection = {
  player_id: string;
  inventory_revision: string;
  inventory: Record<string, unknown>[];
};
type Envelope = Projection & { character?: Record<string, unknown> };
const { rest, update, hydration, mutation } = JSON.parse(capture.stdout.toString()) as {
  rest: Projection;
  update: string;
  hydration: string;
  mutation: Projection;
};
const owner = rest.player_id;
const agent = new Participant(
  "agent",
  "dm",
  undefined,
  undefined,
  undefined,
  undefined,
  ParticipantKind.AGENT,
);
const send = (payload: Uint8Array) => handleGameEventMessage({ from: agent, payload });
const sendCapture = (packet: string) => send(new TextEncoder().encode(packet));

beforeEach(() => {
  resetStores();
  authStore.setState({ playerId: owner, token: "fixture", phase: "authenticated" });
});

function panelItems(): InventoryItem[] {
  let tree!: ReactTestRenderer;
  act(() => {
    tree = create(createElement(InventoryPanel));
  });
  try {
    return tree.root.findByType(FlatList).props.data as InventoryItem[];
  } finally {
    act(() => tree.unmount());
  }
}

test("REST and the real agent update fill the inventory panel with the same stacks", () => {
  applyInventorySnapshot(parseHttpInventory(rest, owner));
  const items = panelItems();
  expect<unknown>(
    items.map(({ id, quantity, equipped, tainted, stolen_from, imageUrl }) => [
      id,
      quantity,
      equipped,
      tainted,
      stolen_from,
      imageUrl,
    ]),
  ).toEqual(
    rest.inventory.map(({ id, slot_info, tainted, stolen_from, image_url }) => {
      const slot = slot_info as { quantity?: number; equipped?: boolean };
      return [id, slot.quantity ?? 1, slot.equipped ?? false, tainted, stolen_from, image_url];
    }),
  );
  expect(items.find((item) => item.type === "material")?.imageUrl).toBeUndefined();
  expect(items.find((item) => item.id === "enchanted_stone")?.rarity).toBe("rare");
  expect(items.find((item) => item.id === "crystal_flask")).toMatchObject({
    quantity: 1,
    equipped: false,
    stolen_from: null,
  });
  expect<unknown>(items.map((item) => [item.id, item.name, item.type])).toEqual(
    rest.inventory.map((row) => [row.id, row.name, row.type]),
  );
  expect(items.find((item) => item.equipped)?.imageUrl).toBe("/api/assets/images/item_shortsword");
  expect(items.find((item) => item.tainted)).toMatchObject({ quantity: 5, stolen_from: null });
  expect(items.find((item) => item.stolen_from === "")?.quantity).toBe(3);
  expect(panelStore.getState().inventoryRevision).toBe("9007199254740992");
  panelStore.getState().resetInventory(owner);
  sendCapture(update);
  expect(panelItems()).toEqual(items);
  expect(panelStore.getState().inventoryRevision).toBe(rest.inventory_revision);
  expect(panelStore.getState().inventoryOwner).toBe(owner);
});

test("initial hydration and reconnect accept scoped inventory, then a newer activity response wins", () => {
  authStore.setState({ playerId: null, token: null });
  sendCapture(hydration);
  expect(panelStore.getState().inventoryRevision).toBe(rest.inventory_revision);
  authStore.setState({ playerId: owner, token: "fixture" });
  sendCapture(hydration);
  expect(panelStore.getState().inventoryRevision).toBe(rest.inventory_revision);
  const context = inventoryRequestContext();
  applyMutationInventory(mutation, context, true);
  expect(panelStore.getState().inventoryRevision).toBe("9007199254740993");
  const newer = panelStore.getState().inventory;
  expect(newer).toHaveLength(mutation.inventory.length);
  expect(newer.find((item) => item.type === "material")?.quantity).toBe(1);
  sendCapture(update);
  expect(panelStore.getState().inventory).toBe(newer);
});

function missingSlot<T extends Projection>(projection: T): T {
  const malformed = structuredClone(projection);
  delete malformed.inventory[0].slot_info;
  return malformed;
}
const schema = "wire/inventory_snapshot.schema.json";
const diagnostic = `${schema}: /inventory/0: must have required property 'slot_info'`;

test.each([
  ["inventory update", update],
  ["session initialization", hydration],
])("%s refuses a missing slot before writing any store", (_, packet) => {
  applyInventorySnapshot(parseHttpInventory(rest, owner));
  const before = [
    panelStore.getState(),
    characterStore.getState(),
    portraitStore.getState(),
    sessionStore.getState(),
  ];
  const event = missingSlot(JSON.parse(packet) as Envelope);
  if (event.character) event.character.name = "Rejected character";
  else event.inventory_revision = mutation.inventory_revision;
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    send(encode(event));
    expect(error).toHaveBeenCalledWith(expect.any(String), diagnostic);
    expect([
      panelStore.getState(),
      characterStore.getState(),
      portraitStore.getState(),
      sessionStore.getState(),
    ]).toEqual(before);
  } finally {
    error.mockRestore();
  }
});

test("GET parsing throws the schema diagnostic for a missing slot", () => {
  expect(() => parseHttpInventory(missingSlot(rest), owner)).toThrow(diagnostic);
});

test("activity application throws before changing inventory or refresh feedback for a missing slot", () => {
  applyInventorySnapshot(parseHttpInventory(rest, owner));
  panelStore.getState().setInventoryRefreshError("Previous refresh failed");
  const before = panelStore.getState();
  expect(() =>
    applyMutationInventory(missingSlot(mutation), inventoryRequestContext(), true),
  ).toThrow(diagnostic);
  expect(panelStore.getState()).toBe(before);
});

test("SESSION_INIT with a local character and a foreign inventory owner leaves hydration untouched", () => {
  sendCapture(hydration);
  const before = [
    panelStore.getState(),
    characterStore.getState(),
    portraitStore.getState(),
    sessionStore.getState(),
  ];
  const event = JSON.parse(hydration) as Envelope;
  event.character!.name = "Rejected character";
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    send(
      encode({ ...event, player_id: "foreign", inventory_revision: mutation.inventory_revision }),
    );
    expect(error).toHaveBeenCalledWith(
      `[game-events] session_init inventory owner foreign does not match recipient ${owner}`,
    );
  } finally {
    error.mockRestore();
  }
  expect([
    panelStore.getState(),
    characterStore.getState(),
    portraitStore.getState(),
    sessionStore.getState(),
  ]).toEqual(before);
  expect(() => parseHttpInventory({ ...rest, player_id: "foreign" }, owner)).toThrow(
    "owner does not match local player",
  );
});

test("SESSION_INIT with a non-array inventory refuses the entire envelope", () => {
  sendCapture(hydration);
  const before = characterStore.getState();
  const event = JSON.parse(hydration) as Envelope;
  event.character!.name = "Rejected character";
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    send(encode({ ...event, inventory: null }));
    expect(characterStore.getState()).toBe(before);
    expect(error).toHaveBeenCalledWith(expect.any(String), `${schema}: /inventory: must be array`);
  } finally {
    error.mockRestore();
  }
});

test.each(["id", "name", "type", "tainted", "stolen_from"])(
  "GET requires %s so the panel cannot silently substitute a default",
  (field) => {
    const invalid = structuredClone(rest);
    delete invalid.inventory[0][field];
    expect(() => parseHttpInventory(invalid, owner)).toThrow(
      `${schema}: /inventory/0: must have required property '${field}'`,
    );
  },
);

test.each([
  ["id", 10, "string"],
  ["name", 10, "string"],
  ["type", 10, "string"],
  ["tainted", "true", "boolean"],
  ["stolen_from", 10, "string,null"],
  ["image_url", 10, "string"],
  ["rarity", 10, "equal to one of the allowed values"],
  ["description", 10, "string"],
  ["weight", "2", "number"],
  ["effects", {}, "array"],
  ["lore", 10, "string"],
  ["value_base", "2", "number"],
] as const)("GET refuses a mistyped %s instead of displaying a default", (field, value, type) => {
  const invalid = structuredClone(rest);
  invalid.inventory[0][field] = value;
  expect(() => parseHttpInventory(invalid, owner)).toThrow(
    `${schema}: /inventory/0/${field}: must be ${type}`,
  );
});

test("GET refuses a null slot instead of displaying the default quantity and equipment state", () => {
  const invalid = structuredClone(rest);
  invalid.inventory[0].slot_info = null;
  expect(() => parseHttpInventory(invalid, owner)).toThrow(
    `${schema}: /inventory/0/slot_info: must be object`,
  );
});

test("GET refuses an absent revision before the first snapshot can bind the cache", () => {
  const { inventory_revision: _revision, ...invalid } = rest;
  expect(() => parseHttpInventory(invalid, owner)).toThrow(
    `${schema}: /: must have required property 'inventory_revision'`,
  );
});

test.each([
  ["quantity", "2", "must be number"],
  ["quantity", 0, "must be > 0"],
  ["equipped", "true", "must be boolean"],
] as const)("GET refuses an invalid slot %s (%j)", (field, value, message) => {
  const invalid = structuredClone(rest);
  const slot = invalid.inventory[0].slot_info as Record<string, unknown>;
  slot[field] = value;
  expect(() => parseHttpInventory(invalid, owner)).toThrow(
    `${schema}: /inventory/0/slot_info/${field}: ${message}`,
  );
});

test.each([
  [9007199254740992, "must be string"],
  ["09007199254740992", "must match pattern"],
  ["9007199254740992\n", "must match pattern"],
] as const)("GET refuses a revision with invalid representation (%j)", (revision, message) => {
  expect(() => parseHttpInventory({ ...rest, inventory_revision: revision }, owner)).toThrow(
    `${schema}: /inventory_revision: ${message}`,
  );
});

const unknownRarity = "outside-item-vocabulary";
const malformedRarity = JSON.parse(update) as Envelope;
malformedRarity.inventory[0].rarity = unknownRarity;
const [rarityRefusal] = checkPacketClosure(["inventory_updated"], [update], owner, [
  malformedRarity,
]);

test("an inventory update refuses an unlisted rarity at publish and receipt", () => {
  expect(rarityRefusal.error).toContain(
    `${schema}: /inventory/0/rarity: '${unknownRarity}' is not one of`,
  );
  expect(rarityRefusal).toMatchObject({ bus: 0, room: 0 });
  jest.useFakeTimers();
  try {
    expectReceiptRefusal(
      "inventory_updated",
      JSON.stringify(malformedRarity),
      `${schema}: /inventory/0/rarity: must be equal to one of the allowed values`,
    );
  } finally {
    jest.useRealTimers();
  }
});
