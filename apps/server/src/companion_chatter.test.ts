import { packAcceptanceFile, packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import type { Companion } from "@divineruin/shared";

packAcceptanceFile();

type ChatterCompanion = Companion & { idle_chatter: readonly string[] };
const companions = (await Bun.file(packFile("companions.json")).json()) as ChatterCompanion[];
const world = (await Bun.file(packFile("prompt_world.json")).json()) as {
  ambient_idle_chatter: readonly string[];
};

// Same map, same carve-out, and the same two authoring rules as the Python half
// (apps/agent/tests/test_companion_vignette_content.py — read its docstring). A text guard
// cannot attribute a word to a speaker, so: gendered pronouns in a chatter line refer to the
// companion and to no one else, and no speech verb appears in a non-verbal companion's lines.
// they/them/their is not forbidden for the gendered companions — it is the neutral default.
const PRONOUNS: Record<string, string[]> = {
  male: ["he", "him", "his", "himself"],
  female: ["she", "her", "hers", "herself"],
  nonbinary: ["they", "them", "their", "theirs", "themselves"],
};
const NEUTRAL = "nonbinary";

const SPEECH_VERBS =
  `says say said speaks speak spoke talks talk talking mutters mutter muttering whispers
   whisper whispering murmurs murmur murmuring hums hum humming sings sing singing asks ask
   asked answers answer answered replies reply replied shouts shout tells tell told`.split(/\s+/);

const present = (words: string[], text: string): string[] =>
  words.filter((w) => new RegExp(`\\b${w}\\b`, "i").test(text));

const NAMES = companions.map((c) => c.name);

describe("authored companion chatter", () => {
  test("a companion's lines name that companion and no other", () => {
    for (const c of companions) {
      for (const line of c.idle_chatter) {
        expect(line).toContain(c.name);
        for (const other of NAMES.filter((n) => n !== c.name)) expect(line).not.toContain(other);
      }
    }
  });
});

describe("pronouns agree with companions.json", () => {
  test("no pool carries a gendered pronoun from another bucket", () => {
    for (const c of companions) {
      const text = [...c.idle_chatter, ...world.ambient_idle_chatter].join(" ");
      for (const [bucket, words] of Object.entries(PRONOUNS)) {
        if (bucket === c.gender || bucket === NEUTRAL) continue;
        expect({ id: c.id, leaked: present(words, text) }).toEqual({ id: c.id, leaked: [] });
      }
    }
  });

  // The neutral bucket is excluded for the reason the Python half spells out: they/them is
  // also the player's pronoun here, so this assertion greens on a set that never refers to the
  // companion at all. A nonbinary set rests on the negative check above, which does red on a
  // stray "he"/"she".
  test("every gendered set carries its own pronouns, so the check above is not vacuous", () => {
    for (const c of companions.filter((x) => x.gender !== NEUTRAL)) {
      const own = present(PRONOUNS[c.gender]!, c.idle_chatter.join(" "));
      expect({ id: c.id, own }).not.toEqual({ id: c.id, own: [] });
    }
  });
});

describe("a non-verbal companion's presence carries no speech", () => {
  const nonVerbal = companions.filter((c) => c.non_verbal);

  test("the catalog has a non-verbal companion for this guard to bite on", () => {
    expect(nonVerbal.length).toBeGreaterThan(0);
  });

  test("no line in a non-verbal companion's pool attributes speech or quotes one", () => {
    for (const c of nonVerbal) {
      const text = [...c.idle_chatter, ...world.ambient_idle_chatter].join(" ");
      expect({ id: c.id, spoken: present(SPEECH_VERBS, text) }).toEqual({ id: c.id, spoken: [] });
      expect(text).not.toContain('"');
    }
  });
});
