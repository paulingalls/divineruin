import { expect } from "bun:test";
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
