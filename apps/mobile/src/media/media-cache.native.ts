import AsyncStorage from "@react-native-async-storage/async-storage";
import { CryptoDigestAlgorithm, digest, randomUUID } from "expo-crypto";
import { Directory, File, Paths } from "expo-file-system";
import type { MediaRow } from "./media-catalog";
import { retryDelay } from "./media-retry";

const MAX_BYTES = 64 * 1024 * 1024;
const MAX_TRANSFERS = 2;
const STALLED_MS = 30_000;
const STORAGE_KEY = "divineruin:media-lru";
const directory = new Directory(Paths.cache, "release-media");
const cachedName = /^([a-f0-9]{64})\.[a-z0-9]{1,8}$/;

type ObjectEntry = { file: File; size: number; accessed: number };
type Job = {
  row: MediaRow;
  demand: Map<(uri: string) => void, (() => void) | undefined>;
  attempt: number;
  retry?: ReturnType<typeof setTimeout>;
  running: boolean;
  checking: boolean;
  missing: boolean;
};

const objects = new Map<string, ObjectEntry>();
const jobs = new Map<string, Job>();
const leases = new Map<string, number>();
let order = 0;
let maxBytes = MAX_BYTES;
let running = 0;
let prefetch = new Map<string, MediaRow>();
let prefetchReady = false;
let initialized: Promise<void> | undefined;
let pendingWrite = Promise.resolve();

export function readMediaCatalog(key: string): Promise<string | null> {
  return AsyncStorage.getItem(`divineruin:media-catalog:${key}`);
}

export function saveMediaCatalog(key: string, body: string): Promise<void> {
  return AsyncStorage.setItem(`divineruin:media-catalog:${key}`, body);
}

async function restoreIndex(): Promise<void> {
  const saved: unknown = JSON.parse((await AsyncStorage.getItem(STORAGE_KEY)) ?? "{}");
  const index = saved && typeof saved === "object" ? (saved as Record<string, unknown>) : {};
  directory.create({ idempotent: true, intermediates: true });
  for (const file of directory.list()) {
    if (!(file instanceof File)) continue;
    if (file.name.endsWith(".partial")) {
      file.delete();
      continue;
    }
    const match = cachedName.exec(file.name);
    if (!match) continue;
    const recorded = index[file.name];
    const accessed = typeof recorded === "number" && Number.isSafeInteger(recorded) ? recorded : 0;
    order = Math.max(order, accessed);
    objects.set(match[1], { file, size: file.size, accessed });
  }
}

function persistIndex(): Promise<void> {
  const index = Object.fromEntries(
    [...objects.values()].map(({ file, accessed }) => [file.name, accessed]),
  );
  pendingWrite = pendingWrite
    .then(() => AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(index)))
    .catch((error: unknown) => console.warn("[media] Could not persist cache recency", error));
  return pendingWrite;
}

function trim(): boolean {
  let size = 0;
  for (const entry of objects.values()) size += entry.size;
  if (size <= maxBytes) return false;
  const victims = [...objects.entries()]
    .filter(([hash]) => !leases.has(hash))
    .sort(([, a], [, b]) => a.accessed - b.accessed);

  for (const [hash, entry] of victims) {
    if (entry.file.exists) entry.file.delete();
    objects.delete(hash);
    size -= entry.size;
    if (size <= maxBytes) break;
  }
  return victims.length > 0;
}

export function setDevelopmentCacheLimit(limit = MAX_BYTES): void {
  if (!__DEV__) throw new Error("Cache budget override requires a development build");
  maxBytes = limit;
  if (trim()) void persistIndex();
}

export function developmentMediaCacheState() {
  if (!__DEV__) throw new Error("Cache inspection requires a development build");
  return {
    leases: Object.fromEntries(leases),
    files: [...objects.values()].map(({ file, size }) => ({ name: file.name, size })),
    limit: maxBytes,
    pending: [...jobs.keys()],
  };
}

async function verified(file: File, expected: string): Promise<boolean> {
  const bytes = await file.bytes();
  const hash = new Uint8Array(await digest(CryptoDigestAlgorithm.SHA256, bytes));
  return Array.from(hash, (byte) => byte.toString(16).padStart(2, "0")).join("") === expected;
}

async function download(row: MediaRow): Promise<File> {
  const objectName = new URL(row.url).pathname.split("/").at(-1)!;
  const partName = `${randomUUID()}.partial`;
  const part = new File(directory, partName);
  const file = new File(directory, objectName);
  directory.create({ idempotent: true, intermediates: true });
  let stalled: ReturnType<typeof setTimeout> | undefined;
  let settled = false;
  const watch = () => {
    clearTimeout(stalled);
    if (settled) return;
    stalled = setTimeout(() => task.cancel(), STALLED_MS);
  };
  const task = File.createDownloadTask(row.url, part, { onProgress: watch });
  watch();
  try {
    const downloaded = await task.downloadAsync();
    if (!downloaded || !(await verified(downloaded, row.sha256))) {
      throw new Error(`Media digest mismatch for ${row.id}`);
    }
    downloaded.moveSync(file);
    return file;
  } finally {
    settled = true;
    clearTimeout(stalled);
    // moveSync changes the URI of the File instance it moves.
    const leftover = new File(directory, partName);
    if (leftover.exists) leftover.delete();
  }
}

function ensureIndex(): Promise<void> {
  initialized ??= restoreIndex().catch((error: unknown) => {
    initialized = undefined;
    throw error;
  });
  return initialized;
}

async function stored(row: MediaRow): Promise<string | undefined> {
  await ensureIndex();
  const { sha256 } = row;
  const file = objects.get(sha256)?.file;
  if (file?.exists) {
    if (await verified(file, sha256)) return record(row, file);
    console.warn(`[media] Cached digest mismatch for ${row.id}`);
    file.delete();
  }
  objects.delete(sha256);
  return undefined;
}

async function record({ sha256 }: MediaRow, file: File): Promise<string> {
  objects.set(sha256, { file, size: file.size, accessed: ++order });
  trim();
  await persistIndex();
  return file.uri;
}

function forgetIdle(job: Job): void {
  if (job.demand.size || prefetch.has(job.row.sha256) || job.running || job.checking) return;
  clearTimeout(job.retry);
  jobs.delete(job.row.sha256);
}

function complete(job: Job, uri: string): void {
  jobs.delete(job.row.sha256);
  for (const ready of job.demand.keys()) ready(uri);
}

// A file already on the device never waits behind a transfer.
async function checkDemand(job: Job): Promise<void> {
  job.checking = true;
  let uri: string | undefined;
  try {
    uri = await stored(job.row);
  } catch (error) {
    console.warn("[media] Cache lookup failed", error);
  }
  job.checking = false;
  if (uri !== undefined) {
    complete(job, uri);
  } else {
    job.missing = true;
    for (const onMiss of job.demand.values()) onMiss?.();
    forgetIdle(job);
  }
  pump();
}

async function run(job: Job, speculative: boolean): Promise<void> {
  job.running = true;
  running++;
  let uri: string | undefined;
  try {
    if (!speculative) uri = await stored(job.row);
    uri ??= await record(job.row, await download(job.row));
  } catch (error) {
    console.warn("[media] Cache attempt failed", error);
    if (job.demand.size || prefetch.has(job.row.sha256)) {
      job.retry = setTimeout(() => {
        job.retry = undefined;
        pump();
      }, retryDelay(job.attempt++));
    }
  } finally {
    running--;
    job.running = false;
    if (uri === undefined) forgetIdle(job);
    else complete(job, uri);
    pump();
  }
}

function pump(): void {
  for (const job of jobs.values()) {
    if (running >= MAX_TRANSFERS) return;
    if (!job.demand.size || job.running || job.retry) continue;
    if (job.checking) return;
    if (job.missing) void run(job, false);
  }

  if (!prefetchReady || running >= MAX_TRANSFERS) return;
  // Reserve a transfer for demand, including after a queue replacement.
  if ([...jobs.values()].some((job) => job.running && !job.demand.size)) return;
  let updatedRecency = false;
  for (const hash of prefetch.keys()) {
    const job = jobs.get(hash);
    if (!job || job.running || job.checking || job.retry || job.demand.size) continue;
    const cached = objects.get(hash);
    if (cached?.file.exists) {
      cached.accessed = ++order;
      updatedRecency = true;
      jobs.delete(hash);
      continue;
    }
    job.missing = true;
    void run(job, true);
    break;
  }
  if (updatedRecency) void persistIndex();
}

function jobFor(row: MediaRow): Job {
  let job = jobs.get(row.sha256);
  if (job) {
    job.row = row;
  } else {
    job = { row, demand: new Map(), attempt: 0, running: false, checking: false, missing: false };
    jobs.set(row.sha256, job);
  }
  return job;
}

export function replaceMediaPrefetch(rows: readonly MediaRow[]): void {
  const queue = new Map(rows.map((row) => [row.sha256, row]));
  prefetch = queue;
  for (const job of jobs.values()) forgetIdle(job);
  if (!queue.size) return;

  prefetchReady = false;
  void ensureIndex().then(
    () => {
      if (prefetch !== queue) return;
      prefetchReady = true;
      let updatedRecency = false;
      for (const [hash, row] of queue) {
        const entry = objects.get(hash);
        if (entry?.file.exists) {
          entry.accessed = ++order;
          updatedRecency = true;
        } else {
          jobFor(row);
        }
      }
      if (updatedRecency) void persistIndex();
      pump();
    },
    (error: unknown) => console.warn("[media] Could not load the cache for prefetch", error),
  );
}

export const hasDeviceMediaCache = true;

export function requestMediaFile(
  row: MediaRow,
  ready: (uri: string) => void,
  onMiss?: () => void,
): () => void {
  const hash = row.sha256;
  const job = jobFor(row);
  if (!job.demand.size && job.retry) {
    clearTimeout(job.retry);
    job.retry = undefined;
  }
  job.demand.set(ready, onMiss);
  leases.set(hash, (leases.get(hash) ?? 0) + 1);
  if (job.missing) {
    queueMicrotask(() => {
      if (jobs.get(hash) === job && job.demand.has(ready)) onMiss?.();
    });
  } else if (!job.checking) {
    void checkDemand(job);
  }
  pump();

  return () => {
    if (!job.demand.delete(ready)) return;
    const remaining = leases.get(hash)! - 1;
    if (remaining === 0) leases.delete(hash);
    else leases.set(hash, remaining);
    if (jobs.get(hash) === job) {
      forgetIdle(job);
      pump();
    }
    if (trim()) void persistIndex();
  };
}
