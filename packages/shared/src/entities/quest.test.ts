import { fixturePackFile } from "../../fixtures/pack-file.ts";
import { typeDiagnostics } from "../../fixtures/type-diagnostics.ts";
import { expect, test } from "bun:test";

test("authored quest conditions and rewards satisfy their shared TypeScript contracts", async () => {
  const quests = (await Bun.file(fixturePackFile("quests.json")).json()) as {
    id: string;
    stages: { completion_conditions: unknown; on_complete: unknown }[];
  }[];
  const quest = quests.find((entry) => entry.id === "fixture_bell");
  if (!quest?.stages.length) throw new Error("Fixture lacks quest stages");
  const module = Bun.fileURLToPath(new URL("./quest", import.meta.url));
  const stages = quest.stages.map(
    (stage, index) =>
      `const condition${index}: QuestCompletionCondition = ${JSON.stringify(stage.completion_conditions)};
       const reward${index}: QuestStageComplete = ${JSON.stringify(stage.on_complete)};`,
  );
  expect(
    typeDiagnostics(`
      import type { QuestCompletionCondition, QuestStageComplete } from ${JSON.stringify(module)};
      ${stages.join("\n")}
      // @ts-expect-error A reached location needs a location id.
      const incomplete: QuestCompletionCondition = {type: "location_reached"};
      // @ts-expect-error XP is a number.
      const reward: QuestStageComplete = {xp: "10", world_effects: []};
    `),
  ).toEqual([]);
}, 30_000);
