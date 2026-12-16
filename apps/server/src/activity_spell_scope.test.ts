import { beforeEach, expect, mock, test } from "bun:test";
import type { TemplateItem } from "@divineruin/shared";
import {
  dbMockFactory,
  emptyMaterialTotals,
  makeRequest,
  resetMockDb,
  setQueryStubs as setBaseQueryStubs,
  type QueryStub,
  trainingStart,
} from "./activities-test-mock.ts";
import { listSpells } from "./spells.ts";
import {
  setupTrainingConfigFixture,
  setupTrainingSpellCatalogs,
} from "./test-fixtures/training-config.ts";
// The launcher's payload builder itself, not a copy of its shape: this is the only place
// the HUD half and the start route meet in one process, so a rename on either side reds here.
import { getLaunchIntent } from "../../mobile/src/components/activity-launcher-strings.ts";

function setQueryStubs(stubs: QueryStub[]) {
  setBaseQueryStubs([...stubs, emptyMaterialTotals]);
}

void mock.module("./db.ts", dbMockFactory);

const { handleGetActivityTemplates } = await import("./activity-templates-api.ts");
const { handleCreateActivity } = await import("./activity_create.ts");

const mage = { class: "mage", level: "3", unlocked_spell_tiers: '["standard"]' };

beforeEach(async () => {
  resetMockDb();
  setQueryStubs([]);
  setupTrainingConfigFixture();
  await setupTrainingSpellCatalogs();
});

async function getTrainingItems(): Promise<TemplateItem[]> {
  const response = await handleGetActivityTemplates("player_1");
  const payload = (await response.json()) as {
    groups: { type: string; items: TemplateItem[] }[];
  };
  const training = payload.groups.find((group) => group.type === "training");
  expect(training).toBeDefined();
  return training!.items;
}

test("a cross-source caster lists and starts unknown spells from every source in the program's tier", async () => {
  const known = "arcane_hold_person";
  setQueryStubs([
    { match: /FROM players/, result: [{ ...mage, class: "bard" }] },
    { match: /FROM character_spells/, result: [{ spell_id: known }] },
  ]);
  const item = (await getTrainingItems()).find((candidate) => candidate.id === "arcane_study")!;
  const expected = listSpells()
    .filter((spell) => spell.spell_tier === "standard" && spell.id !== known)
    .map((spell) => spell.id)
    .sort();
  expect(expected).toContain("divine_spiritual_weapon");
  expect(item.params.studiable_spell_ids).toEqual(expected);

  setQueryStubs([
    { match: /FROM players/, result: [{ ...mage, class: "bard" }] },
    { match: /FROM character_spells/, result: [] },
    { match: "claim_activity_slot", result: [{ slot: "training" }] },
    trainingStart,
  ]);
  const started = await handleCreateActivity(
    makeRequest("POST", "/api/activities", {
      type: "training",
      parameters: { program_id: "arcane_study", spell_id: "divine_spiritual_weapon" },
    }),
    "player_1",
  );
  expect(started.status).toBe(200);
});

test("the launcher's own payload starts the activity", async () => {
  setQueryStubs([
    { match: /FROM players/, result: [mage] },
    { match: /FROM character_spells/, result: [] },
  ]);
  const item = (await getTrainingItems()).find((candidate) => candidate.id === "arcane_study")!;
  const choice = getLaunchIntent("training", item);
  expect(choice).toMatchObject({ kind: "choose-spell" });
  const spellId = (choice as { spellIds: string[] }).spellIds[0]!;
  const ready = getLaunchIntent("training", item, spellId);
  expect(ready).toMatchObject({ kind: "ready" });
  setQueryStubs([
    { match: /FROM players/, result: [mage] },
    { match: /FROM character_spells/, result: [] },
    { match: "claim_activity_slot", result: [{ slot: "training" }] },
    trainingStart,
  ]);
  const response = await handleCreateActivity(
    makeRequest("POST", "/api/activities", {
      type: "training",
      parameters: (ready as { params: Record<string, unknown> }).params,
    }),
    "player_1",
  );
  expect(response.status).toBe(200);
});

test("a martial's spell row is disabled with a reason, so the launcher never posts", async () => {
  setQueryStubs([
    {
      match: /FROM players/,
      result: [{ class: "warrior", level: "20", unlocked_spell_tiers: "null" }],
    },
  ]);
  const item = (await getTrainingItems()).find((candidate) => candidate.id === "arcane_study")!;
  const intent = getLaunchIntent("training", item);
  expect(intent.kind).toBe("disabled");
  expect((intent as { reason: string }).reason.length).toBeGreaterThan(0);
});
