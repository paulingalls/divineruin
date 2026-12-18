import { expect, spyOn, test } from "bun:test";
import { captured, roomPacket } from "./wire-reward-capture";
import { hudStore } from "@/stores/hud-store";
import {
  expectUnchanged,
  replay,
  runPython,
  snapshotStores,
  startReplay,
} from "./wire-reward-replay";

const allRewards = [...captured.victory, ...captured.quest, captured.purchase];
const packets = {
  xpAwarded: roomPacket(allRewards, "xp_awarded", captured.hero).event,
  currencyGained: roomPacket(allRewards, "currency_gained", captured.hero).event,
  currencySpent: roomPacket(allRewards, "currency_spent").event,
  itemAcquired: roomPacket(allRewards, "item_acquired", captured.hero).event,
  questUpdated: roomPacket(allRewards, "quest_updated").event,
  specializationChoice: roomPacket(allRewards, "specialization_choice", captured.hero).event,
  divineFavorChanged: roomPacket(allRewards, "divine_favor_changed", captured.hero).event,
};

const cases = [
  ["xpAwarded", "/amount", undefined],
  ["xpAwarded", "/amount", "112"],
  ["xpAwarded", "/new_xp", undefined],
  ["xpAwarded", "/new_xp", "1012"],
  ["xpAwarded", "/new_level", undefined],
  ["xpAwarded", "/new_level", "4"],
  ["xpAwarded", "/leveled_up", undefined],
  ["xpAwarded", "/leveled_up", "false"],
  ["xpAwarded", "/player_id", 1],
  ["currencyGained", "/amount", undefined],
  ["currencyGained", "/amount", "3"],
  ["currencyGained", "/player_id", undefined],
  ["currencyGained", "/player_id", 1],
  ["currencyGained", "/new_balance", undefined],
  ["currencyGained", "/new_balance", "3"],
  ["currencySpent", "/new_balance", "3"],
  ["itemAcquired", "/player_id", 1],
  ["itemAcquired", "/name", undefined],
  ["itemAcquired", "/name", 1],
  ["itemAcquired", "/description", undefined],
  ["itemAcquired", "/description", 1],
  ["itemAcquired", "/rarity", undefined],
  ["itemAcquired", "/rarity", "mythic"],
  ["itemAcquired", "/stats", []],
  ["itemAcquired", "/image_url", 1],
  ["questUpdated", "/quest_name", undefined],
  ["questUpdated", "/quest_name", 1],
  ["questUpdated", "/objective", undefined],
  ["questUpdated", "/objective", 1],
  ["questUpdated", "/completed", "true"],
  ["questUpdated", "/status", 1],
  ["questUpdated", "/stage_name", 1],
  ["questUpdated", "/quest_id", 1],
  ["questUpdated", "/new_stage", "7"],
  ["specializationChoice", "/milestone_id", undefined],
  ["specializationChoice", "/milestone_id", 1],
  ["specializationChoice", "/milestone_id", "bad id"],
  ["specializationChoice", "/player_id", undefined],
  ["specializationChoice", "/player_id", 1],
  ["specializationChoice", "/options", undefined],
  ["specializationChoice", "/options", {}],
  ["specializationChoice", "/options", []],
  ["specializationChoice", "/options/0", null],
  ["specializationChoice", "/options/0/id", undefined],
  ["specializationChoice", "/options/0/id", 1],
  ["specializationChoice", "/options/0/id", "bad id"],
  ["specializationChoice", "/options/0/name", undefined],
  ["specializationChoice", "/options/0/name", 1],
  ["specializationChoice", "/options/0/name", ""],
  ["specializationChoice", "/options/0/description", undefined],
  ["specializationChoice", "/options/0/description", 1],
  ["specializationChoice", "/options/0/description", ""],
  ["divineFavorChanged", "/player_id", 1],
  ["divineFavorChanged", "/new_level", undefined],
  ["divineFavorChanged", "/new_level", "12"],
  ["divineFavorChanged", "/max", undefined],
  ["divineFavorChanged", "/max", "100"],
  ["divineFavorChanged", "/amount", undefined],
  ["divineFavorChanged", "/amount", "2"],
  ["divineFavorChanged", "/patron_id", undefined],
  ["divineFavorChanged", "/patron_id", 1],
] as const;

const malformed = cases.map(([branch, path, value]) => {
  const packet = structuredClone(packets[branch]) as Record<string, unknown>;
  const parts = path.slice(1).split("/");
  const field = parts.pop()!;
  const parent = parts.reduce<Record<string, unknown>>(
    (object, part) => object[part] as Record<string, unknown>,
    packet,
  );
  if (value === undefined) delete parent[field];
  else parent[field] = value;
  const parentPath = `/${parts.join("/")}`;
  const mobileIssue =
    value === undefined ? `${parentPath}: must have required property '${field}'` : `${path}:`;
  return { packet, type: packets[branch].type, branch, path, mobileIssue };
});

const results = runPython(
  "wire_combat_event_packets",
  JSON.stringify(malformed.map(({ packet }) => packet)),
) as {
  direct: { error: string | null; bus: number; room: number; pending: number | null }[];
};

test.each(malformed.map((row, index) => ({ ...row, result: results.direct[index] })))(
  "mobile refuses $branch $path before changing stores",
  ({ packet, type, branch, mobileIssue }) => {
    startReplay(typeof packet.player_id === "string" ? packet.player_id : "wire-player");
    const hud = hudStore.getState();
    hud.pushOverlay("xp_toast", { xpGained: 12 });
    hud.setActiveObjective({ questName: "Prior quest", objective: "Find the tower", updatedAt: 1 });
    hud.setSpecializationChoice({
      milestoneId: "prior_fork",
      options: [{ id: "prior_choice", name: "Prior choice", description: "Already offered." }],
    });
    const before = snapshotStores();
    const log = spyOn(console, "error").mockImplementation(() => {});
    try {
      replay(JSON.stringify(packet));
      expectUnchanged(before);
      expect(log).toHaveBeenCalledWith(
        `[game-events] Invalid ${type}:`,
        expect.stringContaining(`wire/events/rewards.schema.json#/$defs/${branch}: ${mobileIssue}`),
      );
    } finally {
      log.mockRestore();
    }
  },
);

test.each(malformed.map((row, index) => ({ ...row, result: results.direct[index] })))(
  "Python refuses $branch $path before publication",
  ({ branch, path, result }) => {
    const { error, ...deliveries } = result;
    expect(error).toContain(`wire/events/rewards.schema.json#/$defs/${branch}: ${path}:`);
    expect(deliveries).toEqual({ bus: 0, room: 0, pending: null });
  },
);
