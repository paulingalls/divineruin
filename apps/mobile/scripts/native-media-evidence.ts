import type { OwnedProcesses } from "./native-transport-processes";

type Sample = {
  id: number;
  uri: string;
  currentTime: number;
  playing: boolean;
  gain: number;
  rate: number;
  cue?: string;
};
type Marker = { id: number; uri: string; event: "create" | "dispose" };
export type Observation = {
  runtime: string;
  generation: number;
  inCombat: boolean;
  locationId?: string;
  pictures: string[];
  cache: {
    leases: Record<string, number>;
    files: { name: string; size: number }[];
    limit: number;
    pending: string[];
  };
  events: Marker[];
  players: Sample[];
};

export async function until<T>(
  scope: OwnedProcesses,
  label: string,
  read: () => T | undefined | false | Promise<T | undefined | false>,
  timeoutMs = 30_000,
): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const value = await read();
    if (value !== undefined && value !== false) return value;
    await scope.wait(Bun.sleep(35));
  }
  throw new Error(`Timed out waiting for ${label}`);
}

/** Playback by a player created after `from`, so an earlier or fading player cannot satisfy it. */
export function startedSince(
  observations: Observation[],
  from: number,
  runtime: string,
  match: (uri: string) => boolean,
): boolean {
  const later = observations.slice(from).filter((observation) => observation.runtime === runtime);
  const created = new Set(
    later.flatMap(({ events }) =>
      events.filter(({ event, uri }) => event === "create" && match(uri)).map(({ id }) => id),
    ),
  );
  const own = later.map((observation) => ({
    ...observation,
    players: observation.players.filter(({ id }) => created.has(id)),
  }));
  return progressing(own, runtime, match);
}

export function progressing(
  observations: Observation[],
  runtime: string,
  match: (uri: string) => boolean,
  cue?: string,
): boolean {
  const recent = observations.filter((observation) => observation.runtime === runtime);
  return recent.some(({ players }, index) =>
    players.some(
      (player) =>
        match(player.uri) &&
        (cue === undefined || player.cue === cue) &&
        player.playing &&
        player.gain > 0 &&
        player.currentTime > 0 &&
        recent
          .slice(index + 1)
          .some(({ players }) =>
            players.some(
              (next) =>
                next.id === player.id && next.currentTime > player.currentTime && next.gain > 0,
            ),
          ),
    ),
  );
}

export function displayedSince(
  observations: Observation[],
  from: number,
  runtime: string,
  hash: string,
): boolean {
  return observations
    .slice(from)
    .some(
      (frame) =>
        frame.runtime === runtime &&
        frame.pictures.some((uri) => uri.startsWith("file:") && uri.endsWith(`/${hash}.png`)),
    );
}
