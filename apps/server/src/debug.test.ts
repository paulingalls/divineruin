import { test, expect, describe, beforeAll } from "bun:test";
import "./test-env.ts";
import { createContext, runInContext } from "node:vm";
import { validate } from "@divineruin/shared/wire/game_event";

const { handleDebugRooms, handleDebugSendEvent, handleDebugPage } = await import("./debug.ts");

function eventRequest(body: Record<string, unknown>): Request {
  return new Request("http://localhost/api/debug/event", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

describe("handleDebugRooms", () => {
  test("returns empty room list from mock", async () => {
    const res = await handleDebugRooms();
    expect(res.status).toBe(200);
    const body = (await res.json()) as unknown[];
    expect(body).toEqual([]);
  });
});

describe("handleDebugSendEvent", () => {
  test("returns 400 for missing room", async () => {
    const res = await handleDebugSendEvent(eventRequest({ event: { type: "test" } }));
    expect(res.status).toBe(400);
  });

  test("returns 400 for missing event type", async () => {
    const res = await handleDebugSendEvent(eventRequest({ room: "test", event: {} }));
    expect(res.status).toBe(400);
  });
});

async function openDebugConsole(html: string) {
  const makeElement = () => ({
    value: "",
    textContent: "",
    children: [],
    appendChild() {},
    prepend() {},
  });
  const elements = new Map(
    Array.from(html.matchAll(/<[^>]+ id="([^"]+)"/g), ([, id]) => [id, makeElement()]),
  );
  const element = (id: string) => {
    const found = elements.get(id);
    if (!found) throw new Error(`Unknown element: ${id}`);
    return found;
  };
  const posts: { room: string; event: unknown }[] = [];
  const context = createContext({
    document: { getElementById: element, createElement: makeElement },
    fetch: (url: string, init?: RequestInit) => {
      if (url === "/api/debug/rooms") {
        return Promise.resolve(Response.json([{ name: "debug-room", numParticipants: 1 }]));
      }
      if (url !== "/api/debug/event" || init?.method !== "POST" || typeof init.body !== "string") {
        throw new Error(`Unexpected request: ${url}`);
      }
      posts.push(JSON.parse(init.body) as (typeof posts)[number]);
      return Promise.resolve(Response.json({ ok: true }));
    },
  });
  const script = html.match(/<script>([\s\S]*?)<\/script>/)?.[1];
  if (!script) throw new Error("Missing debug console script");
  await runInContext(script, context);
  expect(element("status").textContent).toBe("1 room(s)");
  element("rooms").value = "debug-room";

  const click = async (label: string) => {
    const button = Array.from(
      html.matchAll(/<button[^>]* onclick="([^"]+)"[^>]*>([^<]+)<\/button>/g),
    ).find(([, , text]) => text === label);
    if (!button) throw new Error(`Missing button: ${label}`);
    await runInContext(button[1]!, context);
  };
  return { click, element, posts };
}

describe("handleDebugPage", () => {
  let html: string;

  beforeAll(async () => {
    html = await handleDebugPage().text();
  });

  test("returns HTML with correct Content-Type", () => {
    const res = handleDebugPage();
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Type")).toBe("text/html; charset=utf-8");
  });

  test("HTML contains expected elements", () => {
    expect(html).toContain("<!DOCTYPE html>");
    expect(html).toContain("Debug Event Console");
    expect(html).toContain("dice_roll");
    expect(html).toContain("combat_ui_update");
    expect(html).toContain("item_acquired");
    expect(html).toContain("/api/debug/rooms");
    expect(html).toContain("/api/debug/event");
  });

  test("HTML contains all event types", () => {
    const requiredEventTypes = [
      "session_init",
      "session_end",
      "set_music_state",
      "transcript_entry",
      "creation_cards",
      "creation_card_selected",
      "divine_favor_changed",
      "hollow_corruption_changed",
      "player_portrait_ready",
      "location_changed",
      "quest_updated",
    ];
    for (const eventType of requiredEventTypes) {
      expect(html).toContain(eventType);
    }
  });

  test.each(["Session Init (Full)", "Setup NPC Portrait Map"])(
    "%s sends a valid session init only after a Player ID is entered",
    async (label) => {
      const { click, element, posts } = await openDebugConsole(html);
      await click(label);
      expect(posts).toHaveLength(0);
      expect(element("status").textContent).toBe("Enter a Player ID for session init");

      const playerId = "debug-player-42";
      element("player-id").value = playerId;
      await click(label);
      expect(posts).toHaveLength(1);
      const { room, event } = posts[0]!;
      expect(room).toBe("debug-room");
      const valid = validate(event);
      expect({ valid, errors: validate.errors }).toEqual({
        valid: true,
        errors: null,
      });
      if (!valid || event.type !== "session_init") throw new Error("Expected session_init");
      expect(event.player_id).toBe(playerId);
      expect(event.character.player_id).toBe(playerId);

      if (label === "Setup NPC Portrait Map") {
        const url = "/api/assets/images/placeholder";
        expect(event.portraits).toEqual({
          companion: { primary: url, alert: url },
          npcs: {
            INNKEEPER_MAREN: { name: "Maren", url },
            GUILDMASTER_TORIN: { name: "Guildmaster Torin", url },
            SCHOLAR_EMRIS: { name: "Emris of the Diaspora", url },
            GRIMJAW_BLACKSMITH: { name: "Grimjaw", url },
            ELDER_YANNA: { name: "Elder Yanna", url },
          },
        });
      }
    },
  );

  test("NPC transcript events use voice tags", () => {
    expect(html.match(/character:'GUILDMASTER_TORIN'/g)).toHaveLength(1);
    expect(html.match(/character:'INNKEEPER_MAREN'/g)).toHaveLength(2);
    expect(html).not.toContain("character:'Torin'");
    expect(html).not.toContain("character:'Maren the Innkeeper'");
  });

  test("the favor-loss button sends a negative amount", () => {
    const amounts = [...html.matchAll(/type:'divine_favor_changed',amount:(-?\d+)/g)].map((m) =>
      Number(m[1]),
    );

    expect(amounts.length).toBeGreaterThan(0);
    expect(amounts.filter((n) => n < 0).length).toBeGreaterThan(0);
    expect(amounts).not.toContain(0);
  });

  test("combat_started payloads include difficulty", () => {
    expect(html).toContain("difficulty:'moderate'");
    expect(html).toContain("difficulty:'hard'");
  });

  test("HTML contains navigation anchor IDs", () => {
    const sectionIds = [
      "sec-session",
      "sec-creation",
      "sec-combat",
      "sec-items",
      "sec-quest",
      "sec-location",
      "sec-portraits",
      "sec-status",
      "sec-divine",
      "sec-music",
      "sec-sound",
      "sec-transcript",
      "sec-custom",
    ];
    for (const id of sectionIds) {
      expect(html).toContain(`id="${id}"`);
    }
  });

  test("includes security headers", () => {
    const res = handleDebugPage();
    expect(res.headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(res.headers.get("X-Frame-Options")).toBe("DENY");
    expect(res.headers.get("Content-Security-Policy")).toContain("default-src 'self'");
    expect(res.headers.get("Content-Security-Policy")).toContain("script-src 'unsafe-inline'");
  });

  test("HTML contains all 20 SFX names", () => {
    const allSfx = [
      "dice_roll",
      "sword_clash",
      "tavern",
      "quest_sting",
      "level_up_sting",
      "item_pickup",
      "notification",
      "success_sting",
      "fail_sting",
      "menu_open",
      "menu_close",
      "spell_cast",
      "arrow_loose",
      "hit_taken",
      "critical_hit_sting",
      "shield_block",
      "potion_use",
      "door_creak",
      "discovery_chime",
      "god_whisper_stinger",
    ];
    for (const sfx of allSfx) {
      expect(html).toContain(`sound_name:'${sfx}'`);
    }
  });

  test("location IDs match art registry", () => {
    const artRegistryIds = [
      "accord_market_square",
      "accord_guild_hall",
      "accord_temple_row",
      "accord_dockside",
      "accord_hearthstone_tavern",
      "accord_forge",
      "torin_quarters",
      "emris_study",
      "grimjaw_quarters",
      "greyvale_south_road",
      "greyvale_wilderness_north",
      "greyvale_ruins_exterior",
      "millhaven",
      "millhaven_inn",
      "yanna_farmhouse",
      "greyvale_ruins_entrance",
      "greyvale_ruins_inner",
      "hollow_incursion_site",
    ];
    for (const locId of artRegistryIds) {
      expect(html).toContain(locId);
    }
  });

  test("HTML contains all 11 soundscape names", () => {
    const soundscapes = [
      "market_bustle",
      "harbor_quiet",
      "rural_town_uneasy",
      "dungeon_ancient_hum",
      "hollow_wrongness",
      "guild_hall_bustle",
      "temple_row_chanting",
      "harbor_activity",
      "tavern_busy",
      "wind_ruins",
      "dungeon_resonance_deep",
    ];
    for (const sc of soundscapes) {
      expect(html).toContain(sc);
    }
  });

  test("item_acquired buttons include image_url variants", () => {
    expect(html).toContain("Common Item (no art)");
    expect(html).toContain("(with art)");
  });

  test("quest section includes quest advancement with quest_id and new_stage", () => {
    expect(html).toContain("quest_id:'q_greyvale_anomaly'");
    expect(html).toContain("new_stage:");
  });

  test("location section includes time of day controls", () => {
    expect(html).toContain("setTimeOfDay");
    expect(html).toContain("tod-morning");
    expect(html).toContain("tod-dusk");
    expect(html).toContain("tod-night");
    expect(html).toContain("tod-dawn");
    expect(html).toContain("time_of_day");
  });

  test("creation cards include image_url", () => {
    expect(html).toContain("Race Cards (with art)");
    expect(html).toContain("Class Cards (with art)");
  });
});
