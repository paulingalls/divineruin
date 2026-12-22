import { expect, test } from "bun:test";
import { SignJWT } from "jose";
import { valkeyRelay } from "./test-fixtures/valkey-relay.ts";
import { sql } from "./db.ts";
import { codePath, launch, resources, secret } from "./test-fixtures/rate-limit-server.ts";

test("a real Valkey command failure reaches HTTP 500 before auth or email work", async () => {
  const data = await resources(),
    server = await launch();
  try {
    const email = await data.address(),
      controlEmail = await data.address(),
      control = "198.19.0.1",
      target = "198.19.0.2";
    data.track("ip", control);
    const k = data.track("ip", target);
    const send = (ip: string, address = email) =>
      server.request(codePath, { "X-Forwarded-For": ip }, { email: address });
    expect((await send(control, controlEmail)).status).toBe(200);
    expect(await data.codes(controlEmail)).toBe(1);
    const emails = server.logs().split("rate-limit email sent").length;
    await Bun.redis.send("LPUSH", [k, "wrong-type"]);
    await Bun.redis.send("PEXPIRE", [k, "60000"]);
    expect((await send(target)).status).toBe(500);
    const healthBucket = data.track("ip", target, healthPath);
    await Bun.redis.send("LPUSH", [healthBucket, "wrong-type"]);
    const beforeHealth = server.logs().length;
    expect((await server.request(healthPath, { "X-Forwarded-For": target })).status).toBe(500);
    expect(server.logs().slice(beforeHealth)).toContain("Server request failed");
    expect(await data.codes(email)).toBe(0);
    expect(await sql`SELECT id FROM accounts WHERE email=${email}`).toHaveLength(0);
    expect(server.logs().split("rate-limit email sent").length).toBe(emails);
    expect(server.proc.exitCode).toBeNull();
  } finally {
    await server.stop();
    await data.cleanup();
  }
});

const healthPath = "/api/health";
const health = (valkey: "ok" | "unavailable") => ({
  status: valkey,
  dependencies: { postgres: "ok", valkey },
});

for (const [mode, ip] of [
  ["refused", "198.19.1.1"],
  ["handshake", "198.19.1.2"],
  ["command", "198.19.1.3"],
] as const) {
  test(`Valkey ${mode} bounds HTTP errors and keeps failed sign-ins side-effect free`, async () => {
    const data = await resources();
    const relay = valkeyRelay();
    try {
      const server = await launch({ REDIS_URL: relay.url });
      try {
        const email = await data.address();
        const bucket = data.track("ip", ip);
        data.track("ip", ip, healthPath);
        const headers = { "X-Forwarded-For": ip };
        const send = () => server.request(codePath, headers, { email }, "POST", 2200);
        relay.set(mode);
        const requests = mode === "command" ? 1 : 4;
        const [elapsed, errors] = await Promise.all([
          Promise.all(
            Array.from({ length: requests }, async () => {
              const start = performance.now();
              const response = await send();
              await response.text();
              expect(response.status).toBe(500);
              return performance.now() - start;
            }),
          ),
          (async () => {
            const start = performance.now();
            const response = await server.request(healthPath, headers, undefined, "GET", 2200);
            const body = await response.text();
            return { status: response.status, body, elapsed: performance.now() - start };
          })(),
        ]);
        console.log(
          `${mode}: ordinary ${Math.max(...elapsed).toFixed(0)} ms, health ${errors.elapsed.toFixed(0)} ms`,
        );
        expect(Math.max(...elapsed)).toBeLessThan(1000);
        expect(errors.elapsed).toBeLessThan(2000);
        expect(errors.status).toBe(503);
        expect(JSON.parse(errors.body)).toEqual(health("unavailable"));
        if (mode === "refused") {
          expect((await server.request("/api/activities", headers)).status).toBe(500);
        }
        expect(server.logs()).toContain("RateLimiterUnavailable");
        expect(await data.codes(email)).toBe(0);
        expect(await sql`SELECT id FROM accounts WHERE email=${email}`).toHaveLength(0);
        expect(server.logs()).not.toContain("rate-limit email sent");

        if (mode !== "command") {
          relay.set("pass");
          expect(await Bun.redis.get(bucket)).toBeNull();
          const statuses = [];
          for (let n = 0; n < 3; n++) statuses.push((await send()).status);
          expect(await Bun.redis.get(bucket)).toBe("3");
          expect(statuses).toEqual([200, 200, 200]);
          expect((await send()).status).toBe(429);
          const recoveredCount = await Bun.redis.get(bucket);
          expect(recoveredCount).toBe("4");
          console.log(
            `${mode}: recovered counter ${recoveredCount} after three admitted requests and one 429`,
          );
          expect(await data.codes(email)).toBe(3);
          expect(server.logs().match(/rate-limit email sent/g)).toHaveLength(3);
        }
      } finally {
        await server.stop();
      }
    } finally {
      relay.close();
      await data.cleanup();
    }
  });
}

test("healthy health checks keep the default ceiling and rate-limit response", async () => {
  const data = await resources();
  const server = await launch();
  try {
    const ip = "198.19.2.1";
    data.track("ip", ip, healthPath);
    const request = () => server.request(healthPath, { "X-Forwarded-For": ip });
    for (let n = 0; n < 30; n++) {
      const response = await request();
      expect(response.status).toBe(200);
      expect(await response.json()).toEqual(health("ok"));
    }
    const response = await request();
    expect(response.status).toBe(429);
    expect(await response.json()).toEqual({ error: "Too many requests" });
    expect(Number(response.headers.get("Retry-After"))).toBeWithin(1, 61);
    expect(response.headers.get("Access-Control-Allow-Origin")).toBeTruthy();
  } finally {
    await server.stop();
    await data.cleanup();
  }
});

test("recap bounds a stalled session command and reconnects on the same server", async () => {
  const data = await resources();
  const relay = valkeyRelay();
  try {
    const server = await launch({ REDIS_URL: relay.url });
    try {
      const player = await data.player();
      data.track("player", player, "/api/session/recap");
      const authorization = await new SignJWT({ sub: crypto.randomUUID(), pid: player })
        .setProtectedHeader({ alg: "HS256" })
        .setExpirationTime("1h")
        .sign(Buffer.from(secret, "hex"));
      const request = () =>
        server.request(
          "/api/session/recap",
          { Authorization: `Bearer ${authorization}` },
          undefined,
          "GET",
          2200,
        );
      const empty = { error: "Recap not found" };
      expect(await (await request()).json()).toEqual(empty);
      relay.set("session");
      const start = performance.now();
      const stalled = await request();
      await stalled.text();
      expect(stalled.status).toBe(500);
      expect(performance.now() - start).toBeLessThan(2000);
      relay.set("reconnect");
      const recovered = await request();
      expect(recovered.status).toBe(404);
      expect(await recovered.json()).toEqual(empty);
    } finally {
      await server.stop();
    }
  } finally {
    relay.close();
    await data.cleanup();
  }
});
