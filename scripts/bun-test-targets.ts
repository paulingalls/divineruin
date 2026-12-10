import { relative, resolve } from "node:path";

const root = resolve(import.meta.dir, "..");
const config = (await Bun.file(resolve(root, "proof.yaml")).json()) as {
  inputs?: Record<string, unknown[]>;
  generate?: { inputs?: unknown[] };
};
const patterns = config.inputs?.["bun-test-files"];
const pattern = patterns?.[0];
if (
  typeof pattern !== "string" ||
  patterns?.length !== 1 ||
  !config.generate?.inputs?.includes("$bun-test-files")
) {
  throw new Error("proof.yaml generate.inputs must include the bun-test-files glob");
}

export const testFiles = new Bun.Glob(pattern);

export function isTestFile(path: string) {
  return testFiles.match(path) && !path.split("/").includes("node_modules");
}

export async function bunPackRun(name: string, args: string[]) {
  const command = [...args];
  const clone = command[0] === "--db-clone";
  if (clone) command.shift();
  const services: Record<string, string> = {};
  while (command[0] === "REQUIRE_DB=1" || command[0] === "REQUIRE_REDIS=1") {
    const [service] = command.shift()!.split("=");
    services[service!] = "1";
  }
  if (!clone && Object.keys(services).length)
    throw new Error(`${name}: required services need --db-clone`);
  return { ...(await bunTestRun(name, command)), clone, services };
}

async function bunTestRun(name: string, args: string[], start = process.cwd()) {
  const unsupported = () => new Error(`${name}: unsupported Bun test command`);
  const test = args.indexOf("test");
  if (args[0] !== "bun" || test < 1) throw unsupported();
  const flags = args.slice(1, test);
  if (flags.some((arg) => arg !== "--no-env-file" && !arg.startsWith("--env-file="))) {
    throw unsupported();
  }

  let cwd = start;
  const ignores: Bun.Glob[] = [];
  const paths: string[] = [];
  const options = args.slice(test + 1).values();
  for (const arg of options) {
    if (arg === "--cwd" || arg.startsWith("--cwd=")) {
      const directory = arg === "--cwd" ? options.next().value : arg.slice("--cwd=".length);
      if (!directory || directory.startsWith("-")) throw unsupported();
      cwd = resolve(start, directory);
    } else if (arg === "--path-ignore-patterns" || arg.startsWith("--path-ignore-patterns=")) {
      const pattern =
        arg === "--path-ignore-patterns"
          ? options.next().value
          : arg.slice("--path-ignore-patterns=".length);
      if (!pattern || pattern.startsWith("-")) throw unsupported();
      ignores.push(new Bun.Glob(pattern));
    } else if (arg && !arg.startsWith("-")) {
      paths.push(arg);
    } else {
      throw unsupported();
    }
  }

  const targets = paths.length ? paths : ["."];
  const files = new Set<string>();
  for (const target of targets) {
    const path = resolve(cwd, target);
    const stat = await Bun.file(path).stat();
    const matches = stat.isDirectory()
      ? [...testFiles.scanSync({ cwd: path })].sort().map((file) => resolve(path, file))
      : [path];
    for (const file of matches) {
      const local = relative(cwd, file);
      if (isTestFile(local) && !ignores.some((ignore) => ignore.match(local))) files.add(file);
    }
  }
  if (!files.size) throw new Error(`${name}: no Bun test files selected`);
  return { flags, cwd, files: [...files] };
}
