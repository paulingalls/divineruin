import { packFile } from "../../../../packages/shared/fixtures/pack-file";
import { test, expect } from "bun:test";
import { lookupSound, knownSoundNames, mergeSoundRows } from "@/audio/sound-registry";

const spells = (await Bun.file(packFile("spells.json")).json()) as {
  sound_id: string;
  id: string;
}[];

test("action merge rejects an unmapped asset", () => {
  expect(() =>
    mergeSoundRows({}, [{ id: "action_travel", asset: "missing_action_asset" }], {}, "action"),
  ).toThrow("Unmapped action sound asset: missing_action_asset");
});

test("action merge treats Object.prototype names as ordinary keys", () => {
  const target: Record<string, number> = {};
  mergeSoundRows(target, [{ id: "toString", asset: "spell_cast" }], { spell_cast: 2 }, "action");
  expect(Object.getOwnPropertyDescriptor(target, "toString")?.value).toBe(2);
  expect(() => mergeSoundRows({}, [{ id: "action_x", asset: "toString" }], {}, "action")).toThrow(
    "Unmapped action sound asset: toString",
  );
});

test("lookupSound returns null for unknown sounds", () => {
  expect(lookupSound("nonexistent")).toBeNull();
  expect(lookupSound("")).toBeNull();
  expect(lookupSound("DICE_ROLL")).toBeNull(); // case-sensitive
  for (const name of ["toString", "constructor", "__proto__"]) {
    expect(lookupSound(name)).toBeNull();
  }
});

test("every spells.json sound_id resolves in the client registry", () => {
  // Cross-language guard (story-003): the Python catalog and the mobile registry
  // are validated independently (no shared code) — this is the E2E check that
  // every spell's playable sound_id actually resolves to a bundled asset.
  const known: string[] = knownSoundNames();
  for (const spell of spells as Array<{ id: string; sound_id: string }>) {
    expect(lookupSound(spell.sound_id)).not.toBeNull();
    expect(known).toContain(spell.sound_id);
  }
});
