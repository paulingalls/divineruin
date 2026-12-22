import "./wire-reward-refusals";
import { afterEach, beforeEach, expect, jest, spyOn, test } from "bun:test";
import { characterStore } from "@/stores/character-store";
import { hudStore, type OverlayType } from "@/stores/hud-store";
import { panelStore } from "@/stores/panel-store";
import { captured, roomPacket } from "./wire-reward-capture";
import {
  expectUnchanged,
  replay,
  snapshotStores,
  startReplay,
  checkPacketClosure,
  eventGroup,
} from "./wire-replay";

function overlay(type: OverlayType) {
  const entry = hudStore.getState().overlays.findLast((row) => row.type === type);
  if (!entry) throw new Error(`Missing ${type} overlay`);
  return entry.payload;
}

beforeEach(() => {
  jest.useFakeTimers();
  startReplay(captured.hero);
});

afterEach(() => jest.useRealTimers());

test("victory XP, loot, coin, and the judged combat deed reach the local HUD", () => {
  const item = roomPacket(captured.victory, "item_acquired", captured.hero);
  replay(item.raw);
  expect(overlay("item_acquired")).toEqual({
    name: item.event.name,
    description: item.event.description,
    rarity: item.event.rarity,
    stats: item.event.stats,
    image_url: item.event.image_url,
  });

  const coin = roomPacket(captured.victory, "currency_gained", captured.hero);
  replay(coin.raw);
  expect(panelStore.getState().characterDetail?.gold).toBe(coin.event.new_balance);

  const xp = roomPacket(captured.victory, "xp_awarded", captured.hero);
  replay(xp.raw);
  expect(characterStore.getState().character).toMatchObject({
    xp: xp.event.new_xp,
    level: xp.event.new_level,
  });
  expect(overlay("xp_toast")).toEqual({ xpGained: xp.event.amount });

  const favor = roomPacket(captured.victory, "divine_favor_changed", captured.hero);
  expectFavor(favor);
});

function expectFavor(favor: ReturnType<typeof roomPacket<"divine_favor_changed">>) {
  replay(favor.raw);
  expect(characterStore.getState().divineFavorLevel).toBe(favor.event.new_level);
  expect(characterStore.getState().divineFavorMax).toBe(favor.event.max);
  expect(overlay("divine_favor")).toEqual({
    amount: favor.event.amount,
    newLevel: favor.event.new_level,
    patronId: favor.event.patron_id,
  });
}

test("quest settlement updates the panel and objective, then shows the L5 fork", () => {
  const steps = captured.quest.filter(
    (raw) => (JSON.parse(raw) as { type: string }).type === "quest_updated",
  );
  expect(steps).toHaveLength(2);
  const active = roomPacket([steps[0]], "quest_updated");
  const completed = roomPacket([steps[1]], "quest_updated");
  const stages = Array.from({ length: 8 }, (_, index) => ({
    id: `fixture_lamp_round_${index + 1}`,
    name: `Stage ${index}`,
    objective: active.event.objective,
    completed: index < 6,
  }));
  panelStore.getState().setQuests([
    {
      questId: active.event.quest_id!,
      questName: active.event.quest_name,
      currentStage: 6,
      stages,
      hints: [],
      status: "active",
    },
  ]);

  replay(active.raw);
  expect(overlay("quest_update")).toEqual({
    questName: active.event.quest_name,
    objective: active.event.objective,
    status: active.event.status,
    stageName: active.event.stage_name,
  });
  expect(hudStore.getState().activeObjective).toMatchObject({
    questName: active.event.quest_name,
    objective: active.event.objective,
  });
  const advanced = panelStore.getState().quests[0];
  expect(advanced.currentStage).toBe(active.event.new_stage!);
  expect(advanced.stages.map(({ completed }) => completed)).toEqual([
    true,
    true,
    true,
    true,
    true,
    true,
    true,
    false,
  ]);

  const xp = roomPacket(captured.quest, "xp_awarded", captured.hero);
  replay(xp.raw);
  expect(characterStore.getState().character).toMatchObject({ xp: xp.event.new_xp, level: 5 });
  expect(overlay("level_up")).toEqual({
    xpGained: xp.event.amount,
    newLevel: 5,
    className: "warrior",
  });
  expect(hudStore.getState().specializationChoice).toBeNull();

  const choice = roomPacket(captured.quest, "specialization_choice", captured.hero);
  replay(choice.raw);
  expect(hudStore.getState().specializationChoice).toEqual({
    milestoneId: choice.event.milestone_id,
    options: choice.event.options,
  });
  expectFavor(roomPacket(captured.quest, "divine_favor_changed", captured.hero));

  replay(completed.raw);
  expect(overlay("quest_update")).toMatchObject({
    questName: completed.event.quest_name,
    objective: completed.event.objective,
    status: "completed",
  });
  expect(hudStore.getState().activeObjective).toBeNull();
  expect(panelStore.getState().quests[0]).toMatchObject({ status: "completed", currentStage: 8 });
  expect(panelStore.getState().quests[0].stages.every(({ completed }) => completed)).toBe(true);
});

test("another seat's XP, loot, coin, favor, and fork leave this seat unchanged", () => {
  const before = snapshotStores();
  const teammate = [
    roomPacket(captured.victory, "xp_awarded", captured.guest),
    roomPacket(captured.victory, "currency_gained", captured.guest),
    roomPacket(captured.victory, "item_acquired", captured.guest),
    roomPacket(captured.victory, "divine_favor_changed", captured.guest),
    roomPacket(captured.quest, "specialization_choice", captured.guest),
  ];
  for (const { raw } of teammate) {
    replay(raw);
    expectUnchanged(before);
  }
});

test("purchase debit reaches only the buyer's initialized purse", () => {
  const spend = roomPacket([captured.purchase], "currency_spent");
  const before = snapshotStores();
  replay(spend.raw);
  expectUnchanged(before);
  startReplay(spend.event.player_id);
  replay(spend.raw);
  expect(panelStore.getState().characterDetail?.gold).toBe(spend.event.new_balance);
});

test.each(["currency_gained", "currency_spent"] as const)(
  "%s leaves the purse uninitialized when character detail is absent",
  (type) => {
    const coin =
      type === "currency_gained"
        ? roomPacket(captured.victory, type, captured.hero)
        : roomPacket([captured.purchase], type);
    startReplay(coin.event.player_id);
    panelStore.setState({ characterDetail: null });
    const before = snapshotStores();
    replay(coin.raw);
    expectUnchanged(before);
  },
);

test("level, durability, and skill-tier room packets dispatch without changing stores", () => {
  const log = spyOn(console, "log").mockImplementation(() => {});
  const error = spyOn(console, "error").mockImplementation(() => {});
  const before = snapshotStores();
  try {
    for (const { raw, event } of [
      roomPacket(captured.quest, "level_up", captured.hero),
      roomPacket(captured.victory, "item_durability_hit"),
      roomPacket(captured.quest, "skill_tier_advanced"),
    ]) {
      replay(raw);
      expect(log).toHaveBeenCalledWith("[game-events] received:", event.type);
      expectUnchanged(before);
    }
    expect(error).not.toHaveBeenCalled();
  } finally {
    log.mockRestore();
    error.mockRestore();
  }
});

test("the item builder can omit recipient and optional presentation fields", () => {
  const { raw, event } = roomPacket([captured.legacyItem], "item_acquired");
  for (const field of ["player_id", "quantity", "source", "image_url", "stats"]) {
    expect(event).not.toHaveProperty(field);
  }
  replay(raw);
  expect(overlay("item_acquired")).toEqual({
    name: event.name,
    description: event.description,
    rarity: event.rarity,
    image_url: undefined,
    stats: undefined,
  });
});

test("the guest keeps their own stage when the host advances and completes the quest", () => {
  startReplay(captured.guest);
  const [active, completed] = captured.quest.filter(
    (raw) => (JSON.parse(raw) as { type: string }).type === "quest_updated",
  );
  const { event } = roomPacket([active], "quest_updated");
  const guestStage = {
    id: "fixture_lamp_round_1",
    name: "First round",
    objective: "Check the first lamp",
    completed: false,
  };
  const guestQuest = {
    questId: event.quest_id!,
    questName: event.quest_name,
    currentStage: 0,
    stages: [guestStage],
    hints: [],
    status: "active" as const,
  };
  panelStore.getState().setQuests([guestQuest]);

  replay(active);
  replay(completed);

  expect(panelStore.getState().quests).toEqual([guestQuest]);
  expect(hudStore.getState().activeObjective).toBeNull();
  expect(hudStore.getState().overlays).toEqual([]);
});

test("a quest started this session keeps updating the HUD before the log holds it", () => {
  const { raw, event } = roomPacket(captured.quest, "quest_updated");
  panelStore.getState().setQuests([]);

  replay(raw);

  const place = event.members![captured.hero];
  if (!("objective" in place)) throw new Error("The hero did not advance");
  expect(hudStore.getState().activeObjective?.objective).toBe(place.objective);
  expect(overlay("quest_update")).toMatchObject({ objective: place.objective });
});

test("a projected log can advance at a shorter index than the room packet", () => {
  const { raw, event } = roomPacket(captured.quest, "quest_updated");
  const stages = [
    {
      id: "fixture_lamp_round_7",
      name: "Round 7",
      objective: "Check the seventh lamp",
      completed: false,
    },
    {
      id: "fixture_lamp_round_8",
      name: "Round 8",
      objective: "Check the eighth lamp",
      completed: false,
    },
  ];
  panelStore.getState().setQuests([
    {
      questId: event.quest_id!,
      questName: event.quest_name,
      currentStage: 0,
      stages,
      hints: [],
      status: "active",
    },
  ]);

  replay(raw);

  expect(panelStore.getState().quests[0].currentStage).toBe(1);
  const place = event.members![captured.hero];
  if (!("objective" in place)) throw new Error("The hero did not advance");
  expect(hudStore.getState().activeObjective?.objective).toBe(place.objective);
});

test("a quest update for a stage missing from the local log preserves the log", () => {
  const { raw, event } = roomPacket(captured.quest, "quest_updated");
  const log = [
    {
      questId: event.quest_id!,
      questName: event.quest_name,
      currentStage: 0,
      stages: [
        {
          id: "fixture_lamp_round_7",
          name: "Round 7",
          objective: "Check the seventh lamp",
          completed: false,
        },
      ],
      hints: [],
      status: "active" as const,
    },
  ];
  panelStore.getState().setQuests(log);

  replay(raw);

  expect(panelStore.getState().quests).toEqual(log);
});

test("legacy XP and favor without recipients and quest updates without panel metadata still display", () => {
  const { event: xp } = roomPacket(captured.victory, "xp_awarded", captured.hero);
  const { event: favor } = roomPacket(captured.victory, "divine_favor_changed", captured.hero);
  const { event: quest } = roomPacket(captured.quest, "quest_updated");
  replay(
    JSON.stringify({
      type: xp.type,
      amount: xp.amount,
      new_xp: xp.new_xp,
      new_level: xp.new_level,
      leveled_up: false,
    }),
  );
  expect(overlay("xp_toast")).toEqual({ xpGained: xp.amount });
  expect(characterStore.getState().character).toMatchObject({ xp: xp.new_xp, level: xp.new_level });
  expectFavor({
    event: favor,
    raw: JSON.stringify({
      type: favor.type,
      new_level: favor.new_level,
      max: favor.max,
      amount: favor.amount,
      patron_id: favor.patron_id,
    }),
  });
  const panel = panelStore.getState();
  replay(
    JSON.stringify({ type: quest.type, quest_name: quest.quest_name, objective: quest.objective }),
  );
  expect(overlay("quest_update")).toEqual({
    questName: quest.quest_name,
    objective: quest.objective,
    status: undefined,
    stageName: undefined,
  });
  expect(hudStore.getState().activeObjective?.objective).toBe(quest.objective);
  expect(panelStore.getState()).toBe(panel);
});

test("legacy display packets retain optional item art, stats, and quest labels", () => {
  const { event: item } = roomPacket([captured.legacyItem], "item_acquired");
  const { event: quest } = roomPacket(captured.quest, "quest_updated");
  const image_url = "/api/assets/images/placeholder";
  const stats = { damage: "1d8" };
  replay(
    JSON.stringify({
      type: item.type,
      name: item.name,
      description: item.description,
      rarity: item.rarity,
      stats,
      image_url,
    }),
  );
  expect(overlay("item_acquired")).toEqual({
    name: item.name,
    description: item.description,
    rarity: item.rarity,
    stats,
    image_url,
  });
  replay(
    JSON.stringify({
      type: quest.type,
      quest_name: quest.quest_name,
      objective: quest.objective,
      status: "updated",
      stage_name: "Last round",
    }),
  );
  expect(overlay("quest_update")).toEqual({
    questName: quest.quest_name,
    objective: quest.objective,
    status: "updated",
    stageName: "Last round",
  });
});

checkPacketClosure(
  eventGroup("rewards"),
  [...captured.victory, ...captured.quest, captured.purchase],
  captured.hero,
);
