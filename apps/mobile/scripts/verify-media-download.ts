import { join } from "node:path";
import { readdir } from "node:fs/promises";
import { withCharacterFixture } from "./iron-resolve-fixture";
import type { createInventoryProxy } from "./verify-http-inventory";
import type { OwnedProcesses } from "./native-transport-processes";
import { applyNativeMediaRelease } from "./native-media-release";
import { progressing, startedSince, until, type Observation } from "./native-media-evidence";

type Proxy = ReturnType<typeof createInventoryProxy>;
export async function runMediaDownloadJourney(
  scope: OwnedProcesses,
  root: string,
  results: string,
  env: Record<string, string>,
  proxy: Proxy,
  maestro: (route: string) => Promise<void>,
): Promise<void> {
  const udid = env.IOS_SIMULATOR_UDID;
  if (!udid) throw new Error("Native media journey requires the owned simulator");
  const findContainer = scope.spawn(
    ["xcrun", "simctl", "get_app_container", udid, "com.divineruin.app", "data"],
    { cwd: root, capture: true },
  );
  const [container, status] = await Promise.all([
    new Response(findContainer.stdout).text(),
    scope.wait(findContainer.exited),
  ]);
  if (status !== 0) throw new Error("Native media journey could not locate its sandbox");
  const cache = join(container.trim(), "Library", "Caches", "release-media");
  const cacheFiles = () =>
    readdir(cache).catch((error: NodeJS.ErrnoException) => {
      if (error.code === "ENOENT") return [];
      throw error;
    });
  const authored = (await Bun.file(
    join(root, "games/divineruin/content/audio_manifest.json"),
  ).json()) as {
    id: string;
    sha256: string;
  }[];
  const sound = (id: string) => {
    const row = authored.find((row) => row.id === id);
    if (!row) throw new Error(`Missing authored ${id} loop`);
    return row.sha256;
  };
  const loops = {
    market: sound("market_bustle"),
    forge: sound("forge_hammering"),
    docks: sound("harbor_activity"),
    temple: sound("temple_row_chanting"),
    village: sound("village_night"),
    hollow: sound("hollow_wrongness"),
    tavern: sound("tavern_busy"),
  };
  await withCharacterFixture(proxy.origin, env.DATABASE_URL, async (_route, auth) => {
    const runId = crypto.randomUUID();
    const publishMedia = async (id: string) => {
      const ready = join(results, `media-${id}.json`);
      const child = scope.spawn(
        [
          "uv",
          "run",
          "--frozen",
          "python",
          "media_download_native_probe.py",
          auth.player_id,
          id,
          ready,
        ],
        { cwd: join(root, "apps/agent"), env, capture: true },
      );
      const logs = Promise.all([
        Bun.write(join(results, `media-probe-${id}.log`), child.stdout!),
        Bun.write(join(results, `media-probe-${id}-error.log`), child.stderr!),
      ]);
      try {
        const { port } = await until(scope, "the pinned media publisher", async () => {
          if (child.exitCode !== null)
            throw new Error("Media publisher exited before becoming ready");
          if (await Bun.file(ready).exists())
            return (await Bun.file(ready).json()) as { port: number };
        });
        return {
          origin: `http://127.0.0.1:${port}`,
          stop: async () => {
            await scope.stop(child);
            await logs;
          },
        };
      } catch (error) {
        await scope.stop(child);
        await logs;
        throw error;
      }
    };

    const first = await publishMedia(runId);
    let next: Awaited<ReturnType<typeof publishMedia>> | undefined;
    try {
      await exercise(
        scope,
        results,
        proxy,
        first.origin,
        runId,
        auth.token,
        loops,
        cache,
        cacheFiles,
        maestro,
        async () => {
          const row = await applyNativeMediaRelease(scope, root, results, env);
          next = await publishMedia(`${runId}-next`);
          return { publisher: next.origin, hash: row.sha256, size: row.size_bytes };
        },
      );
    } finally {
      await next?.stop();
      await first.stop();
    }
  });
}

async function exercise(
  scope: OwnedProcesses,
  results: string,
  proxy: Proxy,
  publisher: string,
  runId: string,
  apiToken: string,
  loops: Record<"market" | "forge" | "docks" | "temple" | "village" | "hollow" | "tavern", string>,
  cache: string,
  cacheFiles: () => Promise<string[]>,
  maestro: (route: string) => Promise<void>,
  publishNext: () => Promise<{ publisher: string; hash: string; size: number }>,
) {
  const hash = loops.market;
  let generation = 0;
  let cacheBudget: number | undefined;
  // The simulator belongs to this Proof checkout. Its cache can survive an app rebuild.
  for (const file of await cacheFiles()) {
    if (/^[a-f0-9]{64}\.[a-z0-9]{1,8}$|\.partial$/.test(file))
      await Bun.file(join(cache, file)).delete();
  }
  const observations: Observation[] = [];
  const eviction: { before?: string[]; after?: string[] } = {};
  const attempts: { started: number; finished?: number; files: string[] }[] = [];
  const joined = new Set<string>();
  const list = Promise.withResolvers<void>();
  const bytes = Promise.withResolvers<void>();
  const pending = new Map(
    [loops.forge, loops.docks, loops.temple, loops.tavern].map((digest) => [
      digest,
      { ...Promise.withResolvers<void>(), arrived: false },
    ]),
  );
  let active = 0;
  let peak = 0;
  let hasList = false;
  let offline = false;
  let state = "Media journey running";
  const violations: Error[] = [];
  const fixture = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(request) {
      const url = new URL(request.url);
      if (url.searchParams.get("run_id") !== runId)
        return new Response("Wrong run", { status: 403 });
      if (url.pathname === "/observe") {
        observations.push((await request.json()) as Observation);
        return new Response(state, {
          headers: {
            "X-Media-Generation": String(generation),
            ...(cacheBudget === undefined ? {} : { "X-Media-Cache-Budget": String(cacheBudget) }),
          },
        });
      }
      if (url.pathname === "/joined") {
        const runtime = url.searchParams.get("runtime");
        if (!runtime) return new Response("Missing player runtime", { status: 400 });
        const response = await fetch(`${publisher}/?step=init`, { method: "POST" });
        if (response.ok) joined.add(runtime);
        return response;
      }
      const response = await fetch(publisher);
      const body = (await response.json()) as Record<string, unknown>;
      return Response.json({ ...body, run_id: runId, api_token: apiToken });
    },
  });
  const route = `divineruin://media-download-test?endpoint=${encodeURIComponent(`http://127.0.0.1:${fixture.port}`)}&run_id=${runId}`;
  const publish = async (step: string) => {
    const response = await fetch(`${publisher}/?step=${step}`, { method: "POST" });
    if (!response.ok) throw new Error(await response.text());
  };
  const exerciseMedia = async () => {
    const bed = (uri: string) => uri.includes("rural_town_uneasy");
    const local = (uri: string) => uri.startsWith("file:") && uri.endsWith(`/${hash}.mp3`);

    const first = await until(
      scope,
      "LiveKit admission while the list is held",
      () => [...joined][0],
      60_000,
    );
    await until(scope, "authenticated release list request", () => hasList);
    await until(scope, "audible bundled bed while the list is held", () =>
      progressing(observations, first, bed),
    );
    list.resolve();
    await until(scope, "market object request", () => attempts[0]);
    await publish("cues");
    for (const cue of ["dice_roll", "quest_sting", "weapon_hit"]) {
      await until(scope, `bundled ${cue} playback during the held transfer`, () =>
        observations.some(
          ({ runtime, players }) =>
            runtime === first &&
            players.some(
              (player) => player.cue === cue && player.currentTime > 0 && player.gain > 0,
            ),
        ),
      );
    }
    if (!progressing(observations, first, bed))
      throw new Error("Market did not start its bed ahead of the download");
    bytes.resolve();

    const third = await until(
      scope,
      "a retry after a truncated response and a same-size corruption",
      () => {
        if (
          !attempts[2] &&
          observations.some(({ events }) =>
            events.some(({ event, uri }) => event === "create" && local(uri)),
          )
        )
          throw new Error("Unverified market bytes reached a native player");
        return attempts[2];
      },
    );
    if (violations.length) throw new AggregateError(violations, "Invalid native media requests");
    if (
      attempts.slice(1).some((attempt) => attempt.files.some((name) => name.endsWith(".partial")))
    )
      throw new Error("A retry started with a partial from the previous transfer");
    const firstAttempt = attempts.at(0);
    const secondAttempt = attempts.at(1);
    if (
      !firstAttempt?.finished ||
      !secondAttempt?.finished ||
      secondAttempt.started - firstAttempt.finished < 450 ||
      third.started - secondAttempt.finished < 900
    )
      throw new Error("Native media download did not back off after verification failed");
    await until(scope, "verified local market playback", () =>
      progressing(observations, first, local),
    );
    const expected = new Bun.CryptoHasher("sha256")
      .update(await Bun.file(join(cache, `${hash}.mp3`)).arrayBuffer())
      .digest("hex");
    if (expected !== hash) throw new Error("Native playback path contains unexpected bytes");
    await until(scope, "the bed to be retired after the market crossfade", () =>
      observations.some(
        ({ runtime, events }) =>
          runtime === first && events.some((event) => event.event === "dispose" && bed(event.uri)),
      ),
    );
    if (
      !observations.some(
        ({ runtime, players }) =>
          runtime === first &&
          players.some((player) => bed(player.uri) && player.playing && player.gain > 0) &&
          players.some((player) => local(player.uri) && player.playing && player.gain > 0),
      )
    ) {
      throw new Error(
        "Native evidence missed simultaneous bed and local audio during the crossfade",
      );
    }
    await publish("combat");
    await publish("accord_forge");
    await until(scope, "the first held object", () => pending.get(loops.forge)?.arrived);
    await publish("accord_dockside");
    await until(scope, "the second held object", () => pending.get(loops.docks)?.arrived);
    const beforeReturn = observations.length;
    await publish("accord_market_square");
    await until(scope, "a stored loop while both transfers are held", () =>
      startedSince(observations, beforeReturn, first, local),
    );
    await publish("accord_temple_row");
    await publish("combat-end");
    await scope.wait(Bun.sleep(200));
    if (pending.get(loops.temple)?.arrived || peak !== 2)
      throw new Error(`Expected two simultaneous downloads before the third. Peak ${peak}`);
    pending.get(loops.forge)!.resolve();
    await until(
      scope,
      "the third object after a transfer settled",
      () => pending.get(loops.temple)?.arrived,
    );
    pending.get(loops.docks)!.resolve();
    await until(scope, "the dockside file to settle before the temple file", () =>
      Bun.file(join(cache, `${loops.docks}.mp3`)).exists(),
    );
    pending.get(loops.temple)!.resolve();
    await until(scope, "the current temple loop", () =>
      progressing(observations, first, (uri) => uri.endsWith(`/${loops.temple}.mp3`)),
    );
    if (
      observations.some(({ events }) =>
        events.some(
          ({ uri, event }) =>
            event === "create" &&
            [loops.forge, loops.docks].some((loop) => uri.endsWith(`/${loop}.mp3`)),
        ),
      )
    )
      throw new Error("An obsolete transfer played or exceeded the two-transfer limit");

    const beforeVillage = observations.length;
    await publish("millhaven");
    await until(scope, "the stationary village day bed", () =>
      startedSince(observations, beforeVillage, first, bed),
    );
    await publish("night");
    await until(scope, "the stationary village night loop", () =>
      progressing(observations, first, (uri) => uri.endsWith(`/${loops.village}.mp3`)),
    );
    await publish("hollow_incursion_site");
    const hollow = (uri: string) => uri.endsWith(`/${loops.hollow}.mp3`);
    await until(scope, "the downloaded Hollow loop to drift", () =>
      observations.some(({ players }) =>
        players.some(
          ({ uri, currentTime, gain, rate }) =>
            hollow(uri) && currentTime > 0 && gain > 0 && rate !== 1,
        ),
      ),
    );
    await until(scope, "the downloaded Hollow loop to drop out and recover", () => {
      const frames = observations.flatMap(({ players }) =>
        players.filter(({ uri }) => hollow(uri)),
      );
      const firstAudible = frames.findIndex(({ gain }) => gain > 0);
      const gap = frames.findIndex(
        ({ gain }, index) => firstAudible !== -1 && index > firstAudible && gain === 0,
      );
      return gap !== -1 && frames.slice(gap + 1).some(({ gain }) => gain > 0);
    });
    await publish("accord_forge");
    await until(scope, "a second use of the older forge object", () =>
      progressing(observations, first, (uri) => uri.endsWith(`/${loops.forge}.mp3`)),
    );
    await publish("accord_market_square");
    offline = true;
    state = "Restart media app";
    const restarted = await until(scope, "a new runtime reconnecting with media offline", () =>
      [...joined].find((runtime) => runtime !== first),
    );
    await until(scope, "offline local playback after restart", () =>
      progressing(observations, restarted, local),
    );
    if (violations.length) throw new AggregateError(violations, "Invalid native media requests");
    offline = false;
    await publish("accord_hearthstone_tavern");
    const tavern = pending.get(loops.tavern)!;
    await until(scope, "a held object before session teardown", () => tavern.arrived);

    const next = await publishNext();
    const beforeApply = (await cacheFiles()).filter((file) => file.endsWith(".mp3"));
    eviction.before = beforeApply;
    const victim = `${loops.docks}.mp3`;
    if (!beforeApply.includes(victim))
      throw new Error("The LRU case did not populate its oldest file");
    const oldSize = beforeApply.reduce((sum, name) => sum + Bun.file(join(cache, name)).size, 0);
    cacheBudget = Math.max(oldSize, oldSize + next.size - Bun.file(join(cache, victim)).size);
    publisher = next.publisher;
    generation++;
    const newLoop = (uri: string) => uri.startsWith("file:") && uri.endsWith(`/${next.hash}.mp3`);
    await until(scope, "the newly published loop in the same app runtime", () =>
      progressing(observations, restarted, newLoop),
    );
    const expectedHash = new Bun.CryptoHasher("sha256")
      .update(await Bun.file(join(cache, `${next.hash}.mp3`)).arrayBuffer())
      .digest("hex");
    if (expectedHash !== next.hash)
      throw new Error("The new release player URI has the wrong bytes");
    eviction.after = await cacheFiles();
    const afterApply = new Set(eviction.after);
    if (
      afterApply.has(victim) ||
      beforeApply.some((file) => file !== victim && !afterApply.has(file))
    )
      throw new Error("Cache eviction did not use persisted access order");
    cacheBudget = next.size - 1;
    await until(scope, "an over-budget protected player file", async () => {
      const files = await cacheFiles();
      if (!files.includes(`${next.hash}.mp3`))
        throw new Error("Eviction removed the playing source");
      return files.length === 1;
    });
    tavern.resolve();
    await until(scope, "the retired session's HTTP transfer to settle", () => active === 0);
    await scope.wait(Bun.sleep(350));
    if (
      observations.some(({ events }) =>
        events.some(({ uri, event }) => event === "create" && uri.endsWith(`/${loops.tavern}.mp3`)),
      )
    )
      throw new Error("The retired session's download created a player");
    state = "Media journey complete";
  };
  try {
    await proxy.withIntercept(
      async (request, forward) => {
        const url = new URL(request.url);
        if (url.pathname === "/api/media") {
          if (offline) return new Response("Media offline", { status: 503 });
          if (
            request.headers.get("Authorization") !== `Bearer ${apiToken}` ||
            !url.searchParams.has("release_id")
          ) {
            violations.push(
              new Error("The app did not authenticate and pin the release list request"),
            );
            return new Response("Missing pinned authentication", { status: 401 });
          }
          hasList = true;
          await list.promise;
          return forward(request);
        }
        if (!url.pathname.startsWith("/media/")) return;
        if (request.headers.has("Authorization")) {
          violations.push(new Error("The app sent credentials to a media object"));
          return new Response("Unexpected credentials", { status: 400 });
        }
        if (offline) return new Response("Media offline", { status: 503 });
        const gate = pending.get(url.pathname.split("/").at(-1)?.split(".")[0] ?? "");
        if (gate) {
          const firstRequest = !gate.arrived;
          if (firstRequest) {
            gate.arrived = true;
            active++;
            peak = Math.max(peak, active);
          }
          try {
            await gate.promise;
            const response = await forward(request);
            return new Response(await response.arrayBuffer(), response);
          } finally {
            if (firstRequest) active--;
          }
        }
        if (!url.pathname.endsWith(`/${hash}.mp3`)) return;
        const attempt = { started: Date.now(), files: await cacheFiles(), finished: 0 };
        attempts.push(attempt);
        const number = attempts.length;
        if (number === 1) await bytes.promise;
        const response = await forward(request);
        if (!response.ok || number > 2) return response;
        const body = new Uint8Array(await response.arrayBuffer());
        if (number === 2) {
          const firstByte = body.at(0);
          if (firstByte === undefined) throw new Error("The market response contains no bytes");
          body[0] = firstByte ^ 1;
        }
        attempt.finished = Date.now();
        return new Response(number === 1 ? body.slice(0, body.length / 2) : body, {
          headers: { "Content-Type": "audio/mpeg" },
        });
      },
      async () => {
        const running = maestro(route);
        try {
          await Promise.race([
            exerciseMedia(),
            running.then(() => {
              throw new Error("Maestro finished before the native evidence was checked");
            }),
          ]);
          await running;
        } finally {
          if (state !== "Media journey complete") state = "Media journey failed";
          list.resolve();
          bytes.resolve();
          for (const gate of pending.values()) gate.resolve();
        }
      },
    );
  } finally {
    await fixture.stop(true);
    await Bun.write(
      join(results, "media-evidence.json"),
      JSON.stringify({ observations, attempts, peak, eviction }, null, 2),
    );
  }
}
