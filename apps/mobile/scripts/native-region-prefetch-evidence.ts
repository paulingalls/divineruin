import type { NativeMediaCache } from "./native-device";
import { startedSince, until, type Observation } from "./native-media-evidence";
import type { nativeMediaGates } from "./native-media-gates";
import type { OwnedProcesses } from "./native-transport-processes";

export type RegionMediaLoops = Record<
  | "market"
  | "forge"
  | "docks"
  | "temple"
  | "village"
  | "hollow"
  | "forest"
  | "inner"
  | "harborNight",
  string
>;

type Gates = ReturnType<typeof nativeMediaGates>;
type Publish = (step: string) => Promise<void>;
const localLoop = (hash: string) => (uri: string) =>
  uri.startsWith("file:") && uri.endsWith(`/${hash}.mp3`);

export async function verifyRegionQueue(
  scope: OwnedProcesses,
  runtime: string,
  loops: RegionMediaLoops,
  art: { departed: string; temple: string },
  gates: Gates,
  observations: Observation[],
  publish: Publish,
  cache: NativeMediaCache,
): Promise<void> {
  const { pending, requests } = gates;
  const docks = pending.get(loops.docks)!;
  await until(
    scope,
    "an unvisited dockside loop requested by the market list",
    () => docks.arrived,
  );
  if (
    requests.indexOf(loops.harborNight) < 0 ||
    requests.indexOf(loops.harborNight) > requests.indexOf(loops.docks)
  )
    throw new Error("The market's night loop did not lead dockside prefetch");

  await publish("init");
  const beforeForge = requests.length;
  const beforeForgePlayback = observations.length;
  await publish("accord_forge");
  const forge = pending.get(loops.forge)!;
  await until(scope, "forge demand alongside speculative dockside", () => forge.arrived);
  if (!requests.slice(beforeForge).includes(loops.forge) || gates.peak !== 2)
    throw new Error("Forge demand did not start in the remaining transfer slot");

  await until(scope, "forge bed playback while its loop is downloading", () =>
    startedSince(observations, beforeForgePlayback, runtime, (uri) =>
      uri.includes("guild_hall_bustle"),
    ),
  );

  const beforeReturn = observations.length;
  await publish("accord_market_square");
  await until(scope, "stored market playback while both transfers are held", () =>
    startedSince(observations, beforeReturn, runtime, localLoop(loops.market)),
  );
  await publish("accord_temple_row");
  await until(scope, "the temple scene with demand queued", () =>
    observations.some(
      (frame) => frame.runtime === runtime && frame.locationId === "accord_temple_row",
    ),
  );
  const temple = pending.get(loops.temple)!;
  if (temple.arrived) throw new Error("Temple demand exceeded the two-transfer limit");
  const beforeRelease = requests.length;
  forge.resolve();
  await until(scope, "temple demand ahead of speculation", () => temple.arrived);
  if (requests[beforeRelease] !== loops.temple)
    throw new Error("A speculative request overtook the queued temple loop");

  // Leave a speculative transfer running while a different region takes ownership of the queue.
  await publish("thornwall_old_growth_grove");
  await until(scope, "the grove taking over the session", () =>
    observations.some(
      (frame) => frame.runtime === runtime && frame.locationId === "thornwall_old_growth_grove",
    ),
  );
  const newQueue = requests.length;
  temple.resolve();
  await publish("night");
  await until(scope, "grove loop requested alongside held old-region prefetch", () =>
    requests.slice(newQueue).includes(loops.forest),
  );
  docks.resolve();
  await until(scope, "old dockside prefetch completing on disk", () =>
    cache.exists(`${loops.docks}.mp3`),
  );
  await until(scope, "the grove night loop cached", () => cache.exists(`${loops.forest}.mp3`));
  await waitForMediaQueue(scope, observations, runtime, "thornwall_old_growth_grove");
  if (
    requests.slice(newQueue).includes(art.departed) ||
    requests.slice(newQueue).includes(art.temple)
  )
    throw new Error("An obsolete queued picture was requested after the region changed");
  for (const digest of [loops.forge, loops.docks, loops.temple]) {
    if (requests.filter((hash) => hash === digest).length !== 1)
      throw new Error(`Demand and prefetch duplicated ${digest}`);
    if (
      observations.some(({ events }) =>
        events.some(({ event, uri }) => event === "create" && localLoop(digest)(uri)),
      )
    )
      throw new Error(`A departed scene played ${digest}`);
  }
  await publish("init");
  await waitForMediaQueue(scope, observations, runtime, "thornwall_old_growth_grove");
}

export async function waitForMediaQueue(
  scope: OwnedProcesses,
  observations: Observation[],
  runtime: string,
  locationId: string,
  pending: string[] = [],
): Promise<void> {
  await until(scope, `media queue settled at ${locationId}`, () => {
    const frame = observations.at(-1);
    return (
      frame?.runtime === runtime &&
      frame.locationId === locationId &&
      frame.cache.pending.toSorted().join() === pending.toSorted().join()
    );
  });
}

export async function verifyPrefetchedEntry(
  scope: OwnedProcesses,
  runtime: string,
  hash: string,
  gates: Gates,
  observations: Observation[],
  publish: Publish,
  cache: NativeMediaCache,
  music: string[],
): Promise<void> {
  await until(scope, "the Hollow loop on disk before the move", () => cache.exists(`${hash}.mp3`));
  const from = observations.length;
  const requests = gates.requests.length;
  await publish("hollow_incursion_site");
  const hollow = localLoop(hash);
  await until(scope, "the Hollow's own loop playing on arrival", () =>
    startedSince(observations, from, runtime, hollow),
  );
  const first = observations
    .slice(from)
    .flatMap(({ events }) => events)
    // Music downloads on its own schedule, so the departed scene's track can start during the move.
    .find(({ event, uri }) => event === "create" && !music.some((track) => localLoop(track)(uri)));
  if (!first || !hollow(first.uri) || gates.requests.slice(requests).includes(hash))
    throw new Error("The prefetched move started a different source or fetched the loop again");
}
