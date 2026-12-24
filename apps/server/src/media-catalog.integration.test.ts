import { afterAll, beforeAll, expect, test } from "bun:test";
import { resolve } from "node:path";
import { sql } from "./db.ts";

type Asset = {
  id: string;
  kind?: string;
  asset: string;
  delivery: string;
  sha256: string;
  size_bytes: number;
  loop?: boolean;
  duration_ms?: number;
  textures?: unknown[];
  bed?: string;
  mixing?: unknown;
};

const root = resolve(import.meta.dir, "../../..");
const fixture = resolve(root, "games/fixture");
const shipped = resolve(root, "games/divineruin");
const saved = {
  JWT_SECRET: Bun.env.JWT_SECRET,
  MEDIA_BASE_URL: Bun.env.MEDIA_BASE_URL,
  MEDIA_DIR: Bun.env.MEDIA_DIR,
  RATE_LIMIT_BYPASS: Bun.env.RATE_LIMIT_BYPASS,
  SERVER_HOST: Bun.env.SERVER_HOST,
  PORT: Bun.env.PORT,
};
const hash = (bytes: ArrayBuffer) => new Bun.CryptoHasher("sha256").update(bytes).digest("hex");
const load = async (pack: string, name: string) =>
  (await Bun.file(resolve(pack, "content", name + ".json")).json()) as Asset[];

let pack: string;
let server: Awaited<ReturnType<typeof import("./index.ts").startServer>> | undefined;
let authorization: string;
let first: string;
let second: string;
let pictureA: Asset;
let pictureB: Asset;
let audio: Asset[];

async function apply(): Promise<string> {
  const seed = Bun.spawn(
    ["uv", "run", "--frozen", "--project", "scripts", "python", "scripts/seed_content.py"],
    {
      cwd: root,
      env: {
        ...Bun.env,
        GAME_PACK_DIR: pack,
        SEED_PRODUCTION: "0",
        CONTENT_RELEASE: "",
        RELEASE_VERSION: "media-serve-test",
        CONTENT_CACHE_PREFIX: "media-serve-" + crypto.randomUUID() + ":",
      },
      stdout: "pipe",
      stderr: "pipe",
    },
  );
  const [exit, out, err] = await Promise.all([seed.exited, seed.stdout.text(), seed.stderr.text()]);
  if (exit !== 0) throw new Error(out + err);
  const [receipt] = await sql<{ id: string }[]>`
    SELECT id::text FROM public.content_releases ORDER BY content_releases.id DESC LIMIT 1
  `;
  return receipt!.id;
}

beforeAll(async () => {
  if (
    !Bun.env.DATABASE_URL ||
    !/^\/proof_bun_[a-f0-9]{32}$/.test(new URL(Bun.env.DATABASE_URL).pathname)
  ) {
    throw new Error("Run this suite through the server-media-catalog Proof task");
  }
  Bun.env.JWT_SECRET = "ab".repeat(32);
  const { signJwt } = await import("./auth.ts");
  const { startServer } = await import("./index.ts");
  pack = (await Bun.$`mktemp -d`.text()).trim();
  await Bun.$`cp -R ${fixture}/. ${pack}`;
  Bun.env.MEDIA_BASE_URL = "";
  Bun.env.MEDIA_DIR = resolve(pack, "generated");
  Bun.env.RATE_LIMIT_BYPASS = "1";
  Bun.env.SERVER_HOST = "127.0.0.1";
  Bun.env.PORT = "0";

  audio = await load(pack, "audio_manifest");
  const music = (await load(shipped, "audio_manifest")).find(({ id }) => id === "wonder")!;
  await Bun.write(resolve(pack, music.asset), Bun.file(resolve(shipped, music.asset)));
  audio.push(music);
  audio.find(({ id }) => id === "harbor_quiet")!.mixing = { level: 0.75, duck: 0.8 };
  await Bun.write(resolve(pack, "content/audio_manifest.json"), JSON.stringify(audio));

  [pictureA] = (await load(pack, "location_art")) as [Asset];
  first = await apply();
  const alternate = await Bun.file(
    resolve(root, "apps/mobile/assets/images/locations/loading_abstract.png"),
  ).arrayBuffer();
  await Bun.write(resolve(pack, pictureA.asset), alternate);
  pictureB = { ...pictureA, sha256: hash(alternate), size_bytes: alternate.byteLength };
  await Bun.write(resolve(pack, "content/location_art.json"), JSON.stringify([pictureB]));
  second = await apply();
  server = await startServer();
  authorization =
    "Bearer " + (await signJwt({ accountId: crypto.randomUUID(), playerId: crypto.randomUUID() }));
}, 30_000);

afterAll(async () => {
  await server?.stop(true);
  if (pack) await sql.close();
  for (const [key, value] of Object.entries(saved)) {
    if (value === undefined) delete Bun.env[key];
    else Bun.env[key] = value;
  }
  if (pack) await Bun.$`rm -rf ${pack}`;
});

const get = (path: string, signedIn = true) =>
  fetch(new URL(path, server!.url), { headers: signedIn ? { Authorization: authorization } : {} });

function expected(row: Asset) {
  const { id, kind, size_bytes, sha256, duration_ms, loop, textures, bed, mixing } = row;
  const extension = row.asset.split(".").at(-1);
  return {
    ...{
      id,
      kind: kind ?? "location_art",
      size_bytes,
      sha256,
      duration_ms,
      loop,
      textures,
      bed,
      mixing,
    },
    url: new URL(`/media/${sha256}.${extension}`, server!.url).href,
  };
}

async function expectRelease(query: string, release_id: string, picture: Asset) {
  const response = await get("/api/media" + query);
  expect(response.status).toBe(200);
  const body = (await response.json()) as {
    release_id: string;
    media: { id: string; url: string }[];
  };
  expect(body.release_id).toBe(release_id);
  const remote = audio.filter(({ delivery }) => delivery === "remote");
  expect(remote.map(({ id }) => id)).toContain("wonder");
  const rows = [...remote, picture].map(expected);
  const byId = (left: { id: string }, right: { id: string }) => left.id.localeCompare(right.id);
  const wireRows = JSON.parse(JSON.stringify(rows.sort(byId))) as typeof rows;
  expect(body.media.sort(byId)).toEqual(wireRows);
  for (const row of rows) {
    const asset = await get(row.url, false);
    expect(asset.status).toBe(200);
    expect(asset.headers.get("content-type")).toBe(
      row.kind === "location_art" ? "image/png" : "audio/mpeg",
    );
    const bytes = await asset.arrayBuffer();
    expect(bytes.byteLength).toBe(row.size_bytes);
    expect(hash(bytes)).toBe(row.sha256);
  }
}

test("an anonymous catalog request gets the authentication diagnostic", async () => {
  const response = await get(`/api/media?release_id=${second}`, false);
  expect(response.status).toBe(401);
  expect(await response.json()).toEqual({ error: "Unauthorized" });
});

test("both release catalogs resolve to their exact bytes on the first fetch after replacement", async () => {
  expect(first).not.toBe(second);
  expect(pictureA.sha256).not.toBe(pictureB.sha256);
  await expectRelease(`?release_id=${first}`, first, pictureA);
  await expectRelease(`?release_id=${second}`, second, pictureB);
  const live = await get("/api/media");
  expect(live.status).toBe(200);
  expect((await live.json()) as { release_id: string }).toMatchObject({ release_id: second });
});

test.each([
  ["9223372036854775807", 404, "Unknown media release 9223372036854775807"],
  ["", 400, "Invalid media release_id"],
  ["1x", 400, "Invalid media release_id"],
  ["0", 400, "Invalid media release_id"],
  ["9223372036854775808", 400, "Invalid media release_id"],
] as const)("rejects release_id %j", async (id, status, error) => {
  const response = await get(`/api/media?release_id=${id}`);
  expect(response.status).toBe(status);
  expect(await response.json()).toEqual({ error });
});

test("only exact keys of validated remote objects are locally served", async () => {
  const bundled = audio.find(({ delivery }) => delivery === "bundled")!;
  for (const key of [
    `${bundled.sha256}.mp3`,
    `${"0".repeat(64)}.png`,
    `${pictureB.sha256}.mp3`,
    "accord_dockside.png",
  ]) {
    const response = await get("/media/" + key, false);
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ error: "Media object not found" });
  }
});

test("a configured public prefix disables the local object route", async () => {
  Bun.env.MEDIA_BASE_URL = "https://media.example.invalid/catalog/v1";
  try {
    const response = await get(expected(pictureB).url, false);
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ error: "Media object not found" });
  } finally {
    Bun.env.MEDIA_BASE_URL = "";
  }
});
