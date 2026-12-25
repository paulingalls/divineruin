import { Socket } from "node:net";

const OWNER = new URL("./worktree-common.sh", import.meta.url).pathname;

export type OwnershipIntent = "settings" | "create" | "connect" | "reuse" | "destroy";

export interface LifecycleDeps {
  authorizeRuntime(databaseUrl: string, redisUrl?: string): Promise<void>;
  authorize(intent: OwnershipIntent): Promise<void>;
  compose(intent: OwnershipIntent, ...args: string[]): Promise<number>;
  reachable(host: string, port: number): Promise<boolean>;
}

export function parseHostPort(databaseUrl: string): { host: string; port: number } {
  const url = new URL(databaseUrl);
  return { host: url.hostname, port: Number(url.port) || 5432 };
}

export function isReachable(host: string, port: number, timeoutMs = 1000): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = new Socket();
    const finish = (ok: boolean) => {
      socket.destroy();
      resolve(ok);
    };
    socket.setTimeout(timeoutMs);
    socket.once("connect", () => finish(true));
    socket.once("timeout", () => finish(false));
    socket.once("error", () => finish(false));
    try {
      socket.connect(port, host);
    } catch {
      finish(false);
    }
  });
}

async function runOwner(...args: string[]): Promise<{ exit: number; stderr: string }> {
  const proc = Bun.spawn(["bash", OWNER, ...args], { stdout: "inherit", stderr: "pipe" });
  const stderr = await new Response(proc.stderr).text();
  return { exit: await proc.exited, stderr };
}

async function authorize(intent: OwnershipIntent): Promise<void> {
  const result = await runOwner("authorize", intent);
  if (result.exit !== 0)
    throw new Error(result.stderr.trim() || `ownership check failed (${result.exit})`);
}

export async function authorizeRuntime(
  databaseUrl: string,
  redisUrl?: string,
  runner: (...args: string[]) => Promise<OwnerResult> = runOwner,
): Promise<void> {
  const result = await runner("authorize-runtime", databaseUrl, redisUrl ?? "");
  if (result.exit !== 0)
    throw new Error(result.stderr.trim() || `runtime ownership check failed (${result.exit})`);
}

async function compose(intent: OwnershipIntent, ...args: string[]): Promise<number> {
  const result = await runOwner("compose", intent, ...args);
  if (result.stderr) process.stderr.write(result.stderr);
  return result.exit;
}

type OwnerResult = { exit: number; stderr: string };

const defaults: LifecycleDeps = {
  authorizeRuntime,
  authorize,
  compose,
  reachable: isReachable,
};

export async function ensureDbUp(deps: LifecycleDeps = defaults): Promise<boolean> {
  const databaseUrl = process.env.DATABASE_URL;
  if (!databaseUrl) throw new Error("DATABASE_URL is not set");
  const { host, port } = parseHostPort(databaseUrl);
  await deps.authorizeRuntime(databaseUrl, process.env.REDIS_URL);
  if (await deps.reachable(host, port)) {
    await deps.authorize("connect");
    return false;
  }

  console.log(
    `[db-lifecycle] Postgres not reachable at ${host}:${port} — starting owned Compose project...`,
  );
  const upExit = await deps.compose("create", "up", "-d", "--wait", "--wait-timeout", "60");
  if (upExit !== 0) throw new Error(`owned docker compose up --wait failed (exit ${upExit})`);
  return true;
}

export async function stopIfStarted(
  started: boolean,
  deps: LifecycleDeps = defaults,
): Promise<void> {
  if (!started) return;
  const exit = await deps.compose("destroy", "stop");
  if (exit !== 0) throw new Error(`owned \`docker compose stop\` failed (exit ${exit})`);
}
