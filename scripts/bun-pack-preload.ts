import { extname } from "node:path";
import { filePackSelection, readPackSelection, selectedPack } from "./bun-pack-selection";
import { isTestFile } from "./bun-test-targets";

const entry = Bun.main;
const pack = selectedPack(await filePackSelection(entry));
const launcherPack = process.env.BUN_TEST_PACK;
if (launcherPack && launcherPack !== pack) {
  throw new Error(`${entry}: file selection disagrees with the Bun test launcher`);
}
process.env.GAME_PACK_DIR = pack;

const loaders = {
  ".js": "js",
  ".jsx": "jsx",
  ".ts": "ts",
  ".tsx": "tsx",
  ".cjs": "js",
  ".mjs": "js",
  ".cts": "ts",
  ".mts": "ts",
} as const;

Bun.plugin({
  name: "bun-test-pack",
  setup(build) {
    build.onLoad({ filter: /[._](?:test|spec)\.(?:[jt]sx?|[cm][jt]s)$/ }, ({ path }) => {
      return Bun.file(path)
        .text()
        .then((contents) => {
          if (isTestFile(path) && selectedPack(readPackSelection(path, contents)) !== pack) {
            throw new Error(
              `${path}: mixed Bun test packs. Run bun scripts/bun-pack-test.ts bun test with the same targets.`,
            );
          }
          return { contents, loader: loaders[extname(path) as keyof typeof loaders] };
        });
    });
  },
});
