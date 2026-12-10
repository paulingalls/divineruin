import { SQL } from "bun";
import { resolve } from "node:path";

type Environment = Record<string, string | undefined>;

export async function withDatabaseClone(
  templateKey: string,
  env: Environment,
  run: (env: Environment) => Promise<number>,
): Promise<number> {
  const admin = env.PROOF_ACCEPTANCE_ADMIN;
  const template = env[templateKey];
  const redis = env.PROOF_ACCEPTANCE_REDIS;
  if (!admin || !template || !/^[a-z][a-z0-9_]*$/.test(template) || !redis) {
    throw new Error(`Database clone requires a seeded provider with ${templateKey} and Valkey`);
  }
  const sql = new SQL(admin);
  const name = `proof_bun_${crypto.randomUUID().replaceAll("-", "")}`;
  const url = new URL(admin);
  url.pathname = `/${name}`;
  try {
    await sql.unsafe(`CREATE DATABASE "${name}" TEMPLATE "${template}"`);
    try {
      return await run({ ...env, DATABASE_URL: url.href, REDIS_URL: redis });
    } finally {
      await sql.unsafe(`DROP DATABASE "${name}" WITH (FORCE)`);
    }
  } finally {
    await sql.close();
  }
}

if (import.meta.main) {
  const command = Bun.argv.slice(2);
  if (!command.length || !process.env.PROOF_E2E_ARTIFACTS) {
    throw new Error("Playwright clone requires the E2E provider and a command");
  }
  const env = { ...process.env, GAME_PACK_DIR: resolve(import.meta.dir, "../games/divineruin") };
  const status = await withDatabaseClone(
    "PROOF_ACCEPTANCE_TEMPLATE",
    env,
    (environment) =>
      Bun.spawn(command, {
        cwd: resolve(import.meta.dir, "../e2e"),
        env: environment,
        stdout: "inherit",
        stderr: "inherit",
      }).exited,
  );
  process.exit(status);
}
