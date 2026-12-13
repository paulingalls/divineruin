import { relative, resolve } from "node:path";
import { filePackSelection, selectedPack } from "./bun-pack-selection";
import { isTestFile } from "./bun-test-targets";
import { bunTestOwners } from "./proof-bun-ownership";
import type { BunTask } from "./proof-bun-ownership";

const projects = {
  server: "apps/server",
  mobile: "apps/mobile",
  shared: "packages/shared",
  scripts: "scripts",
  web: "apps/web",
  "design-tokens": "packages/design-tokens",
};

if (selectedPack("fixture") !== resolve("games/fixture")) {
  throw new Error("unflipped tree: the Bun default is not the fixture pack");
}

const owners = await bunTestOwners((await Bun.stdin.json()) as Record<string, BunTask>);
const projectDirectories = Object.values(projects);
const unmapped = [...owners.keys()].filter(
  (path) => !projectDirectories.some((directory) => path.startsWith(`${directory}/`)),
);
if (unmapped.length) {
  throw new Error(`Proof-owned Bun tests outside census projects: ${unmapped.sort().join(", ")}`);
}
const census = {};
for (const [project, directory] of Object.entries(projects)) {
  if (!(await Bun.file(directory).stat()).isDirectory()) {
    throw new Error(`Not a Bun project directory: ${directory}`);
  }
  const listed = Bun.spawnSync(
    ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", directory],
    { stderr: "inherit" },
  );
  if (listed.exitCode) throw new Error(`Cannot list Bun tests in ${directory}`);
  const files = new Set(listed.stdout.toString().split("\0").filter(isTestFile));
  if (!files.size) throw new Error(`Empty Bun test project: ${project}`);
  const executed = [...owners.keys()].filter((path) => path.startsWith(`${directory}/`));
  const unexecuted = [...files].filter((path) => !owners.has(path));
  const unlisted = executed.filter((path) => !files.has(path));
  if (unexecuted.length || unlisted.length) {
    throw new Error(
      `${project}: Bun execution inventory mismatch: ${[...unexecuted, ...unlisted].sort().join(", ")}`,
    );
  }
  const selections = {};
  for (const path of [...files].sort()) {
    const pack = selectedPack(await filePackSelection(resolve(path)));
    Object.assign(selections, { [path]: relative(process.cwd(), pack) });
  }
  Object.assign(census, { [project]: selections });
}
console.log(JSON.stringify(census));
