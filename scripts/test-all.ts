// Runs the unit/integration test suites concurrently and aggregates their exit
// codes. Exits non-zero if any lane fails (safe for pre-commit / CI). Full output
// is captured per lane and printed on completion to keep the streams from
// interleaving; a periodic one-line heartbeat per lane shows live progress so a
// slow lane (python is the longer one) isn't a silent wait.
//
// Acceptance runs in the sprint hook (see ADR 0003). Paid scenarios require
// separate approval for each specific run; sprint close does not authorize them.

import { ensureDbUp, stopIfStarted } from "./ensure-db.ts";

type Lane = { name: string; cmd: string[] };
type Result = { name: string; stdout: string; stderr: string; exitCode: number };

const HEARTBEAT_MS = 15_000;

const lanes: Lane[] = [
  { name: "bun (every workspace lane in `bun run test`)", cmd: ["bun", "run", "test"] },
  { name: "python (Proof agent-python)", cmd: ["bun", "run", "test:python"] },
];

async function runLane(lane: Lane): Promise<Result> {
  const proc = Bun.spawn(lane.cmd, { stdout: "pipe", stderr: "pipe" });
  const startedAt = Date.now();
  const heartbeat = setInterval(() => {
    console.log(
      `... still running: ${lane.name} (${Math.round((Date.now() - startedAt) / 1000)}s)`,
    );
  }, HEARTBEAT_MS);
  try {
    const [stdout, stderr, exitCode] = await Promise.all([
      new Response(proc.stdout).text(),
      new Response(proc.stderr).text(),
      proc.exited,
    ]);
    return { name: lane.name, stdout, stderr, exitCode };
  } finally {
    clearInterval(heartbeat);
  }
}

// Both lanes connect to the docker-compose Postgres; start it if it isn't up and
// stop only what we started (never the pre-existing dev DB). See ensure-db.ts.
const startedDb = await ensureDbUp();

let results: Result[];
try {
  results = await Promise.all(lanes.map(runLane));
} finally {
  await stopIfStarted(startedDb);
}

for (const r of results) {
  const status = r.exitCode === 0 ? "PASS" : "FAIL";
  console.log(`\n===== ${r.name} [${status}] =====`);
  if (r.stdout.trim()) console.log(r.stdout.trimEnd());
  if (r.stderr.trim()) console.error(r.stderr.trimEnd());
}

const failed = results.filter((r) => r.exitCode !== 0);
if (failed.length > 0) {
  console.error(`\nTest suites failed: ${failed.map((r) => r.name).join(", ")}`);
  process.exit(1);
}
console.log("\nAll test suites passed.");
