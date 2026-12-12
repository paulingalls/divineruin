import { test, expect, queryDb } from "../fixtures/character.js";

const escapeRegExp = (line: string) => line.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

test.describe("Home screen with character", () => {
  test("shows character summary and enter button", async ({ characterPage, testCharacter }) => {
    // Character name visible
    await expect(characterPage.getByText(testCharacter.name)).toBeVisible();

    // ENTER AETHOS button (not AWAKEN — character exists)
    await expect(characterPage.getByText("ENTER AETHOS", { exact: true })).toBeVisible();

    // Settings gear visible
    await expect(characterPage.getByText("\u2699")).toBeVisible();
  });

  test("shows idle chatter for the warden assigned to Sable", async ({ characterPage }) => {
    const [sable] = await queryDb<{ idle_chatter: string[] }>(
      "SELECT data->'idle_chatter' AS idle_chatter FROM companions WHERE id = 'companion_sable'",
    );
    const [world] = await queryDb<{ ambient_idle_chatter: string[] }>(
      "SELECT data->'ambient_idle_chatter' AS ambient_idle_chatter FROM prompt_world WHERE id = 'prompt_world'",
    );
    const lines = [...sable.idle_chatter, ...world.ambient_idle_chatter];
    await expect(
      characterPage.getByText(new RegExp(lines.map(escapeRegExp).join("|"))),
    ).toBeVisible();
  });
});
