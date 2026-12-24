import { afterAll, beforeAll, describe, expect, mock, test } from "bun:test";
import { assertDbRequired } from "@divineruin/shared/test-util";
import { resolve } from "node:path";
import { sql } from "./db.ts";
import { TestSteps } from "./test-steps.ts";

const previous = {
  PORT: process.env.PORT,
  SERVER_HOST: process.env.SERVER_HOST,
  JWT_SECRET: process.env.JWT_SECRET,
  RATE_LIMIT_BYPASS: process.env.RATE_LIMIT_BYPASS,
};
process.env.JWT_SECRET = "ab".repeat(32);
process.env.RATE_LIMIT_BYPASS = "1";
const sends: { email: string; code: string; minutes: number }[] = [];
void mock.module("./email-transport.ts", () => ({
  sendVerificationEmail: (email: string, code: string, minutes: number) => {
    sends.push({ email, code, minutes });
    return Promise.resolve();
  },
}));
const { startServer } = await import("./index.ts");
const { verifyJwt } = await import("./auth.ts");
const hasDb = Boolean(process.env.DATABASE_URL);
test("required signin database is available", () => assertDbRequired(hasDb));

describe.skipIf(!hasDb)("invite-only sign-in through HTTP and operator CLI", () => {
  let server: Awaited<ReturnType<typeof startServer>>;
  const emails: string[] = [];
  function address() {
    const email = `friend-${crypto.randomUUID()}@mail.example.com`;
    emails.push(email);
    return email;
  }
  async function cli(signal: AbortSignal, ...args: string[]) {
    const child = Bun.spawn([process.execPath, "run", "allow", ...args], {
      signal,
      cwd: resolve(import.meta.dir, "../../.."),
      env: process.env,
      stdout: "pipe",
      stderr: "pipe",
    });
    const [status, stderr, stdout] = await Promise.all([
      child.exited,
      new Response(child.stderr).text(),
      new Response(child.stdout).text(),
    ]);
    return { status, stderr, stdout };
  }
  async function allow(steps: TestSteps, label: string, email: string) {
    const result = await steps.step(label, (signal) => cli(signal, ` ${email.toUpperCase()} `));
    expect(result, result.stderr).toMatchObject({ status: 0 });
    expect(result.stdout).toContain(new URL(process.env.DATABASE_URL!).host);
  }
  async function post(signal: AbortSignal, path: string, email: string, code?: string) {
    return fetch(new URL(`/api/auth/${path}`, server.url), {
      signal,
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, code }),
    });
  }
  async function login(steps: TestSteps, stage: string, email: string) {
    const normalized = ` ${email.toUpperCase()} `;
    const request = await steps.step(`${stage} request code`, (signal) =>
      post(signal, "request-code", normalized),
    );
    expect(request.status).toBe(200);
    const send = sends.at(-1)!;
    expect(send).toMatchObject({ email, minutes: 10 });
    expect(send.code).toMatch(/^\d{6}$/);
    const auth = await steps.step(`${stage} verify code`, async (signal) => {
      const response = await post(signal, "verify-code", normalized, send.code);
      expect(response.status).toBe(200);
      return (await response.json()) as { token: string; account_id: string; player_id: string };
    });
    expect(await steps.step(`${stage} verify JWT`, () => verifyJwt(auth.token))).toEqual({
      accountId: auth.account_id,
      playerId: auth.player_id,
    });
    return auth;
  }
  beforeAll(async () => {
    process.env.PORT = "0";
    process.env.SERVER_HOST = "127.0.0.1";
    const steps = new TestSteps();
    steps.start();
    server = await steps.step("start sign-in server", () => startServer());
  });
  afterAll(async () => {
    try {
      for (const email of emails) {
        await sql`DELETE FROM players WHERE account_id IN (SELECT id FROM accounts WHERE email=${email})`;
        await sql`DELETE FROM auth_codes WHERE account_id IN (SELECT id FROM accounts WHERE email=${email})`;
        await sql`DELETE FROM accounts WHERE email=${email}`;
        await sql`DELETE FROM signin_allowlist WHERE email=${email}`;
      }
    } finally {
      await server.stop(true);
      mock.restore();
      for (const [key, value] of Object.entries(previous)) {
        if (value === undefined) delete process.env[key];
        else process.env[key] = value;
      }
    }
  });
  describe("normalized membership", () => {
    const email = address();
    const steps = new TestSteps();
    beforeAll(async () => {
      steps.start();
      await allow(steps, "add normalized membership", email);
    });
    beforeAll(async () => {
      steps.start();
      await allow(steps, "add duplicate membership", email);
      const rows = await steps.step(
        "read normalized membership",
        () =>
          sql<
            { email: string; added_at: Date }[]
          >`SELECT email, added_at FROM signin_allowlist WHERE email=${email}`,
      );
      expect(rows).toHaveLength(1);
      expect(rows[0]!.added_at).toBeTruthy();
    });
    test("CLI adds one normalized membership and both first and returning sign-in succeed", async () => {
      steps.start();
      const before = sends.length;
      const first = await login(steps, "first sign-in", email);
      const returning = await login(steps, "returning sign-in", email);
      expect(returning.player_id).toBe(first.player_id);
      expect(sends.length - before).toBe(2);
      expect(
        await steps.step(
          "read account identity",
          () => sql`SELECT id FROM accounts WHERE email=${email}`,
        ),
      ).toEqual([{ id: first.account_id }]);
      expect(
        await steps.step(
          "read player identity",
          () => sql`SELECT player_id FROM players WHERE account_id=${first.account_id}`,
        ),
      ).toEqual([{ player_id: first.player_id }]);
    });
  });
  test("unlisted request returns the invitation message without account or email", async () => {
    const steps = new TestSteps();
    steps.start();
    const email = address();
    const before = sends.length;
    const response = await steps.step("request code for unlisted address", (signal) =>
      post(signal, "request-code", ` ${email.toUpperCase()} `),
    );
    expect(response.status).toBe(403);
    expect(await steps.step("read invitation response", () => response.json())).toEqual({
      error: "This playtest is invite-only",
    });
    expect(
      await steps.step(
        "read unlisted account",
        () => sql`SELECT id FROM accounts WHERE email=${email}`,
      ),
    ).toHaveLength(0);
    expect(sends.length).toBe(before);
  });
  test("removing membership denies a fresh valid code and future requests", async () => {
    const email = address();
    const steps = new TestSteps();
    steps.start();
    await allow(steps, "add membership before removal", email);
    const auth = await login(steps, "sign-in before removal", email);
    expect(
      (await steps.step("request fresh code", (signal) => post(signal, "request-code", email)))
        .status,
    ).toBe(200);
    const code = sends.at(-1)!.code;
    const active = await steps.step(
      "read fresh active code",
      () =>
        sql<
          { id: string }[]
        >`SELECT id FROM auth_codes WHERE account_id=${auth.account_id} AND code=${code} AND used=false AND expires_at>now()`,
    );
    expect(active).toHaveLength(1);
    for (let i = 0; i < 2; i++) {
      const result = await steps.step(`remove membership (call ${i + 1})`, (signal) =>
        cli(signal, "--remove", ` ${email.toUpperCase()} `),
      );
      expect(result, result.stderr).toMatchObject({ status: 0 });
    }
    expect(
      await steps.step(
        "read removed membership",
        () => sql`SELECT email FROM signin_allowlist WHERE email=${email}`,
      ),
    ).toHaveLength(0);
    expect(
      await steps.step(
        "read retained account",
        () => sql`SELECT id FROM accounts WHERE email=${email}`,
      ),
    ).toHaveLength(1);
    const response = await steps.step("verify code after removal", (signal) =>
      post(signal, "verify-code", email, code),
    );
    expect(response.status).toBe(403);
    expect(await steps.step("read invitation response", () => response.json())).toEqual({
      error: "This playtest is invite-only",
    });
    expect(
      await steps.step(
        "read unspent code",
        () => sql`SELECT id FROM auth_codes WHERE id=${active[0]!.id} AND used=false`,
      ),
    ).toHaveLength(1);
    const before = sends.length;
    const codes = await steps.step(
      "read codes before denied request",
      () =>
        sql<
          { id: string }[]
        >`SELECT id FROM auth_codes WHERE account_id=${auth.account_id} ORDER BY id`,
    );
    expect(
      (
        await steps.step("request code after removal", (signal) =>
          post(signal, "request-code", email),
        )
      ).status,
    ).toBe(403);
    expect(sends.length).toBe(before);
    expect(
      await steps.step(
        "read codes after denied request",
        () =>
          sql<
            { id: string }[]
          >`SELECT id FROM auth_codes WHERE account_id=${auth.account_id} ORDER BY id`,
      ),
    ).toEqual(codes);
  });
  describe("invalid operator inputs", () => {
    const email = address();
    const steps = new TestSteps();
    for (const [label, args] of [
      ["missing arguments", []],
      ["invalid address", ["invalid"]],
      ["missing removal address", ["--remove"]],
      ["extra arguments", [email, "extra"]],
      ["unknown option", ["--other", email]],
    ] as const) {
      beforeAll(async () => {
        steps.start();
        const result = await steps.step(label, (signal) => cli(signal, ...args));
        expect(result.status).not.toBe(0);
      });
    }
    test("invalid CLI input and argument shapes fail without writes", async () => {
      steps.start();
      expect(
        await steps.step(
          "check allowlist for writes",
          () => sql`SELECT email FROM signin_allowlist WHERE email=${email}`,
        ),
      ).toHaveLength(0);
      expect(
        await steps.step(
          "check accounts for writes",
          () => sql`SELECT id FROM accounts WHERE email=${email}`,
        ),
      ).toHaveLength(0);
    });
  });
});
