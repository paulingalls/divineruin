import { relative } from "node:path";
import { bunTestRun, isTestFile } from "./bun-test-targets";

type BunTask = {
  args: string[];
  owned: string[];
};

const tasks = (await Bun.stdin.json()) as Record<string, BunTask>;
const failures: string[] = [];
const owners = new Map<string, string>();
for (const [name, { args, owned }] of Object.entries(tasks)) {
  const test = args.indexOf("test");
  if (test < 1) continue;
  const command = args.slice(args.lastIndexOf("bun", test - 1));
  const run = await bunTestRun(name, command);
  const declared = new Set(owned.filter(isTestFile));
  for (const file of run.files) {
    const path = relative(process.cwd(), file);
    if (!declared.delete(path)) failures.push(`${name}: unowned Bun test ${path}`);
    const previous = owners.get(path);
    if (previous) failures.push(`${name}: Bun test ${path} is already owned by ${previous}`);
    owners.set(path, name);
  }
  for (const path of declared) failures.push(`${name}: owned Bun test ${path} is not selected`);
}
if (failures.length) throw new Error(failures.sort().join("\n"));
