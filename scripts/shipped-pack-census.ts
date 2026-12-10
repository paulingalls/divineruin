import { resolve } from "node:path";
import { filePackSelection, selectedPack } from "./bun-pack-selection";
import { isTestFile } from "./bun-test-targets";
import { bunTestOwners } from "./proof-bun-ownership";
import type { BunTask } from "./proof-bun-ownership";

const projects = {
  server: "apps/server",
  mobile: "apps/mobile",
  shared: "packages/shared",
  scripts: "scripts",
};

if (selectedPack("fixture") !== resolve("games/fixture")) {
  throw new Error("unflipped tree: the Bun default is not the fixture pack");
}

const owners = await bunTestOwners((await Bun.stdin.json()) as Record<string, BunTask>);
const census = {};
for (const [project, directory] of Object.entries(projects)) {
  const root = await Bun.file(directory).stat();
  if (!root.isDirectory() || !(root.mode & 0o444) || !(root.mode & 0o111)) {
    throw new Error(`Unreadable Bun project: ${directory}`);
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
  const pending = [];
  for (const path of [...files].sort()) {
    if ((await filePackSelection(resolve(path))) === "pending") pending.push(path);
  }
  Object.assign(census, { [project]: { total: files.size, pending } });
}
console.log(JSON.stringify(census));
