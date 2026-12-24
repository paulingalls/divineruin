type MediaObject = { key: string; source: string; data: string };

const contentTypes = new Map([
  ["mp3", "audio/mpeg"],
  ["png", "image/png"],
]);
const cacheControl = "public, max-age=31536000, immutable";

function required(name: string): string {
  const value = process.env[name]?.trim();
  if (!value) throw new Error(`${name} must be set to publish media`);
  return value;
}

function baseUrl(): URL {
  const url = new URL(required("MEDIA_BASE_URL"));
  if (
    !["http:", "https:"].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.search ||
    url.hash
  ) {
    throw new Error(
      "MEDIA_BASE_URL must be an HTTP(S) base URL without credentials, query or fragment",
    );
  }
  url.pathname = url.pathname.replace(/\/*$/, "/");
  return url;
}

async function request(stage: string, url: string | URL, options?: RequestInit): Promise<Response> {
  try {
    return await fetch(url, { ...options, redirect: "error", signal: AbortSignal.timeout(30_000) });
  } catch {
    throw new Error(`${stage} request failed`);
  }
}

async function publish(objects: MediaObject[]): Promise<void> {
  if (!objects.length) return;
  const base = baseUrl();
  const s3 = new Bun.S3Client({
    bucket: required("MEDIA_S3_BUCKET"),
    endpoint: required("MEDIA_S3_ENDPOINT"),
    region: required("MEDIA_S3_REGION"),
    accessKeyId: required("MEDIA_S3_ACCESS_KEY_ID"),
    secretAccessKey: required("MEDIA_S3_SECRET_ACCESS_KEY"),
  });
  for (const { key, source, data } of objects) {
    try {
      const [hash, extension] = key.split(".");
      const type = contentTypes.get(extension ?? "");
      if (!type) throw new Error("unsupported media extension");
      const object = s3.file(key);
      const head = await request("S3 HEAD", object.presign({ method: "HEAD", expiresIn: 60 }), {
        method: "HEAD",
      });
      if (head.status === 404) {
        const upload = await request("S3 PUT", object.presign({ method: "PUT", expiresIn: 60 }), {
          method: "PUT",
          headers: { "Content-Type": type, "Cache-Control": cacheControl, "If-None-Match": "*" },
          body: Buffer.from(data, "base64"),
        });
        await upload.body?.cancel();
        if (!upload.ok && upload.status !== 412)
          throw new Error(`S3 PUT returned ${upload.status}`);
      } else if (!head.ok) {
        throw new Error(`S3 HEAD returned ${head.status}`);
      }
      const response = await request("public GET", new URL(key, base));
      try {
        if (!response.ok) throw new Error(`public GET returned ${response.status}`);
        if (response.headers.get("content-type") !== type)
          throw new Error("wrong public Content-Type");
        const directives = new Set(
          response.headers.get("cache-control")?.toLowerCase().split(/,\s*/),
        );
        if (
          directives.size !== 3 ||
          !cacheControl.split(", ").every((directive) => directives.has(directive))
        ) {
          throw new Error("wrong public Cache-Control");
        }
        const actual = new Bun.CryptoHasher("sha256")
          .update(await response.arrayBuffer())
          .digest("hex");
        if (actual !== hash) throw new Error("public bytes do not match SHA-256");
      } finally {
        if (!response.bodyUsed) await response.body?.cancel();
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : "request failed";
      throw new Error(`${source} (${key}): ${message}`, { cause: error });
    }
  }
  console.log(`Verified ${objects.length} published media objects`);
}

try {
  await publish((await Bun.stdin.json()) as MediaObject[]);
} catch (error) {
  console.error(error instanceof Error ? error.message : "Media publish failed");
  process.exitCode = 1;
}
