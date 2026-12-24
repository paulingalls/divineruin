import { sql } from "./db.ts";
import { mediaBaseUrl } from "./env.ts";
import { mediaContentType } from "./media-url.ts";
import { parseJsonb } from "./parse-jsonb.ts";
import { releaseContext } from "./release-context.ts";

type MediaRow = {
  id: string;
  asset: string;
  delivery: "bundled" | "remote";
  size_bytes: number;
  sha256: string;
};
type AudioRow = MediaRow & {
  kind: string;
  loop?: boolean;
  duration_ms?: number;
  textures?: unknown[];
  bed?: string;
  mixing?: unknown;
};

function address(row: MediaRow, base: URL): string {
  const extension = row.asset.slice(row.asset.lastIndexOf("."));
  return new URL(row.sha256 + extension, base).href;
}

const refuse = (status: number, error: string) => Response.json({ error }, { status });
const maxReleaseId = 9223372036854775807n;

export async function handleMediaCatalog(request: Request): Promise<Response> {
  const url = new URL(request.url);
  const requested = url.searchParams.get("release_id");
  if (
    requested !== null &&
    (!/^[1-9][0-9]{0,18}$/.test(requested) || BigInt(requested) > maxReleaseId)
  ) {
    return refuse(400, "Invalid media release_id");
  }
  const id = requested ?? releaseContext.getStore()?.id;
  if (id == null) return refuse(503, "No content release is available. Run bun run seed");

  const [receipt] = await sql<{ audio: unknown; art: unknown }[]>`
    SELECT catalogs->'audio_manifest.json' AS audio, catalogs->'location_art.json' AS art
    FROM public.content_releases WHERE id = ${id}::bigint
  `;
  if (!receipt) return refuse(404, `Unknown media release ${id}`);
  const audio = parseJsonb<AudioRow[] | null>(receipt.audio);
  const art = parseJsonb<MediaRow[] | null>(receipt.art);
  if (audio === null || art === null)
    return refuse(404, `Release ${id} is missing its media catalog`);

  const base = mediaBaseUrl() ?? new URL("/media/", url);
  const media = [...audio, ...art.map((row): AudioRow => ({ ...row, kind: "location_art" }))]
    .filter((row) => row.delivery === "remote")
    .map((row) => {
      const { id, kind, size_bytes, sha256, loop, duration_ms, textures, bed, mixing } = row;
      return {
        id,
        kind,
        url: address(row, base),
        size_bytes,
        sha256,
        loop,
        duration_ms,
        textures,
        bed,
        mixing,
      };
    });
  return Response.json({ release_id: id, media });
}

export async function handleLocalMedia(key: string): Promise<Response> {
  if (mediaBaseUrl()) return refuse(404, "Media object not found");
  const [object] = await sql<{ data: Buffer }[]>`
    SELECT data FROM public.local_release_media WHERE key = ${key}
  `;
  if (!object) return refuse(404, "Media object not found");
  return new Response(object.data, { headers: { "Content-Type": mediaContentType(key) } });
}
