import type { InventorySnapshot } from "@divineruin/shared/wire/inventory_snapshot";
import { Participant, ParticipantKind } from "livekit-client";
import { test, expect, beforeEach } from "bun:test";
import {
  type DataChannelEvent,
  parseGameEvent,
  MAX_EVENT_PAYLOAD_BYTES,
} from "@/audio/game-event-parsing";
import { panelStore, createPanelStore } from "@/stores/panel-store";
import { encode, resetStores } from "./use-game-events.helpers";

beforeEach(resetStores);

test("parseGameEvent returns null for malformed JSON", () => {
  const payload = new TextEncoder().encode("not json{{{");
  expect(parseGameEvent(payload)).toBeNull();
});

test("parseGameEvent returns null for non-object JSON", () => {
  const payload = new TextEncoder().encode('"just a string"');
  expect(parseGameEvent(payload)).toBeNull();
});

test("parseGameEvent rejects payload over 1 MB", () => {
  const data = { type: "world_event", event_id: "" };
  data.event_id = "x".repeat(MAX_EVENT_PAYLOAD_BYTES + 1 - encode(data).length);
  const encoded = encode(data);
  expect(encoded.length).toBe(MAX_EVENT_PAYLOAD_BYTES + 1);
  expect(parseGameEvent(encoded)).toBeNull();
});

test("parseGameEvent accepts payload at exactly 1 MB", () => {
  const data = { type: "world_event", event_id: "" };
  data.event_id = "x".repeat(MAX_EVENT_PAYLOAD_BYTES - encode(data).length);
  const encoded = encode(data);
  expect(encoded.length).toBe(MAX_EVENT_PAYLOAD_BYTES);
  expect(parseGameEvent(encoded)?.type).toBe("world_event");
});

type InventoryFixture = {
  owners: string[];
  initial_revisions: Record<string, string>;
  initial?: Record<string, InventorySnapshot["inventory"]>;
  sender?: { sid: string; identity: string; isAgent: boolean; kind: ParticipantKind };
  steps: {
    received: DataChannelEvent[];
    received_bytes?: number[][];
    expected: Record<string, InventorySnapshot["inventory"]>;
  }[];
};

test("committed inventory payloads reach independent consumers", async () => {
  const { applyInventorySnapshot } = await import("@/audio/inventory-refresh");
  const { parseInventoryItems } = await import("@/audio/game-event-parsing");
  const { handleGameEventMessage } = await import("@/audio/game-event-handler");
  const { authStore } = await import("@/stores/auth-store");
  const path = process.env.LIVE_MATERIAL_INVENTORY_FIXTURE;
  const fixture: InventoryFixture = path
    ? ((await Bun.file(path).json()) as InventoryFixture)
    : {
        owners: ["one", "two"],
        initial_revisions: { one: "0", two: "0" },
        steps: [
          {
            received: [
              {
                type: "inventory_updated",
                inventory_revision: "1",
                player_id: "one",
                inventory: [
                  {
                    id: "wolf_pelt",
                    name: "Wolf Pelt",
                    type: "material",
                    tainted: false,
                    stolen_from: null,
                    slot_info: { quantity: 2 },
                  },
                ],
              },
            ],
            expected: {
              one: [
                {
                  id: "wolf_pelt",
                  name: "Wolf Pelt",
                  type: "material",
                  tainted: false,
                  stolen_from: null,
                  slot_info: { quantity: 2 },
                },
              ],
              two: [],
            },
          },
        ],
      };
  if (path) {
    expect(fixture.sender?.isAgent).toBe(true);
    expect(Object.keys(fixture.initial ?? {}).sort()).toEqual([...fixture.owners].sort());
  }
  const consumers = [fixture.owners[0], fixture.owners[0], fixture.owners[1]].map((owner) => ({
    owner,
    store: createPanelStore(),
  }));
  for (const consumer of consumers) {
    consumer.store.getState().resetInventory(consumer.owner);
    consumer.store
      .getState()
      .acceptInventory(
        consumer.owner,
        fixture.initial_revisions[consumer.owner],
        parseInventoryItems(fixture.initial?.[consumer.owner] ?? []),
      );
  }
  const previous: Record<string, InventorySnapshot["inventory"]> = Object.fromEntries(
    fixture.owners.map((owner: string) => [owner, fixture.initial?.[owner] ?? []]),
  );
  const sender = new Participant(
    fixture.sender?.sid ?? "PA_unit_agent",
    fixture.sender?.identity ?? "unit-agent",
    undefined,
    undefined,
    undefined,
    undefined,
    fixture.sender?.kind ?? ParticipantKind.AGENT,
  );
  expect(sender.isAgent).toBe(true);
  for (const step of fixture.steps) {
    const decoded = (
      step.received_bytes ?? step.received.map((event) => Array.from(encode(event)))
    ).map((bytes) => {
      const event = parseGameEvent(new Uint8Array(bytes));
      expect(event).not.toBeNull();
      return event!;
    });
    if (path) {
      expect(step.received_bytes?.length).toBeGreaterThan(0);
      expect(decoded).toEqual(step.received);
    }
    for (const event of decoded) {
      expect(event.type).not.toBe("session_init");
      for (const consumer of consumers) {
        const before = consumer.store.getState().inventory;
        applyInventorySnapshot(event, consumer.owner, consumer.store);
        if (event.type === "inventory_updated" && event.player_id !== consumer.owner) {
          expect(consumer.store.getState().inventory).toEqual(before);
        }
      }
    }
    for (const consumer of consumers) {
      expect(
        consumer.store
          .getState()
          .inventory.map((item) => [
            item.id,
            item.name,
            item.type,
            item.rarity,
            item.quantity,
            item.stolen_from,
          ]),
      ).toEqual(
        step.expected[consumer.owner].map((item) => [
          item.id,
          item.name,
          item.type,
          item.rarity ?? "common",
          item.slot_info.quantity ?? 1,
          item.stolen_from,
        ]),
      );
      expect(consumer.store.getState().inventory).toEqual(
        parseInventoryItems(step.expected[consumer.owner]),
      );
    }
    for (const owner of fixture.owners) {
      authStore.setState({ playerId: owner });
      panelStore.getState().acceptInventory(owner, "0", parseInventoryItems(previous[owner]));
      for (const [index, event] of step.received.entries()) {
        const bytes = step.received_bytes?.[index];
        if (path && !bytes) throw new Error("Fixture omitted received game_events bytes");
        handleGameEventMessage({
          payload: bytes ? new Uint8Array(bytes) : encode(event),
          from: sender,
        });
      }
      expect(panelStore.getState().inventory).toEqual(parseInventoryItems(step.expected[owner]));
      previous[owner] = step.expected[owner];
      panelStore.getState().reset();
    }
  }
});
