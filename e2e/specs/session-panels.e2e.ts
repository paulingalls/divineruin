import wire from "../../packages/shared/fixtures/event_wire.json" with { type: "json" };
import { test, expect } from "../fixtures/session.js";

test.describe("Session panel interactions", () => {
  test("inventory panel shows items after session_init", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();
    expect(
      await sessionPage.page.evaluate(() => window.__DR!.inventory().map((item) => item.id)),
    ).toEqual(["item_health_potion", "item_iron_longsword"]);

    const bar = sessionPage.page.getByTestId("persistent-bar");
    await expect(bar).toBeVisible();

    await sessionPage.openPanel("inventory");

    // Verify items are visible
    await expect(sessionPage.page.getByText("Health Potion")).toBeVisible();
    await expect(sessionPage.page.getByText("Iron Longsword")).toBeVisible();
  });

  test("quest log panel shows quests after session_init", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();

    const bar = sessionPage.page.getByTestId("persistent-bar");
    await expect(bar).toBeVisible();

    await sessionPage.openPanel("quests");

    const questName = sessionPage.page.getByText("The Missing Merchant");
    await expect(questName).toBeVisible();

    // Quest rows start collapsed — click to expand and reveal the objective
    await questName.click();
    await expect(sessionPage.page.getByText(/Ask around the tavern/)).toBeVisible();
  });

  test("panel can be dismissed", async ({ sessionPage }) => {
    await sessionPage.injectSessionInit();

    const bar = sessionPage.page.getByTestId("persistent-bar");
    await expect(bar).toBeVisible();

    await sessionPage.openPanel("character");

    // Verify panel is open — the tab bar shows CHARACTER
    await expect(sessionPage.page.getByText("CHARACTER", { exact: true })).toBeVisible();

    const gold = sessionPage.page.getByText("GOLD", { exact: true }).locator("..");
    await expect(
      gold.getByText(String(wire.events.temp_hp_session_clear.character.gold), { exact: true }),
    ).toBeVisible();

    // Close via store (GestureDetector intercepts the ✕ click on web)
    await sessionPage.closePanel();

    // Panel should disappear
    await expect(sessionPage.page.getByText("INVENTORY", { exact: true })).not.toBeVisible();
  });

  test("inventory_updated replaces inventory items", async ({ sessionPage, testCharacter }) => {
    await sessionPage.injectSessionInit();

    // Initial inventory from session_init has Health Potion and Iron Longsword
    await sessionPage.openPanel("inventory");
    await expect(sessionPage.page.getByText("Health Potion")).toBeVisible();

    await sessionPage.closePanel();

    // Inject inventory_updated with different items
    await sessionPage.injectEvent({
      type: "inventory_updated",
      player_id: testCharacter.playerId,
      inventory_revision: "2",
      inventory: [
        {
          id: "item_silver_dagger",
          name: "Silver Dagger",
          type: "weapon",
          rarity: "uncommon",
          description: "A finely crafted silver blade.",
          weight: 1,
          effects: [],
          lore: "",
          value_base: 75,
          tainted: false,
          stolen_from: null,
          slot_info: { quantity: 1, equipped: false },
        },
        {
          id: "item_mana_potion",
          name: "Mana Potion",
          type: "consumable",
          rarity: "common",
          description: "Restores magical energy.",
          weight: 0.5,
          effects: [],
          lore: "",
          value_base: 30,
          tainted: false,
          stolen_from: null,
          slot_info: { quantity: 3, equipped: false },
        },
      ],
    });

    expect(
      await sessionPage.page.evaluate(() => window.__DR!.inventory().map((item) => item.id)),
    ).toEqual(["item_silver_dagger", "item_mana_potion"]);

    await sessionPage.openPanel("inventory");
    // New items should be visible
    await expect(sessionPage.page.getByText("Silver Dagger")).toBeVisible();
    await expect(sessionPage.page.getByText("Mana Potion")).toBeVisible();
    // Old items should be gone (inventory is replaced, not merged)
    await expect(sessionPage.page.getByText("Health Potion")).not.toBeVisible();

    await sessionPage.closePanel();
    for (const scope of [
      { inventory_revision: "3" },
      { player_id: "another-owner", inventory_revision: "3" },
      { player_id: testCharacter.playerId, inventory_revision: "1" },
    ]) {
      await sessionPage.injectEvent({ type: "inventory_updated", inventory: [], ...scope });
    }
    const refusal = sessionPage.page.waitForEvent("console", (message) =>
      message.text().includes("wire/inventory_snapshot.schema.json: /inventory_revision:"),
    );
    await sessionPage.injectEvent({
      type: "inventory_updated",
      player_id: testCharacter.playerId,
      inventory_revision: "invalid",
      inventory: [],
    });
    await refusal;
    expect(
      await sessionPage.page.evaluate(() => window.__DR!.inventory().map((item) => item.id)),
    ).toEqual(["item_silver_dagger", "item_mana_potion"]);

    const refresh = sessionPage.page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname === "/api/inventory" &&
        response.request().method() === "GET",
    );
    await sessionPage.openPanel("inventory");
    expect(await (await refresh).json()).toMatchObject({
      player_id: testCharacter.playerId,
      inventory_revision: "2",
      inventory: [{ id: "item_silver_dagger" }, { id: "item_mana_potion" }],
    });
    await expect(sessionPage.page.getByText("Silver Dagger")).toBeVisible();
    await expect(sessionPage.page.getByText("Mana Potion")).toBeVisible();
  });
});
