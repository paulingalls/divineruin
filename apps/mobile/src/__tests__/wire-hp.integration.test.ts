import { checkPacketClosure } from "./wire-reward-replay";
import { fileURLToPath } from "node:url";
import { beforeEach, expect, spyOn, test } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";
import * as E from "@/audio/event-types";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { characterStore } from "@/stores/character-store";
import { encode, resetStores, SAMPLE_CHARACTER } from "./use-game-events.helpers";

const capture = Bun.spawnSync(
  [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "apps/agent",
    "python",
    "apps/agent/tests/wire_hp_packets.py",
  ],
  {
    cwd: fileURLToPath(new URL("../../../..", import.meta.url)),
    env: { ...process.env, PYTHONPATH: "apps/agent", ALLOW_PAID_TESTS: "", REQUIRE_REAL_LLM: "" },
  },
);
if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());
const heal = JSON.parse(capture.stdout.toString()) as {
  packet: string;
  playerId: string;
  receiptCurrent: number;
  committedCurrent: number;
};
const packet = JSON.parse(heal.packet) as Record<string, unknown>;
if (packet.type !== E.HP_CHANGED) throw new Error("Python did not publish hp_changed");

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
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: heal.playerId });
});

test("the committed healing potion packet updates all three HP values", () => {
  send(new TextEncoder().encode(heal.packet));

  expect(heal.receiptCurrent).toBe(heal.committedCurrent);
  expect(characterStore.getState().character).toMatchObject({
    hpCurrent: heal.receiptCurrent,
    hpMax: packet.max,
    tempHp: packet.temp_hp,
  });
});

test("a healing packet missing temp_hp is refused at the schema root", () => {
  const before = characterStore.getState().character;
  const incomplete = { ...packet };
  delete incomplete.temp_hp;
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    send(encode(incomplete));

    expect(characterStore.getState().character).toBe(before);
    expect(error).toHaveBeenCalledWith(
      "[game-events] Invalid hp_changed:",
      "wire/hp_changed.schema.json: /: must have required property 'temp_hp'",
    );
  } finally {
    error.mockRestore();
  }
});

checkPacketClosure([E.HP_CHANGED], [heal.packet], heal.playerId);
