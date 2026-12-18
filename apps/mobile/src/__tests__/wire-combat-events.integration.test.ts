import { runInNewContext } from "node:vm";
import { DEBUG_HTML } from "../../../server/src/debug-page";
import { checkPacketClosure, eventGroup } from "./wire-reward-replay";
import { expect, jest, test } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";
import type {
  CombatStarted,
  CombatUiUpdate,
  HollowEchoResult,
} from "@divineruin/shared/wire/game_event";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import { sessionStore } from "@/stores/session-store";
import { SAMPLE_CHARACTER } from "./use-game-events.helpers";
import "./wire-combat-refusals";

const capture = Bun.spawnSync(
  [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "apps/agent",
    "python",
    "apps/agent/tests/wire_combat_event_packets.py",
    "--fight",
  ],
  {
    cwd: new URL("../../../..", import.meta.url).pathname,
    env: { ...process.env, PYTHONPATH: "apps/agent", ALLOW_PAID_TESTS: "", REQUIRE_REAL_LLM: "" },
  },
);
if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());
const fight = JSON.parse(capture.stdout.toString()) as Record<
  | "playerId"
  | "casterId"
  | "condition"
  | "started"
  | "tracker"
  | "wardOn"
  | "wardOff"
  | "shaped"
  | "dice"
  | "depleted"
  | "ended"
  | "resonance"
  | "echo",
  string
>;
const agent = new Participant(
  "agent",
  "dm",
  undefined,
  undefined,
  undefined,
  undefined,
  ParticipantKind.AGENT,
);
const encoder = new TextEncoder();
const send = (packet: string) =>
  handleGameEventMessage({ from: agent, payload: encoder.encode(packet) });

test("seeded combat and casting packets drive the local HUD", () => {
  jest.useFakeTimers();
  try {
    characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId: fight.playerId });
    authStore.setState({ playerId: fight.playerId });
    const hudBefore = hudStore.getState();
    send(fight.resonance);
    expect(hudStore.getState()).toBe(hudBefore);

    authStore.setState({ playerId: fight.casterId });
    send(fight.resonance);
    expect(hudStore.getState().resonanceState).toBe("overreach");
    send(fight.echo);
    expect(hudStore.getState().overlays[0]).toMatchObject({
      type: "hollow_echo",
      payload: { band: (JSON.parse(fight.echo) as HollowEchoResult).band },
    });

    sessionStore.getState().setCombat(false);
    send(fight.started);
    expect(sessionStore.getState().inCombat).toBe(true);
    expect(sessionStore.getState().combatDifficulty).toBe(
      (JSON.parse(fight.started) as CombatStarted).difficulty,
    );
    send(fight.tracker);
    const { round, combatants } = JSON.parse(fight.tracker) as CombatUiUpdate;
    expect(hudStore.getState().combatState).toEqual({ round, combatants });
    expect(characterStore.getState().character).toMatchObject({
      hpCurrent: 100,
      hpMax: 100,
      tempHp: 2,
    });

    send(fight.wardOn);
    expect(hudStore.getState().veilWardActive).toBe(true);
    authStore.setState({ playerId: fight.playerId });
    send(fight.wardOff);
    expect(hudStore.getState().veilWardActive).toBe(false);

    send(fight.condition);
    expect(
      hudStore
        .getState()
        .combatState?.combatants.find((row) => row.id === "bandit_captain")
        ?.conditions.find((condition) => condition.type === "reactions_suppressed"),
    ).toMatchObject({ stacks: 1 });

    send(fight.shaped);
    expect(
      hudStore.getState().combatState?.combatants.find((row) => row.id === fight.playerId)
        ?.wildShape,
    ).toEqual({ formId: "grey_wolf", name: "Grey Wolf", hpCurrent: 11, hpMax: 11 });
    send(fight.dice);
    expect(hudStore.getState().overlays[0]).toMatchObject({
      type: "dice_result",
      payload: { roll: 20, rollType: "attack", success: true },
    });
    send(fight.depleted);
    expect(
      hudStore.getState().combatState?.combatants.find((row) => row.id === fight.playerId)
        ?.wildShape,
    ).toBeUndefined();
    send(fight.ended);
    expect(hudStore.getState().combatState).toBeNull();
    expect(sessionStore.getState().inCombat).toBe(false);
  } finally {
    jest.useRealTimers();
  }
});

const statusButton = DEBUG_HTML.match(/onclick="(send\(\{type:'status_effect'[^"]+)"/)?.[1];
if (!statusButton) throw new Error("Debug status effect button is missing");
let statusPacket: string[] = [];
runInNewContext(statusButton, {
  send: (packet: object) => {
    statusPacket = [JSON.stringify(packet)];
  },
});
checkPacketClosure(
  eventGroup("combat"),
  [
    fight.started,
    fight.ended,
    fight.tracker,
    fight.dice,
    fight.resonance,
    fight.wardOn,
    fight.echo,
    ...statusPacket,
  ],
  fight.playerId,
);
