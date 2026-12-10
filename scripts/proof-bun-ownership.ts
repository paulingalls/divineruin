import { relative } from "node:path";
import { bunPackRun, isTestFile } from "./bun-test-targets";

export type BunTask = {
  args: string[];
  owned: string[];
  needs: string[];
};

export async function bunTestOwners(tasks: Record<string, BunTask>) {
  const failures: string[] = [];
  const owners = new Map<string, string>();
  for (const [name, { args, owned, needs }] of Object.entries(tasks)) {
    const launcher = args.indexOf("scripts/bun-pack-test.ts");
    const test = args.indexOf("test");
    if (test < 1 && launcher < 0 && !owned.some(isTestFile)) continue;
    if (launcher < 0 || args[launcher - 1] !== "bun") {
      throw new Error(`${name}: Bun test task requires the pack launcher`);
    }
    const run = await bunPackRun(name, args.slice(launcher + 1));
    if (run.clone !== needs.includes("bun-stack")) {
      throw new Error(`${name}: Bun database clone mode disagrees with the provider`);
    }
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
  return owners;
}

if (import.meta.main) await bunTestOwners((await Bun.stdin.json()) as Record<string, BunTask>);
