import { checkPacketClosure } from "./wire-reward-replay";
import type { PatronSnapshot } from "@divineruin/shared/wire/patron_snapshot";
import { fileURLToPath } from "node:url";
import { beforeEach, expect, mock, spyOn, test } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";
import { Text } from "react-native";
import { act, create } from "react-test-renderer";
import type { ReactTestRenderer } from "react-test-renderer";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { sessionStore } from "@/stores/session-store";
import * as E from "@/audio/event-types";
import { encode, resetStores } from "./use-game-events.helpers";

void mock.module("@/components/cached-image", () => ({ CachedImage: () => null }));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
const { CharacterSheetPanel } = await import("@/components/hud/panels/character-sheet-panel");
const { handleGameEventMessage } = await import("@/audio/game-event-handler");

const capture = Bun.spawnSync(
  [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "apps/agent",
    "python",
    "apps/agent/tests/wire_patron_packets.py",
  ],
  {
    cwd: fileURLToPath(new URL("../../../..", import.meta.url)),
    env: {
      ...process.env,
      PYTHONPATH: "apps/agent",
      ALLOW_PAID_TESTS: "",
      REQUIRE_REAL_LLM: "",
    },
  },
);
if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());
const packets = JSON.parse(capture.stdout.toString()) as Partial<
  Record<string, [string, string[]]>
>;
function packet(name: string) {
  const captured = packets[name];
  if (!captured) throw new Error(`Python did not publish ${name}`);
  const [text, errors] = captured;
  return { bytes: new TextEncoder().encode(text), errors, event: JSON.parse(text) as unknown };
}

const initial = packet("initial");
const patronless = packet("patronless");
const update = packet("update");
const invalidRecharge = packet("invalidRecharge");
type Init = {
  character: { player_id: string; name: string };
  patron_revision: number;
  abilities: PatronSnapshot["abilities"];
};
const initialEvent = initial.event as Init;
const updateEvent = update.event as PatronSnapshot & { type: string };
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

beforeEach(() => {
  resetStores();
  authStore.setState({ playerId: initialEvent.character.player_id });
});

function sheetText(): string[] {
  let tree!: ReactTestRenderer;
  act(() => {
    tree = create(<CharacterSheetPanel />);
  });
  try {
    return tree.root
      .findAllByType(Text)
      .map((row) => row.children.filter((child) => typeof child === "string").join(""));
  } finally {
    act(() => tree.unmount());
  }
}

test("the real session projection supplies the patron sheet and Python admits the same fields", () => {
  expect(initial.errors).toEqual([]);
  send(initial.bytes);
  expect(sessionStore.getState().locationContext?.timeOfDay).toBe("morning");
  expect(initialEvent.patron_revision).toBeGreaterThan(0);
  expect(panelStore.getState().patronSnapshot?.patron_revision).toBe(initialEvent.patron_revision);
  expect(panelStore.getState().characterDetail?.abilities).toEqual(initialEvent.abilities);
  const visible = sheetText();
  expect(visible).toContain("Breakwater Call — Devoted — ready");
  expect(visible).toContain("Brindle’s Challenge — Exalted — locked");
  expect(visible).toContain("kaelen — 25/61");
});

test("a committed patron change reaches the character sheet via its targeted update", () => {
  expect(update.errors).toEqual([]);
  send(initial.bytes);
  send(update.bytes);
  expect(updateEvent.patron_revision).toBeGreaterThan(initialEvent.patron_revision);
  expect(panelStore.getState().patronSnapshot?.patron_revision).toBe(updateEvent.patron_revision);
  expect(panelStore.getState().characterDetail?.abilities).toEqual(updateEvent.abilities);
  const visible = sheetText();
  expect(visible).toContain("Breakwater Call — Devoted — spent");
  expect(visible).toContain("Brindle’s Challenge — Exalted — ready");
  expect(visible).toContain("kaelen — 46/61");
});

test("a patronless session replaces the previous sheet with null favor and no abilities", () => {
  expect(patronless.errors).toEqual([]);
  send(initial.bytes);
  authStore.setState({ playerId: (patronless.event as Init).character.player_id });
  send(patronless.bytes);
  expect(panelStore.getState().patronSnapshot).toMatchObject({
    player_id: (patronless.event as Init).character.player_id,
    divine_favor: null,
    abilities: [],
  });
  expect(panelStore.getState().characterDetail).toMatchObject({ divineFavor: null, abilities: [] });
});

test.each([
  [
    "unknown tier",
    "/abilities/0/tier",
    (row: Record<string, unknown>) => {
      row.tier = "Unknown";
    },
  ],
  [
    "missing reason",
    "/abilities/0",
    (row: Record<string, unknown>) => {
      delete row.reason;
    },
  ],
  [
    "wrong recharge",
    "/abilities/0/recharge",
    (row: Record<string, unknown>) => {
      row.recharge = "per_encounter";
    },
  ],
] as const)("the targeted update refuses %s before changing the sheet", (name, path, edit) => {
  send(initial.bytes);
  const before = panelStore.getState();
  const bad = structuredClone(updateEvent);
  const row: Record<string, unknown> = { ...bad.abilities[0] };
  edit(row);
  const edited = { ...bad, abilities: [row, ...bad.abilities.slice(1)] };
  if (name === "wrong recharge") {
    expect(invalidRecharge.event).toEqual(edited);
    expect(invalidRecharge.errors).toHaveLength(1);
    expect(invalidRecharge.errors[0]).toMatch(/^\/abilities\/0\/recharge:/);
  }
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    send(encode(edited));
    expect(panelStore.getState()).toBe(before);
    expect(error).toHaveBeenCalledWith(
      `[game-events] Invalid ${E.PATRON_ABILITIES_UPDATED}:`,
      expect.stringMatching(new RegExp(`^wire/patron_snapshot\\.schema\\.json: ${path}:`)),
    );
  } finally {
    error.mockRestore();
  }
});

test("an invalid session snapshot leaves session, character, panel and portraits untouched", () => {
  send(initial.bytes);
  const stores = [sessionStore, characterStore, panelStore, portraitStore] as const;
  const before = stores.map((store) => store.getState());
  const bad = structuredClone(initialEvent);
  bad.character.name = "Must not apply";
  const row: Record<string, unknown> = { ...bad.abilities[0], tier: "Unknown" };
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    send(encode({ ...bad, abilities: [row, ...bad.abilities.slice(1)] }));
    stores.forEach((store, index) => expect(store.getState()).toBe(before[index]));
    expect(error).toHaveBeenCalledWith(
      `[game-events] Invalid ${E.SESSION_INIT}:`,
      expect.stringMatching(/^wire\/patron_snapshot\.schema\.json: \/abilities\/0\/tier:/),
    );
  } finally {
    error.mockRestore();
  }
});

checkPacketClosure(
  ["patron_abilities_updated"],
  [new TextDecoder().decode(update.bytes)],
  initialEvent.character.player_id,
);
