import { spyOn } from "bun:test";
import { packFile } from "../../../../packages/shared/fixtures/pack-file";
import type { MediaRow } from "@/media/media-catalog";

type AuthoredRow = Omit<MediaRow, "url"> & { delivery: string; bed?: string };
const realTimeout = setTimeout;

export function settleMedia(): Promise<void> {
  return new Promise((resolve) => realTimeout(resolve, 0));
}

export function serveMedia(rows: MediaRow[], response = Promise.resolve()) {
  return spyOn(globalThis, "fetch").mockImplementation(
    Object.assign(
      async () => {
        await response;
        return Response.json({ media: rows });
      },
      { preconnect: fetch.preconnect },
    ),
  );
}

export async function authoredMedia(kind: string): Promise<AuthoredRowWithUrl[]> {
  const filename = kind === "location_art" ? "location_art.json" : "audio_manifest.json";
  const manifest = (await Bun.file(packFile(filename)).json()) as AuthoredRow[];
  return manifest
    .filter((row) => (kind === "location_art" || row.kind === kind) && row.delivery === "remote")
    .map((row) => ({
      ...row,
      kind,
      url: `https://media.example.test/${row.sha256}.${kind === "location_art" ? "png" : "mp3"}`,
    }));
}

type AuthoredRowWithUrl = AuthoredRow & Pick<MediaRow, "url">;

export async function authoredSoundscapes() {
  const rows = await authoredMedia("soundscape");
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
    serve: () => serveMedia(rows),
  };
}
