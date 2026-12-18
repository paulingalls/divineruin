import { beforeEach, expect, spyOn, test } from "bun:test";
import { Participant, ParticipantKind } from "livekit-client";
import fixture from "../../../../packages/shared/fixtures/event_wire.json";
import { handleGameEventMessage } from "@/audio/game-event-handler";
import { authStore } from "@/stores/auth-store";
import { characterStore } from "@/stores/character-store";
import { hudStore } from "@/stores/hud-store";
import { panelStore } from "@/stores/panel-store";
import { portraitStore } from "@/stores/portrait-store";
import { sessionStore } from "@/stores/session-store";
import { transcriptStore } from "@/stores/transcript-store";
import { encode, resetStores, SAMPLE_CHARACTER } from "./use-game-events.helpers";

const packets: Record<string, { type: string; [key: string]: unknown }> = {
  tracker: fixture.events.temp_hp_combat_changed,
  shape: fixture.events.wild_shape_combat,
  shapeEnd: {
    type: "combat_ended",
    combat_id: "fight",
    outcome: "victory",
    xp_total: 22,
    wild_shape_ended: [{ actor_id: "player-1", form_id: "grey_wolf", reason: "combat_ended" }],
  },
  depleted: {
    ...fixture.events.temp_hp_combat_changed,
    wild_shape_ended: [{ actor_id: "player_1", form_id: "grey_wolf", reason: "beast_hp_depleted" }],
  },
  statusRemove: { type: "status_effect", action: "remove", effect_id: "mark" },
  dice: fixture.events.combat_attack_hit,
  start: {
    type: "combat_started",
    combat_id: "fight",
    encounter_id: "test",
    difficulty: "easy",
    initiative_order: [{ id: "hero", name: "Hero", roll: 12, total: 14 }],
  },
  status: {
    type: "status_effect",
    action: "add",
    effect_id: "mark",
    name: "Mark",
    category: "debuff",
  },
  resonance: { type: "resonance_changed", state: "overreach", caster_id: "player_1" },
  ward: fixture.events.veil_ward_changed,
  echo: { type: "hollow_echo_result", band: "whisper" },
};

const cases = [
  ["tracker", "combatUiUpdate", "/combatants/0/hpMax", undefined],
  ["tracker", "combatUiUpdate", "/combatants/0/hpMax", "large"],
  ["tracker", "combatUiUpdate", "/round", undefined],
  ["tracker", "combatUiUpdate", "/round", "first"],
  ["tracker", "combatUiUpdate", "/combatants", undefined],
  ["tracker", "combatUiUpdate", "/combatants", {}],
  ["tracker", "combatUiUpdate", "/combatants/0", null],
  ["tracker", "combatUiUpdate", "/combatants/0/id", undefined],
  ["tracker", "combatUiUpdate", "/combatants/0/id", 1],
  ["tracker", "combatUiUpdate", "/combatants/0/name", undefined],
  ["tracker", "combatUiUpdate", "/combatants/0/name", false],
  ["tracker", "combatUiUpdate", "/combatants/0/isAlly", undefined],
  ["tracker", "combatUiUpdate", "/combatants/0/isAlly", 1],
  ["tracker", "combatUiUpdate", "/combatants/0/yielded", undefined],
  ["tracker", "combatUiUpdate", "/combatants/0/yielded", "false"],
  ["tracker", "combatUiUpdate", "/combatants/0/hpCurrent", undefined],
  ["tracker", "combatUiUpdate", "/combatants/0/hpCurrent", null],
  ["tracker", "combatUiUpdate", "/combatants/0/tempHp", undefined],
  ["tracker", "combatUiUpdate", "/combatants/0/tempHp", "0"],
  ["tracker", "combatUiUpdate", "/combatants/0/isActive", undefined],
  ["tracker", "combatUiUpdate", "/combatants/0/isActive", 0],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions", undefined],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions", {}],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions/0", "stunned"],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions/0/type", undefined],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions/0/type", 0],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions/0/stacks", undefined],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions/0/stacks", 1.5],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions/0/source", undefined],
  ["tracker", "combatUiUpdate", "/combatants/2/conditions/0/source", null],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape", null],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/formId", undefined],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/formId", 1],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/name", undefined],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/name", ""],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/name", false],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/hpCurrent", undefined],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/hpCurrent", "11"],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/hpMax", undefined],
  ["shape", "combatUiUpdate", "/combatants/0/wildShape/hpMax", false],
  ["depleted", "combatUiUpdate", "/wild_shape_ended", {}],
  ["shapeEnd", "combatEnded", "/wild_shape_ended", {}],
  ["shapeEnd", "combatEnded", "/wild_shape_ended/0", null],
  ["shapeEnd", "combatEnded", "/wild_shape_ended/0/actor_id", undefined],
  ["shapeEnd", "combatEnded", "/wild_shape_ended/0/actor_id", 1],
  ["shapeEnd", "combatEnded", "/wild_shape_ended/0/form_id", undefined],
  ["shapeEnd", "combatEnded", "/wild_shape_ended/0/form_id", 1],
  ["shapeEnd", "combatEnded", "/wild_shape_ended/0/reason", undefined],
  ["shapeEnd", "combatEnded", "/wild_shape_ended/0/reason", 1],
  ["shapeEnd", "combatEnded", "/wild_shape_ended/0/carryover_damage", "0"],
  ["shapeEnd", "combatEnded", "/combat_id", undefined],
  ["shapeEnd", "combatEnded", "/combat_id", 1],
  ["shapeEnd", "combatEnded", "/outcome", undefined],
  ["shapeEnd", "combatEnded", "/outcome", 1],
  ["shapeEnd", "combatEnded", "/xp_total", undefined],
  ["shapeEnd", "combatEnded", "/xp_total", false],
  ["dice", "diceRoll", "/roll_type", undefined],
  ["dice", "diceRoll", "/roll_type", 1],
  ["dice", "diceRoll", "/roll", undefined],
  ["dice", "diceRoll", "/roll", "14"],
  ["dice", "diceRoll", "/modifier", undefined],
  ["dice", "diceRoll", "/modifier", "4"],
  ["dice", "diceRoll", "/total", undefined],
  ["dice", "diceRoll", "/total", "18"],
  ["dice", "diceRoll", "/success", "true"],
  ["dice", "diceRoll", "/dramatic", 1],
  ["dice", "diceRoll", "/narrative", null],
  ["start", "combatStarted", "/combat_id", undefined],
  ["start", "combatStarted", "/combat_id", 1],
  ["start", "combatStarted", "/encounter_id", undefined],
  ["start", "combatStarted", "/encounter_id", 1],
  ["start", "combatStarted", "/difficulty", undefined],
  ["start", "combatStarted", "/difficulty", "impossible"],
  ["start", "combatStarted", "/initiative_order", undefined],
  ["start", "combatStarted", "/initiative_order", {}],
  ["start", "combatStarted", "/initiative_order/0", null],
  ["start", "combatStarted", "/initiative_order/0/id", undefined],
  ["start", "combatStarted", "/initiative_order/0/id", 1],
  ["start", "combatStarted", "/initiative_order/0/name", undefined],
  ["start", "combatStarted", "/initiative_order/0/name", 1],
  ["start", "combatStarted", "/initiative_order/0/roll", undefined],
  ["start", "combatStarted", "/initiative_order/0/roll", "12"],
  ["start", "combatStarted", "/initiative_order/0/total", undefined],
  ["start", "combatStarted", "/initiative_order/0/total", "14"],
  ["status", "statusEffect", "/action", undefined],
  ["status", "statusEffect", "/action", "replace"],
  ["status", "statusEffect", "/effect_id", undefined],
  ["status", "statusEffect", "/effect_id", 1],
  ["status", "statusEffect", "/name", undefined],
  ["status", "statusEffect", "/name", 1],
  ["status", "statusEffect", "/category", undefined],
  ["status", "statusEffect", "/category", "neutral"],
  ["statusRemove", "statusEffect", "/effect_id", undefined],
  ["statusRemove", "statusEffect", "/effect_id", 1],
  ["resonance", "resonanceChanged", "/caster_id", undefined],
  ["resonance", "resonanceChanged", "/caster_id", 1],
  ["resonance", "resonanceChanged", "/state", undefined],
  ["resonance", "resonanceChanged", "/state", "overflowing"],
  ["ward", "veilWardChanged", "/active", undefined],
  ["ward", "veilWardChanged", "/active", 1],
  ["ward", "veilWardChanged", "/scope_kind", undefined],
  ["ward", "veilWardChanged", "/scope_kind", 1],
  ["ward", "veilWardChanged", "/scope_id", undefined],
  ["ward", "veilWardChanged", "/scope_id", 1],
  ["ward", "veilWardChanged", "/source", undefined],
  ["ward", "veilWardChanged", "/source", 1],
  ["ward", "veilWardChanged", "/caster_id", "raiser"],
  ["echo", "hollowEchoResult", "/band", undefined],
  ["echo", "hollowEchoResult", "/band", "roar"],
] as const;

const malformed = cases.map(([key, branch, path, value]) => {
  const packet = structuredClone(packets[key]);
  const parts = path.slice(1).split("/");
  const field = parts.pop()!;
  const parent = parts.reduce<Record<string, unknown>>(
    (object, part) => object[part] as Record<string, unknown>,
    packet,
  );
  if (value === undefined) delete parent[field];
  else parent[field] = value;
  // AJV places a missing property, and a discriminator tag fault, at the parent object;
  // Python's schema_diagnostics appends the property to the path.
  const parentPath = `/${parts.join("/")}`;
  const mobileIssue =
    branch === "statusEffect" && field === "action"
      ? `${parentPath}:`
      : value === undefined
        ? `${parentPath}: must have required property '${field}'`
        : `${path}:`;
  return { packet, branch, path, mobileIssue };
});

type Result = { error: string | null; bus: number; room: number; pending: number | null };

const capture = Bun.spawnSync(
  [
    "uv",
    "run",
    "--no-sync",
    "--project",
    "apps/agent",
    "python",
    "apps/agent/tests/wire_combat_event_packets.py",
  ],
  {
    cwd: new URL("../../../..", import.meta.url).pathname,
    env: { ...process.env, PYTHONPATH: "apps/agent", ALLOW_PAID_TESTS: "", REQUIRE_REAL_LLM: "" },
    stdin: new TextEncoder().encode(JSON.stringify(malformed.map(({ packet }) => packet))),
  },
);
if (capture.exitCode !== 0) throw new Error(capture.stderr.toString());
const results = JSON.parse(capture.stdout.toString()) as { direct: Result[]; buffered: Result };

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

beforeEach(() => {
  resetStores();
  characterStore.getState().setCharacter(SAMPLE_CHARACTER);
  authStore.setState({ playerId: SAMPLE_CHARACTER.playerId });
  sessionStore.getState().setCombat(true);
  hudStore.getState().setCombatState({
    round: fixture.events.temp_hp_combat_changed.round,
    combatants: fixture.events.temp_hp_combat_changed.combatants,
  });
});

test.each(malformed.map((row, index) => ({ ...row, result: results.direct[index] })))(
  "refuses combat payload %# before reaching consumers",
  ({ packet, branch, path, mobileIssue, result }) => {
    const before = stores.map((store) => store.getState());
    const log = spyOn(console, "error").mockImplementation(() => {});
    try {
      handleGameEventMessage({ from: agent, payload: encode(packet) });
      const schema = `wire/events/combat.schema.json#/$defs/${branch}`;
      expect(log).toHaveBeenCalledWith(
        `[game-events] Invalid ${packet.type}:`,
        expect.stringContaining(`${schema}: ${mobileIssue}`),
      );
      stores.forEach((store, index) => expect(store.getState()).toBe(before[index]));
      const { error, ...deliveries } = result;
      expect(error).toContain(`${schema}: ${path}:`);
      expect(deliveries).toEqual({ bus: 0, room: 0, pending: null });
    } finally {
      log.mockRestore();
    }
  },
);

test("the transaction buffer refuses an incomplete tracker before queuing it", () => {
  const { error, ...deliveries } = results.buffered;
  expect(error).toContain(
    "wire/events/combat.schema.json#/$defs/combatUiUpdate: /combatants/0/hpMax:",
  );
  expect(deliveries).toEqual({ bus: 0, room: 0, pending: 0 });
});
