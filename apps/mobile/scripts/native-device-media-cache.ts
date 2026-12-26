import { readdir, stat } from "node:fs/promises";
import { join } from "node:path";
import type { NativeMediaCache } from "./native-device";

function missing(error: unknown): boolean {
  if ((error as NodeJS.ErrnoException).code === "ENOENT") return false;
  throw error;
}

export function createSimulatorMediaCache(container: () => Promise<string>): NativeMediaCache {
  const directory = async () =>
    join((await container()).trim(), "Library", "Caches", "release-media");
  const file = async (name: string) => Bun.file(join(await directory(), name));
  return {
    async list() {
      return readdir(await directory()).catch((error: unknown) => {
        missing(error);
        return [];
      });
    },
    async remove(name) {
      await (await file(name)).delete();
    },
    async exists(name) {
      const path = join(await directory(), name);
      return stat(path).then(() => true, missing);
    },
    async size(name) {
      return (await stat(join(await directory(), name))).size;
    },
    async sha256(name) {
      return new Bun.CryptoHasher("sha256")
        .update(await (await file(name)).arrayBuffer())
        .digest("hex");
    },
  };
}

export function createAndroidMediaCache(
  runAs: (script: string) => Promise<string>,
): NativeMediaCache {
  const cache = "cache/release-media";
  const path = (name: string) => {
    if (!/^[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9]+)+$/.test(name))
      throw new Error(`Invalid Android media cache basename: ${name}`);
    return `${cache}/${name}`;
  };
  // run-as starts in the installed app data directory. Check search access before testing absence.
  const readable = "test -r cache && test -x cache";
  const searchable = `test -r ${cache} && test -x ${cache}`;
  return {
    async list() {
      const output = await runAs(
        `${readable} && if test -e ${cache}; then ${searchable} && ls -1A ${cache}; fi`,
      );
      return output.trim() ? output.trimEnd().split(/\r?\n/) : [];
    },
    async remove(name) {
      await runAs(`rm ${path(name)}`);
    },
    async exists(name) {
      const target = path(name);
      const output = (
        await runAs(
          `${readable} || exit 1; if test -e ${cache}; then ${searchable} || exit 1; fi; ` +
            `if test -f ${target}; then echo present; else echo absent; fi`,
        )
      ).trim();
      if (output !== "present" && output !== "absent")
        throw new Error(`Unexpected Android media cache presence for ${name}: ${output}`);
      return output === "present";
    },
    async size(name) {
      const output = (await runAs(`stat -c %s ${path(name)}`)).trim();
      const bytes = Number(output);
      if (!/^\d+$/.test(output) || !Number.isSafeInteger(bytes))
        throw new Error(`Invalid Android media cache size for ${name}: ${output}`);
      return bytes;
    },
    async sha256(name) {
      const output = (await runAs(`sha256sum ${path(name)}`)).trim();
      const digest = output.match(/^([a-f0-9]{64})\s+/)?.[1];
      if (!digest) throw new Error(`Invalid Android media cache hash for ${name}: ${output}`);
      return digest;
    },
  };
}
