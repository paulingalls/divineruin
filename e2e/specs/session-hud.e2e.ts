import { test, expect } from "../fixtures/session.js";

test.describe("Session HUD overlays", () => {
  test("dice roll overlay shows on dice_roll event", async ({ sessionPage }) => {
    await sessionPage.injectEvent({
      type: "dice_roll",
      roll: 15,
      modifier: 3,
      total: 18,
      success: true,
      roll_type: "attack",
      narrative: "You strike true!",
    });

    const overlay = sessionPage.page.getByTestId("dice-roll-overlay");
    await expect(overlay).toBeVisible();
    await expect(sessionPage.page.getByText("SUCCESS")).toBeVisible();
    await expect(sessionPage.page.getByText("ATTACK")).toBeVisible();
  });

  test("dice roll failure shows FAILURE text", async ({ sessionPage }) => {
    await sessionPage.injectEvent({
      type: "dice_roll",
      roll: 3,
      modifier: 1,
      total: 4,
      success: false,
      roll_type: "saving throw",
      narrative: "You stumble.",
    });

    const overlay = sessionPage.page.getByTestId("dice-roll-overlay");
    await expect(overlay).toBeVisible();
    await expect(sessionPage.page.getByText("FAILURE")).toBeVisible();
  });

  test("item acquired overlay shows item details", async ({ sessionPage }) => {
    await sessionPage.injectEvent({
      type: "item_acquired",
      name: "Moonstone Amulet",
      description: "Glimmers with pale light.",
      rarity: "rare",
      stats: { bonus: "+1 WIS" },
    });

    const overlay = sessionPage.page.getByTestId("item-card-overlay");
    await expect(overlay).toBeVisible();
    await expect(sessionPage.page.getByText("Moonstone Amulet")).toBeVisible();
    await expect(sessionPage.page.getByText("RARE")).toBeVisible();
  });

  test("quest update toast shows quest info", async ({ sessionPage }) => {
    await sessionPage.injectEvent({
      type: "quest_updated",
      quest_name: "The Missing Merchant",
      objective: "Follow the trail into the Ashen Weald.",
      status: "updated",
      stage_name: "Search",
    });

    const toast = sessionPage.page.getByTestId("quest-update-toast");
    await expect(toast).toBeVisible();
    await expect(sessionPage.page.getByText("The Missing Merchant")).toBeVisible();
  });

  test("XP toast shows on xp_awarded event", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();
    await sessionPage.injectEvent({
      type: "xp_awarded",
      amount: 150,
      new_xp: 600,
      new_level: 3,
      leveled_up: false,
    });

    const toast = sessionPage.page.getByTestId("xp-toast");
    await expect(toast).toBeVisible();
    await expect(sessionPage.page.getByText("+150 XP")).toBeVisible();
  });

  test("level up overlay shows on level_up event", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();
    await sessionPage.injectEvent({
      type: "xp_awarded",
      amount: 300,
      new_xp: 750,
      new_level: 4,
      leveled_up: true,
    });

    const overlay = sessionPage.page.getByTestId("level-up-overlay");
    await expect(overlay).toBeVisible();
    await expect(sessionPage.page.getByText("LEVEL UP")).toBeVisible();
    await expect(sessionPage.page.getByText("4")).toBeVisible();
  });

  test("divine favor toast shows on divine_favor_changed", async ({ sessionPage }) => {
    await sessionPage.injectEvent({
      type: "divine_favor_changed",
      amount: 5,
      new_level: 15,
      max: 100,
      patron_id: "aethon_the_radiant",
    });

    const toast = sessionPage.page.getByTestId("divine-favor-toast");
    await expect(toast).toBeVisible();
    await expect(sessionPage.page.getByText("+5 DIVINE FAVOR")).toBeVisible();
  });

  test("location update changes persistent bar", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();

    // Verify initial location
    const bar = sessionPage.page.getByTestId("persistent-bar");
    await expect(bar).toBeVisible();
    await expect(bar.getByText(/GREYVALE/)).toBeVisible();

    // Change location
    await sessionPage.injectEvent({
      type: "location_changed",
      previous_location: "accord_market_square",
      connections: [],
      tags: [],
      map_locations: [],
      time_of_day: "morning",
      new_location: "ashen_weald_entrance",
      location_name: "Ashen Weald Entrance",
      region: "Ashen Weald",
      atmosphere: "misty, quiet",
      ambient_sounds: "forest_night",
    });

    await expect(bar.getByText(/ASHEN WEALD/)).toBeVisible();
  });

  test("combat tracker shows on combat_ui_update", async ({ sessionPage }) => {
    await sessionPage.injectEvent({
      type: "combat_ui_update",
      round: 2,
      combatants: [
        {
          id: "player_1",
          name: "Edrin",
          isAlly: true,
          hpCurrent: 25,
          hpMax: 32,
          yielded: false,
          tempHp: 0,
          conditions: [],
          isActive: true,
        },
        {
          id: "goblin_1",
          name: "Goblin Scout",
          isAlly: false,
          hpCurrent: 8,
          hpMax: 12,
          yielded: false,
          tempHp: 0,
          conditions: [],
          isActive: false,
        },
      ],
    });

    const tracker = sessionPage.page.getByTestId("combat-tracker");
    await expect(tracker).toBeVisible();
    await expect(sessionPage.page.getByText("ROUND 2")).toBeVisible();
    await expect(sessionPage.page.getByText("Edrin")).toBeVisible();
    await expect(sessionPage.page.getByText("Goblin Scout")).toBeVisible();

    // End combat — tracker disappears
    await sessionPage.injectEvent({
      type: "combat_ended",
      combat_id: "fight",
      outcome: "victory",
      xp_total: 0,
    });
    await expect(tracker).not.toBeVisible();
  });

  test("creation cards show on creation_cards event", async ({ sessionPage }) => {
    await sessionPage.injectEvent({
      type: "creation_cards",
      cards: [
        {
          id: "human",
          title: "Human",
          description: "Versatile and ambitious.",
          category: "race",
        },
        {
          id: "elf",
          title: "Elf",
          description: "Graceful and long-lived.",
          category: "race",
        },
        {
          id: "dwarf",
          title: "Dwarf",
          description: "Stout and resilient.",
          category: "race",
        },
      ],
    });

    const row = sessionPage.page.getByTestId("creation-card-row");
    await expect(row).toBeVisible();
    await expect(sessionPage.page.getByText("Who Are You?")).toBeVisible();
    await expect(sessionPage.page.getByText("Human")).toBeVisible();
    await expect(sessionPage.page.getByText("Elf")).toBeVisible();
    await expect(sessionPage.page.getByText("Dwarf")).toBeVisible();
  });

  test("HP updates show the temporary pool in the persistent bar", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();

    await expect(sessionPage.page.getByTestId("persistent-bar")).toBeVisible();
    const tempHp = sessionPage.page.getByTestId("persistent-temp-hp");
    await expect(tempHp).toHaveCount(0);

    await sessionPage.injectEvent({
      type: "hp_changed",
      current: 10,
      max: 32,
      temp_hp: 6,
    });

    await expect(tempHp).toHaveText("+6 TEMP HP");
  });

  test("status effects appear and disappear", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();

    const bar = sessionPage.page.getByTestId("persistent-bar");
    await expect(bar).toBeVisible();

    // Add a buff status effect
    await sessionPage.injectEvent({
      type: "status_effect",
      action: "add",
      effect_id: "bless_1",
      name: "Bless",
      category: "buff",
    });

    const dot = bar.getByTestId("status-effect-bless_1");
    await expect(dot).toBeVisible();

    // Remove the status effect
    await sessionPage.injectEvent({
      type: "status_effect",
      action: "remove",
      effect_id: "bless_1",
    });

    await expect(dot).not.toBeVisible();
  });

  test("overlay auto-dismisses after TTL", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();

    // XP toast has a 2500ms TTL
    await sessionPage.injectEvent({
      type: "xp_awarded",
      amount: 50,
      new_xp: 500,
      new_level: 3,
      leveled_up: false,
    });

    const toast = sessionPage.page.getByTestId("xp-toast");
    await expect(toast).toBeVisible();

    // Wait for TTL + animation buffer
    await expect(toast).not.toBeVisible();
  });

  test("creation_card_selected highlights chosen card", async ({ sessionPage }) => {
    await sessionPage.injectEvent({
      type: "creation_cards",
      cards: [
        {
          id: "warrior",
          title: "Warrior",
          description: "Strength in arms.",
          category: "class",
        },
        {
          id: "mage",
          title: "Mage",
          description: "Power of the arcane.",
          category: "class",
        },
        {
          id: "rogue",
          title: "Rogue",
          description: "Shadows and steel.",
          category: "class",
        },
      ],
    });

    const row = sessionPage.page.getByTestId("creation-card-row");
    await expect(row).toBeVisible();

    await sessionPage.injectEvent({
      type: "creation_card_selected",
      category: "class",
      value: "warrior",
    });

    // Selected card and its title remain visible
    await expect(sessionPage.page.getByText("Warrior")).toBeVisible();
    await expect(sessionPage.page.getByText("Mage")).toBeVisible();
    await expect(sessionPage.page.getByText("Rogue")).toBeVisible();
  });

  test("corruption overlay appears on hollow_corruption_changed", async ({
    sessionPage,
    testCharacter,
  }) => {
    // At level 0, corruption overlay is not rendered
    const overlay = sessionPage.page.getByTestId("corruption-overlay");
    await expect(overlay).not.toBeVisible();

    // Set corruption to level 2
    await sessionPage.injectEvent({
      type: "hollow_corruption_changed",
      player_id: testCharacter.playerId,
      location_id: "accord_market_square",
      previous: 0,
      level: 2,
    });

    await expect(overlay).toBeVisible();
  });
});
