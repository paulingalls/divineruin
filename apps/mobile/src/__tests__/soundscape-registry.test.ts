import { test, expect } from "bun:test";
import { lookupSoundscape } from "@/audio/soundscape-registry";

test("lookupSoundscape returns null for unknown tag", () => {
  expect(lookupSoundscape("nonexistent")).toBeNull();
  expect(lookupSoundscape("")).toBeNull();
});
