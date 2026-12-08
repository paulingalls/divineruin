import { test, expect } from "bun:test";
import { lookupSoundscape, knownSoundscapeNames } from "@/audio/soundscape-registry";

test("lookupSoundscape returns entry for known tags", () => {
  const names = knownSoundscapeNames();
  for (const name of names) {
    const entry = lookupSoundscape(name);
    expect(entry).not.toBeNull();
    expect(entry!.asset).toBeDefined();
  }
});

test("lookupSoundscape returns null for unknown tag", () => {
  expect(lookupSoundscape("nonexistent")).toBeNull();
  expect(lookupSoundscape("")).toBeNull();
});

test("soundscape entries have texture configs", () => {
  const entry = lookupSoundscape("market_bustle");
  expect(entry).not.toBeNull();
  expect(entry!.textures).toBeDefined();
  expect(entry!.textures!.length).toBeGreaterThan(0);
  for (const tex of entry!.textures!) {
    expect(tex.asset).toBeDefined();
    expect(tex.minInterval).toBeGreaterThan(0);
    expect(tex.maxInterval).toBeGreaterThanOrEqual(tex.minInterval);
    expect(tex.volumeScale).toBeGreaterThan(0);
    expect(tex.volumeScale).toBeLessThanOrEqual(1);
  }
});
