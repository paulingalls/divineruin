import { spyOn } from "bun:test";
import { packFile } from "../../../../packages/shared/fixtures/pack-file";
import type { MediaRow } from "@/media/media-catalog";

type AuthoredRow = Omit<MediaRow, "url"> & { delivery: string; bed?: string };
const realTimeout = setTimeout;

export function settleMedia(): Promise<void> {
  return new Promise((resolve) => realTimeout(resolve, 0));
}

export async function authoredSoundscapes() {
  const manifest = (await Bun.file(packFile("audio_manifest.json")).json()) as AuthoredRow[];
  const rows = manifest
    .filter((row) => row.kind === "soundscape" && row.delivery === "remote")
    .map((row) => ({ ...row, url: `https://media.example.test/${row.sha256}.mp3` }));
  const beds = Object.fromEntries(rows.map((row) => [row.id, row.bed!]));
  const rowFor = (id: string) => {
    const row = rows.find((entry) => entry.id === id);
    if (!row) throw new Error(`Missing remote soundscape ${id}`);
    return row;
  };
  return {
    rows,
    beds,
    rowFor,
    serve: () =>
      spyOn(globalThis, "fetch").mockImplementation(
        Object.assign(() => Promise.resolve(Response.json({ media: rows })), {
          preconnect: fetch.preconnect,
        }),
      ),
  };
}
