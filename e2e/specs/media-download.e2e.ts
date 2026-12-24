import { API_ORIGIN } from "../ports.js";
import { expect, test } from "../fixtures/session.js";
import wire from "../../packages/shared/fixtures/event_wire.json" with { type: "json" };

test("the browser plays the bundled bed and loads music and pictures from the pinned release", async ({
  sessionPage,
  request,
  testUser,
}) => {
  const headers = { Authorization: `Bearer ${testUser.token}` };
  const lookup = await request.get(`${API_ORIGIN}/api/media`, { headers });
  expect(lookup.ok(), await lookup.text()).toBe(true);
  const catalog = (await lookup.json()) as {
    release_id: string;
    media: { id: string; url: string; bed?: string }[];
  };
  const market = catalog.media.find((row) => row.id === "market_bustle");
  if (!market?.bed) throw new Error("The release has no market soundscape with a bed");

  const media = (id: string) => {
    const row = catalog.media.find((row) => row.id === id);
    if (!row) throw new Error(`Pinned release is missing ${id}`);
    return row.url;
  };
  const music = media("combat_standard");
  const boss = media("combat_boss");
  const picture = media("accord_market_square");
  const departed = media("emris_study");
  const { page, injectEvent, injectSessionInit } = sessionPage;
  const players = await page.evaluateHandle(() => {
    const audio = new Set<HTMLMediaElement>();
    const play = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, "play")!.value as (
      this: HTMLMediaElement,
    ) => Promise<void>;
    HTMLMediaElement.prototype.play = function () {
      audio.add(this);
      return play.call(this);
    };
    return audio;
  });
  const audible = (src: string) =>
    players.evaluate(
      (audio, source) =>
        [...audio].some(
          (player) =>
            player.currentSrc.includes(source) &&
            player.currentTime > 0 &&
            player.volume > 0 &&
            !player.paused,
        ),
      src,
    );

  let releaseList!: () => void;
  const holdList = new Promise<void>((resolve) => {
    releaseList = resolve;
  });
  await page.route(`**/api/media?release_id=${catalog.release_id}`, async (route) => {
    await holdList;
    await route.continue();
  });
  const musicGate = Promise.withResolvers<void>();
  const bossGate = Promise.withResolvers<void>();
  const artGate = Promise.withResolvers<void>();
  const departedGate = Promise.withResolvers<void>();
  for (const [url, gate] of [
    [music, musicGate],
    [boss, bossGate],
    [picture, artGate],
    [departed, departedGate],
  ] as const) {
    await page.route(url, async (route) => {
      await gate.promise;
      await route.continue().catch(() => {});
    });
  }
  const requestFor = (url: string) => page.waitForRequest((req) => req.url() === url);
  const expectUnauthenticated = async (request: ReturnType<typeof requestFor>) =>
    expect(await (await request).headerValue("authorization")).toBeNull();
  const shown = (uri: string) => page.locator(`img[src="${uri}"]`);
  const visit = (previous: string, next: string) =>
    injectEvent({
      type: "location_changed",
      previous_location: previous,
      new_location: next,
      location_name: next,
      atmosphere: "",
      region: "Greyvale",
      ambient_sounds: market.id,
      time_of_day: "morning",
      connections: [],
      tags: [],
      map_locations: [],
    });
  try {
    await page.mouse.click(2, 2);
    const fetchList = page.waitForRequest((request) =>
      request.url().includes("/api/media?release_id="),
    );
    await injectSessionInit({
      release_id: catalog.release_id,
      soundscape_beds: { market_bustle: market.bed },
      location: {
        ...wire.events.temp_hp_session_clear.location,
        id: "accord_market_square",
        name: "Market Square",
        region: "Greyvale",
        district: "market",
        atmosphere: "Boots scuff against cobbles.",
        tags: ["safe"],
        ambient_sounds: market.id,
        map_position: { x: 0, y: 0, label: "Market Square", region: "Greyvale" },
      },
    });
    const listRequest = await fetchList;
    expect(await listRequest.headerValue("authorization")).toBe(headers.Authorization);
    await expect.poll(() => audible(market.bed!)).toBe(true);
    expect(await audible(market.url)).toBe(false);

    const objectResponse = page.waitForResponse(
      (response) => response.url() === market.url && response.ok(),
    );
    const pictureRequest = requestFor(picture);
    releaseList();
    const response = await objectResponse;
    expect(await response.request().headerValue("authorization")).toBeNull();
    await expect.poll(() => audible(market.url)).toBe(true);
    await expect.poll(() => audible(market.bed!)).toBe(false);
    await expectUnauthenticated(pictureRequest);
    artGate.resolve();
    await expect
      .poll(() => shown(picture).evaluate((img: HTMLImageElement) => img.naturalWidth))
      .toBeGreaterThan(0);
    await expect(shown(picture)).toBeVisible();

    const musicRequest = requestFor(music);
    await injectEvent({
      type: "combat_started",
      combat_id: "web-media",
      encounter_id: "web-media",
      difficulty: "easy",
      initiative_order: [],
    });
    await expectUnauthenticated(musicRequest);
    expect(await audible(music)).toBe(false);
    musicGate.resolve();
    await expect.poll(() => audible(music)).toBe(true);

    const combatEnd = (id: string) => ({
      type: "combat_ended",
      combat_id: id,
      outcome: "fled",
      xp_total: 0,
    });
    await injectEvent(combatEnd("web-media"));
    const bossRequest = requestFor(boss);
    await injectEvent({
      type: "combat_started",
      combat_id: "web-boss",
      encounter_id: "web-boss",
      difficulty: "hard",
      initiative_order: [],
    });
    await expectUnauthenticated(bossRequest);
    const waitingBoss = await players.evaluateHandle(
      (audio, source) => [...audio].find((player) => player.src === source),
      boss,
    );
    try {
      expect(await waitingBoss.evaluate((player) => player?.src)).toBe(boss);
      await injectEvent(combatEnd("web-boss"));
      const retired = await waitingBoss.evaluate((player) => player?.paused);
      expect(retired).toBe(true);
      bossGate.resolve();
      expect(await waitingBoss.evaluate((player) => player?.currentTime)).toBe(0);
    } finally {
      await waitingBoss.dispose();
    }

    const departedRequest = requestFor(departed);
    await visit("accord_market_square", "emris_study");
    await expectUnauthenticated(departedRequest);
    await visit("emris_study", "accord_market_square");
    departedGate.resolve();
    await expect(shown(departed)).toHaveCount(0);
    await expect(shown(picture)).toBeVisible();
  } finally {
    releaseList();
    musicGate.resolve();
    bossGate.resolve();
    artGate.resolve();
    departedGate.resolve();
    await players.dispose();
  }
});
