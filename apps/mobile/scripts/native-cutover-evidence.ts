import { join } from "node:path";
import { progressing, startedSince, until, type Observation } from "./native-media-evidence";
import type { nativeMediaGates } from "./native-media-gates";
import type { OwnedProcesses } from "./native-transport-processes";

type Gates = ReturnType<typeof nativeMediaGates>;
type Publish = (step: string) => Promise<void>;

async function verifyCached(scope: OwnedProcesses, cache: string, hash: string, suffix: string) {
  const file = Bun.file(join(cache, `${hash}.${suffix}`));
  await until(scope, `verified ${suffix} object ${hash}`, () => file.exists());
  const digest = new Bun.CryptoHasher("sha256").update(await file.arrayBuffer()).digest("hex");
  if (digest !== hash) throw new Error(`Unexpected cached bytes for ${file.name}`);
}

export async function verifyCombatMedia(
  scope: OwnedProcesses,
  runtime: string,
  tracks: { standard: string; boss: string },
  gates: Gates,
  observations: Observation[],
  publish: Publish,
  cache: string,
) {
  await until(scope, "the two initial combat requests", () => gates.requests.length >= 2);
  const pair = [tracks.standard, tracks.boss].sort();
  const initialPair = () => gates.requests.toSorted().join() === pair.join();
  if (!initialPair())
    throw new Error(`Combat tracks did not start first: ${gates.requests.join(", ")}`);
  const path = (hash: string) => (uri: string) =>
    uri.startsWith("file:") && uri.endsWith(`/${hash}.mp3`);
  const standard = path(tracks.standard);
  const boss = path(tracks.boss);
  const created = (match: (uri: string) => boolean) =>
    observations.some(
      (frame) =>
        frame.runtime === runtime &&
        frame.events.some(({ event, uri }) => event === "create" && match(uri)),
    );

  await publish("init");
  await publish("combat");
  await until(scope, "combat with the two tracks held", () =>
    observations.some((frame) => frame.runtime === runtime && frame.inCombat),
  );
  await publish("cues");
  for (const stem of ["dice_roll", "notification", "sword_clash"]) {
    await until(scope, `advancing bundled ${stem} while music is stalled`, () =>
      progressing(observations, runtime, (uri) => uri.includes(`/${stem}.mp3`)),
    );
  }
  if (!initialPair() || created(standard) || created(boss))
    throw new Error("Held combat music played early or warming issued extra requests");

  gates.pending.get(tracks.standard)!.resolve();
  await verifyCached(scope, cache, tracks.standard, "mp3");
  await until(scope, "combat music joins the ongoing fight", () =>
    progressing(observations, runtime, standard),
  );
  if (created(boss)) throw new Error("Boss music played in a standard fight");

  const advanceCombat = async (step: string, inCombat: boolean) => {
    const from = observations.length;
    await publish(step);
    await until(scope, step, () =>
      observations
        .slice(from)
        .some((frame) => frame.runtime === runtime && frame.inCombat === inCombat),
    );
  };
  await advanceCombat("combat-end", false);
  await advanceCombat("combat-hard", true);
  await advanceCombat("combat-end", false);
  gates.pending.get(tracks.boss)!.resolve();
  await verifyCached(scope, cache, tracks.boss, "mp3");
  const from = observations.length;
  await scope.wait(Bun.sleep(350));
  if (created(boss)) throw new Error("Boss music played after combat ended");

  await advanceCombat("combat-hard", true);
  await until(scope, "cached boss music during a later fight", () =>
    startedSince(observations, from, runtime, boss),
  );
  if (
    gates.requests.filter((hash) => hash === tracks.boss || hash === tracks.standard).length !== 2
  )
    throw new Error("Combat playback downloaded an already warmed file again");
  await advanceCombat("combat-end", false);
}

export async function verifyLocationMedia(
  scope: OwnedProcesses,
  runtime: string,
  art: { market: string; departed: string },
  gates: Gates,
  observations: Observation[],
  publish: Publish,
  cache: string,
) {
  const from = observations.length;
  const displayed = (hash: string, from: number) =>
    observations
      .slice(from)
      .some(
        (frame) =>
          frame.runtime === runtime &&
          frame.pictures.some((uri) => uri.startsWith("file:") && uri.endsWith(`/${hash}.png`)),
      );

  await publish("emris_study");
  const held = gates.pending.get(art.departed)!;
  await until(scope, "picture download in the study", () => held.arrived);
  await publish("accord_market_square");
  await until(scope, "market picture decoded after leaving the study", () =>
    displayed(art.market, from),
  );
  await verifyCached(scope, cache, art.market, "png");
  held.resolve();
  await verifyCached(scope, cache, art.departed, "png");
  await scope.wait(Bun.sleep(350));
  if (displayed(art.departed, from)) throw new Error("Departed location's picture appeared");
}
