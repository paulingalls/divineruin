import { API_ORIGIN } from "../ports.js";
import { expect, test } from "../fixtures/session.js";
import wire from "../../packages/shared/fixtures/event_wire.json" with { type: "json" };

test("the authored bed plays while the release list is pending, then the browser plays the listed URL", async ({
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

  const { page, injectSessionInit } = sessionPage;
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
    releaseList();
    const response = await objectResponse;
    expect(await response.request().headerValue("authorization")).toBeNull();
    await expect.poll(() => audible(market.url)).toBe(true);
    await expect.poll(() => audible(market.bed!)).toBe(false);
  } finally {
    releaseList();
    await players.dispose();
  }
});
