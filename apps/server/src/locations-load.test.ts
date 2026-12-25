import { packAcceptanceFile } from "../../../packages/shared/fixtures/pack-file";
// Pins the authored Greyvale discovery links and seal alternatives.
packAcceptanceFile();

import { packFile } from "../../../packages/shared/fixtures/pack-file.ts";
import { test, expect, describe } from "bun:test";
import type { Location } from "@divineruin/shared";

async function loadLocationsJson(): Promise<Location[]> {
  return (await Bun.file(packFile("locations.json")).json()) as Location[];
}

describe("authored locations", () => {
  test("the infirmary connects to the guild hall in both directions", async () => {
    const rows = await loadLocationsJson();
    const hall = rows.find((r) => r.id === "accord_guild_hall")!;
    const infirmary = rows.find((r) => r.id === "accord_guild_infirmary")!;
    expect(infirmary).toBeDefined();
    expect(
      Object.entries(hall.exits).some(
        ([key, exit]) => key !== "up" && exit.destination === infirmary.id,
      ),
    ).toBe(true);
    expect(Object.values(infirmary.exits).some((exit) => exit.destination === hall.id)).toBe(true);
  });

  test("a location with hidden_elements carries the Greyvale notice discovery", async () => {
    const rows = await loadLocationsJson();
    const market = rows.find((r) => r.id === "accord_market_square");
    expect(market).toBeDefined();
    expect(market!.hidden_elements).toBeDefined();
    const notice = market!.hidden_elements!.find((h) => h.id === "guild_notice_greyvale");
    expect(notice).toBeDefined();
    expect(notice!.discover_skill).toBe("perception");
    expect(notice!.dc).toBe(10);
  });

  test("a gated exit admits each authored route through the ruins seal", async () => {
    const rows = await loadLocationsJson();
    const ruins = rows.find((r) => r.id === "greyvale_ruins_entrance");
    expect(ruins).toBeDefined();
    const deeper = ruins!.exits.deeper;
    expect(deeper).toBeDefined();
    expect(deeper!.requires).toEqual({
      any: [{ player_flag: "veythar_seal_mark.discovered" }, { item: "greyvale_veil_fragment" }],
    });
  });

  test("a hidden element bound to a key_feature attaches the seal to an advertised feature", async () => {
    const rows = await loadLocationsJson();
    const ruins = rows.find((r) => r.id === "greyvale_ruins_entrance");
    const seal = ruins!.hidden_elements!.find((h) => h.id === "veythar_seal_mark");
    expect(seal).toBeDefined();
    expect(seal!.attaches_to).toBe("archway");
    // The attaches_to token appears as a whole word in an advertised key_feature, so the
    // discovery is reachable via natural feature prose (concern fa6663a95762).
    expect(ruins!.key_features!.some((f) => /\barchway\b/.test(f))).toBe(true);
  });
});
