import type { GameEvent } from "@divineruin/shared/wire/game_event";
import envelope from "../../../../schema/wire/game_event.schema.json";
import { _getMusicState, _getState, _resetForTesting } from "@/audio/music-player";
import { activePlayerCount, releaseAllPlayers } from "@/audio/sfx-player";
import { mockPlayers } from "./audio-player.mock";
import { expect, jest, spyOn, test } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { sessionStore } from "@/stores/session-store";
import { transcriptStore } from "@/stores/transcript-store";
import { resetStores, SAMPLE_CHARACTER } from "./use-game-events.helpers";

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

export function replay(raw: string) {
  handleGameEventMessage({ from: agent, payload: new TextEncoder().encode(raw) });
}

export function startReplay(playerId: string) {
  resetStores();
  transcriptStore.getState().clear();
  replay(
    JSON.stringify({
      type: "session_init",
      character: { player_id: playerId, name: "Kael", class: "warrior", gold: 50 },
    }),
  );
  characterStore.getState().setCharacter({ ...SAMPLE_CHARACTER, playerId });
  characterStore.getState().updateDivineFavor(7, 70);
  authStore.setState({ playerId });
}

export function snapshotStores() {
  return stores.map((store) => store.getState());
}

export function expectUnchanged(before: ReturnType<typeof snapshotStores>) {
  stores.forEach((store, index) => expect(store.getState()).toBe(before[index]));
}

export function runPython(file: string, stdin?: string): unknown {
  const capture = Bun.spawnSync(
    ["uv", "run", "--no-sync", "--project", "apps/agent", "python", `apps/agent/tests/${file}.py`],
    {
      cwd: new URL("../../../..", import.meta.url).pathname,
      env: { ...process.env, PYTHONPATH: "apps/agent", ALLOW_PAID_TESTS: "", REQUIRE_REAL_LLM: "" },
      stdin: stdin === undefined ? undefined : new TextEncoder().encode(stdin),
    },
  );
  if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());
  return JSON.parse(capture.stdout.toString());
}

export function eventGroup(group: string): string[] {
  return Object.values(envelope.$defs).flatMap((definition) =>
    "properties" in definition &&
    "allOf" in definition &&
    definition.allOf.some(
      (rule) => "$ref" in rule && rule.$ref.startsWith(`events/${group}.schema.json#`),
    )
      ? [definition.properties.type.const]
      : [],
  );
}

type Refusal = { error: string | null; bus: number; room: number };

export function expectReceiptRefusal(type: string, raw: string, diagnostic: string) {
  const storesBefore = snapshotStores();
  const effects = () => ({
    music: _getMusicState(),
    musicPlayer: _getState(),
    sfx: activePlayerCount(),
    players: mockPlayers.length,
    timers: jest.getTimerCount(),
  });
  const effectsBefore = effects();
  const error = spyOn(console, "error").mockImplementation(() => {});
  try {
    replay(raw);
    expect(error).toHaveBeenCalledWith(`[game-events] Invalid ${type}:`, diagnostic);
    expectUnchanged(storesBefore);
    expect(effects()).toEqual(effectsBefore);
  } finally {
    error.mockRestore();
  }
}

export function checkPacketClosure(
  types: string[],
  captures: string[],
  playerId: string,
  otherRefusals: Record<string, unknown>[] = [],
) {
  const rows = types.map((type) => {
    const raw = captures.find((capture) => (JSON.parse(capture) as GameEvent).type === type);
    if (raw === undefined) throw new Error(`No producer packet for ${type}`);
    const packet = JSON.parse(raw) as GameEvent;
    const recipient = packet.player_id ?? packet.caster_id;
    return {
      type,
      raw,
      recipient: typeof recipient === "string" ? recipient : playerId,
      edited: { ...packet, wire_extra_probe: true },
    };
  });
  const { direct } = runPython(
    "wire_combat_event_packets",
    JSON.stringify([...rows.map(({ edited }) => edited), ...otherRefusals]),
  ) as {
    direct: Refusal[];
  };
  rows.forEach(({ type, raw, recipient, edited }, index) => {
    test(`captured ${type} refuses an extra key at publication and receipt`, () => {
      jest.useFakeTimers();
      const error = spyOn(console, "error").mockImplementation(() => {});
      try {
        startReplay(recipient);
        replay(raw);
        expect(error).not.toHaveBeenCalled();
        expectReceiptRefusal(
          type,
          JSON.stringify(edited),
          "wire/game_event.schema.json: /: must NOT have unevaluated properties",
        );
        expect(direct[index]).toMatchObject({
          error:
            "wire/game_event.schema.json: /: Unevaluated properties are not allowed ('wire_extra_probe' was unexpected)",
          bus: 0,
          room: 0,
        });
      } finally {
        error.mockRestore();
        _resetForTesting();
        releaseAllPlayers();
        jest.useRealTimers();
      }
    });
  });
  return direct.slice(rows.length);
}
