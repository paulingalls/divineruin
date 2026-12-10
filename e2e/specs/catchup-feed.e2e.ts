import { test, expect, queryDb } from "../fixtures/character.js";
import { queueCraft, settleCraft, startActivity } from "../fixtures/crafted-sale.js";

test.describe("Catch-up feed", () => {
  test("shows resolved activity with pending decision", async ({ characterPage, testUser }) => {
    const activityId = await queueCraft(testUser, "wooden_club");
    try {
      const outcome = await settleCraft(
        activityId,
        10,
        "",
        "The smith nods slowly. The oak holds true.",
      );
      await characterPage.reload();
      await expect(characterPage.getByText("Wooden Club").first()).toBeVisible();
      await expect(characterPage.getByText(/the oak holds true/i)).toBeVisible();
      expect(outcome.decision_options.map((option) => option.id)).toEqual(["keep", "sell"]);
      for (const option of outcome.decision_options) {
        await expect(characterPage.getByText(option.label)).toBeVisible();
      }
    } finally {
      await queryDb("DELETE FROM async_activities WHERE id=$1", [activityId]);
    }
  });

  test("shows an in-progress training cycle", async ({ characterPage, testUser }) => {
    const activityId = await startActivity(testUser, "training", { program_id: "combat_basics" });
    try {
      await queryDb(
        "UPDATE training_activities SET created_at=NOW()-interval '30 minutes', transition_at=NOW()+interval '30 minutes' WHERE id=$1",
        [activityId],
      );
      await characterPage.reload();
      await expect(characterPage.getByText("Combat Fundamentals").first()).toBeVisible();
    } finally {
      await queryDb("DELETE FROM training_activities WHERE id=$1", [activityId]);
    }
  });
});
