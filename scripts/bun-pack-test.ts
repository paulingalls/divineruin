import { relative } from "node:path";
import { filePackSelection, selectedPack, templateVariable } from "./bun-pack-selection";
import { bunPackRun } from "./bun-test-targets";
import { withDatabaseClone } from "./proof-db-clone";

const run = await bunPackRun("Bun pack launcher", Bun.argv.slice(2));
const groups = new Map<string, string[]>();
for (const file of run.files) {
  const pack = selectedPack(await filePackSelection(file));
  const files = groups.get(pack) ?? [];
  files.push(`./${relative(run.cwd, file)}`);
  groups.set(pack, files);
}

let status = 0;
for (const [pack, files] of groups) {
  const env = { ...process.env, ...run.services, GAME_PACK_DIR: pack, BUN_TEST_PACK: pack };
  const command = [process.execPath, ...run.flags, "test", ...files];
  const execute = (environment: Record<string, string | undefined>) =>
    Bun.spawn(command, {
      cwd: run.cwd,
      env: environment,
      stdout: "inherit",
      stderr: "inherit",
    }).exited;
  const code = run.clone
    ? await withDatabaseClone(templateVariable(pack), env, execute)
    : await execute(env);
  status ||= code;
}
process.exit(status);
