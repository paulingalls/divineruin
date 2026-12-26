import { expoStartEnv } from "./expo-start-env";
import { maestroLaunch } from "./maestro-launch";
import { SQL } from "bun";
import { resolve } from "node:path";
import { withOwnedProcesses, type OwnedProcesses } from "./native-transport-processes";
import { createRealOwnedSimulatorDeps, resolveOwnedSimulator } from "./owned-simulator";
import { withNativeOwnedBackend } from "./verify-patron-abilities";
import { mkdir } from "node:fs/promises";
import { developmentClientUrl } from "./verify-native-transport";

const root = resolve(import.meta.dir, "../../..");
const env = (extra: Record<string, string>) => ({
  ...Object.fromEntries(
    Object.entries(process.env).filter((e): e is [string, string] => e[1] !== undefined),
  ),
  ...extra,
});
async function port() {
  const server = Bun.serve({ hostname: "127.0.0.1", port: 0, fetch: () => new Response() });
  const p = server.port!;
  await server.stop(true);
  return p;
}
async function command(
  scope: OwnedProcesses,
  argv: string[],
  environment: Record<string, string>,
  cwd = root,
) {
  const child = scope.spawn(argv, { cwd, env: environment });
  const result = await scope.wait(child.exited);
  if (result !== 0) throw new Error(`${argv[0]} failed with status ${result}`);
}
async function ready(scope: OwnedProcesses, url: string, status = 200) {
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    try {
      if (
        (await fetch(url, { signal: AbortSignal.any([scope.signal, AbortSignal.timeout(1000)]) }))
          .status === status
      )
        return;
    } catch {
      scope.signal.throwIfAborted();
    }
    await scope.wait(Bun.sleep(200));
  }
  throw new Error(`Server did not become ready: ${url}`);
}

type Forward = (request: Request) => Promise<Response>;

export function createInventoryProxy(origin: string) {
  let intercept: ((req: Request) => Promise<Response | undefined>) | undefined;
  const forward: Forward = (request) => {
    const { pathname, search } = new URL(request.url);
    return fetch(new Request(`${origin}${pathname}${search}`, request));
  };
  const proxy = Bun.serve({
    hostname: "127.0.0.1",
    port: 0,
    async fetch(req) {
      const response = await intercept?.(req);
      if (response) return response;
      return forward(req);
    },
  });
  const proxyOrigin = `http://127.0.0.1:${proxy.port}`;
  return {
    origin: proxyOrigin,
    stop: () => proxy.stop(true),
    async withIntercept<T>(
      handle: (request: Request, forward: Forward) => Promise<Response | undefined>,
      run: () => Promise<T>,
    ): Promise<T> {
      intercept = (request) => {
        proxy.timeout(request, 0);
        return handle(request, forward);
      };
      try {
        return await run();
      } finally {
        intercept = undefined;
      }
    },
    async run(
      scope: OwnedProcesses,
      databaseUrl: string | undefined,
      maestro: (file: string, route: string, after: () => Promise<void>) => Promise<void>,
    ) {
      if (!databaseUrl) throw new Error("Native HTTP inventory requires DATABASE_URL");
      const sql = new SQL(databaseUrl);
      const email = `native-http-${crypto.randomUUID()}@example.com`;
      try {
        await sql`INSERT INTO signin_allowlist(email) VALUES(${email})`;
        const accounts = await sql<
          { id: string }[]
        >`INSERT INTO accounts(email) VALUES(${email}) RETURNING id`;
        const account = accounts.at(0);
        if (!account) throw new Error("Native HTTP fixture account was not created");
        await sql`INSERT INTO auth_codes(account_id,code,expires_at) VALUES(${account.id},'123456',now()+interval '10 minutes')`;
        const verified = await fetch(`${origin}/api/auth/verify-code`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ email, code: "123456" }),
        });
        if (!verified.ok) throw new Error(`Real auth failed: ${verified.status}`);
        const auth = (await verified.json()) as {
          token: string;
          account_id: string;
          player_id: string;
        };
        await sql`INSERT INTO player_inventory(player_id,item_id,data) VALUES(${auth.player_id},'oak_wood',${{ quantity: 2, equipped: false }})`;
        await sql`INSERT INTO player_inventory(player_id,item_id,tainted,data) VALUES(${auth.player_id},'oak_wood',true,${{ quantity: 1, equipped: false }})`;
        const seedMarks = `import asyncio, sys
import db
from db_mutations import add_inventory_item

async def main():
    try:
        for mark, quantity in [("thornwatch", 7), ("", 5)]:
            await add_inventory_item(sys.argv[1], "oak_wood", quantity, tainted=False, stolen_from=mark)
    finally:
        await db.close_all()

asyncio.run(main())`;
        await command(
          scope,
          ["uv", "run", "--frozen", "--project", ".", "python", "-c", seedMarks, auth.player_id],
          env({ DATABASE_URL: databaseUrl }),
          `${root}/apps/agent`,
        );
        let quantity = 2;
        let gets = 0;
        let hold = false;
        const observed: { quantity: number; runtime?: string }[] = [];
        let held: { snapshot: unknown; release: (response: Response) => void } | undefined;
        async function snapshot() {
          const res = await fetch(`${origin}/api/inventory`, {
            headers: { Authorization: `Bearer ${auth.token}` },
          });
          if (!res.ok) throw new Error(`Snapshot failed: ${res.status}`);
          return (await res.json()) as unknown;
        }
        async function advance() {
          quantity++;
          await sql`UPDATE player_inventory SET data=${{ quantity, equipped: false }} WHERE player_id=${auth.player_id} AND item_id='oak_wood' AND tainted=false AND stolen_from IS NULL`;
        }
        intercept = async (req) => {
          const path = new URL(req.url).pathname;
          if (path === "/observe") {
            observed.push((await req.json()) as (typeof observed)[number]);
            return new Response("observed");
          }
          if (path === "/fixture") return Response.json(auth);
          if (path === "/hold") {
            hold = true;
            return new Response("held");
          }
          if (path === "/advance") {
            const deadline = Date.now() + 5000;
            while (!held && Date.now() < deadline) await scope.wait(Bun.sleep(50));
            if (!held) return new Response("No pending snapshot to invalidate", { status: 409 });
            await advance();
            return Response.json(await snapshot());
          }
          if (path === "/release") {
            if (!held) return new Response("No held GET", { status: 409 });
            held.release(Response.json(held.snapshot));
            held = undefined;
            return new Response("released");
          }
          if (
            path === "/api/inventory" &&
            req.headers.get("Authorization") === `Bearer ${auth.token}`
          ) {
            gets++;
            if (hold) {
              hold = false;
              const data = await snapshot();
              return await new Promise<Response>((release) => {
                held = { snapshot: data, release };
              });
            }
          }
          return undefined;
        };
        try {
          const route = `divineruin://http-inventory-test?fixture=${encodeURIComponent(proxyOrigin)}`;
          let before = 0;
          let resumeFrom = 0;
          let initialRuntime: string | undefined;
          await maestro("http-inventory-refresh.yaml", route, async () => {
            await scope.wait(Bun.sleep(1000));
            before = gets;
            await scope.wait(Bun.sleep(7000));
            if (gets !== before) throw new Error("Background HUD continued authenticated polling");
            if (before < 1) throw new Error("Native HUD never requested a snapshot");
            initialRuntime = observed.findLast(({ quantity }) => quantity === 2)?.runtime;
            resumeFrom = observed.length;
            await advance();
            console.log(
              "Native HTTP acceptance: background pause passed; checking resume and stale GET refusal",
            );
          });
          await maestro("http-inventory-resume.yaml", route, async () => {
            await scope.wait(Bun.sleep(6000));
            if (held || gets < before + 2)
              throw new Error("Native stale GET was not exercised and refreshed");
            const immediate = observed.findIndex(({ quantity }) => quantity === 4);
            const resumedRuntime = observed
              .slice(resumeFrom, immediate < 0 ? undefined : immediate)
              .find(({ quantity }) => quantity === 3)?.runtime;
            if (
              typeof initialRuntime !== "string" ||
              !initialRuntime.trim() ||
              typeof resumedRuntime !== "string" ||
              !resumedRuntime.trim() ||
              initialRuntime !== resumedRuntime
            )
              throw new Error(
                `Native HTTP inventory runtime changed or missing across Home (quantity 2: ${initialRuntime}, quantity 3: ${resumedRuntime})`,
              );
            if (immediate < 0 || observed.slice(immediate).some(({ quantity }) => quantity !== 4))
              throw new Error("Native stale GET replaced immediate inventory");
          });
        } finally {
          intercept = undefined;
          held?.release(new Response("terminated", { status: 503 }));
        }
      } finally {
        try {
          await sql.begin(async (transaction) => {
            await transaction`DELETE FROM players WHERE account_id IN (SELECT id FROM accounts WHERE email=${email})`;
            await transaction`DELETE FROM auth_codes WHERE account_id IN (SELECT id FROM accounts WHERE email=${email})`;
            await transaction`DELETE FROM accounts WHERE email=${email}`;
            await transaction`DELETE FROM signin_allowlist WHERE email=${email}`;
          });
        } finally {
          await sql.close();
        }
      }
    },
  };
}
if (import.meta.main)
  await withOwnedProcesses(async (scope) => {
    const udid = await resolveOwnedSimulator(
      createRealOwnedSimulatorDeps(root),
      process.env.IOS_SIMULATOR_UDID,
    );
    const results = `${root}/test-results/http-inventory-native`;
    await mkdir(results, { recursive: true });
    await withNativeOwnedBackend(scope, root, env({}), results, async (backend) => {
      const proxy = createInventoryProxy(backend.EXPO_PUBLIC_API_URL);
      try {
        const nativeEnv = {
          ...backend,
          EXPO_PUBLIC_API_URL: proxy.origin,
          IOS_SIMULATOR_UDID: udid,
          CI: "1",
        };
        await command(
          scope,
          ["bun", "run", "--cwd", "apps/mobile", "verify:native-build"],
          nativeEnv,
        );
        const metroPort = await port();
        scope.spawn(["bun", "expo", "start", "--dev-client", "--port", String(metroPort)], {
          cwd: `${root}/apps/mobile`,
          env: { ...nativeEnv, ...expoStartEnv },
        });
        await ready(scope, `http://127.0.0.1:${metroPort}/status`);
        await proxy.run(scope, backend.DATABASE_URL, async (file, route, after) => {
          await command(
            scope,
            [
              ...maestroLaunch(),
              `--device=${udid}`,
              "test",
              `--test-output-dir=${results}`,
              "-e",
              `APP_LAUNCH_URL=${developmentClientUrl(metroPort)}`,
              "-e",
              `ROUTE_URL=${route}`,
              `${root}/apps/mobile/.maestro/${file}`,
            ],
            nativeEnv,
          );
          await after();
        });
      } finally {
        await proxy.stop();
      }
    });
  });
