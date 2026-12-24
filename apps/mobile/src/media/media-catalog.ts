import { API_BASE, authHeaders } from "@/utils/api";
import { readMediaCatalog, saveMediaCatalog } from "./media-cache";
import { retryDelay } from "./media-retry";

export type MediaRow = {
  id: string;
  kind: string;
  url: string;
  sha256: string;
  loop?: boolean;
  duration_ms?: number;
  textures?: {
    texture_id: string;
    min_interval: number;
    max_interval: number;
    volume_scale: number;
  }[];
  mixing?: {
    level?: number;
    duck?: number;
    dropout?: { interval_ms: number; length_ms: number };
    drift?: { depth: number; period_ms: number };
  };
};

type Binding = {
  id: string;
  beds: Readonly<Record<string, string>>;
  rows?: MediaRow[];
  listeners: Set<(rows: MediaRow[]) => void>;
  stop: AbortController;
  retry?: ReturnType<typeof setTimeout>;
  release?: () => void;
};

let current: Binding | undefined;
const bindingListeners = new Set<() => void>();

export function watchMediaRelease(listener: () => void): () => void {
  bindingListeners.add(listener);
  return () => bindingListeners.delete(listener);
}

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function validTexture(value: unknown): boolean {
  return (
    object(value) &&
    typeof value.texture_id === "string" &&
    finite(value.min_interval) &&
    finite(value.max_interval) &&
    finite(value.volume_scale)
  );
}

function validMixing(value: unknown): boolean {
  if (!object(value)) return false;
  const { level, duck, drift, dropout } = value;
  return (
    (level === undefined || finite(level)) &&
    (duck === undefined || finite(duck)) &&
    (drift === undefined ||
      (object(drift) && finite(drift.depth) && finite(drift.period_ms) && drift.period_ms > 0)) &&
    (dropout === undefined ||
      (object(dropout) &&
        finite(dropout.length_ms) &&
        finite(dropout.interval_ms) &&
        dropout.interval_ms > 0))
  );
}

function readRows(value: unknown): MediaRow[] {
  if (!object(value) || !Array.isArray(value.media)) throw new Error("Missing media catalog rows");
  return value.media.map((row: unknown) => {
    if (
      !object(row) ||
      typeof row.id !== "string" ||
      typeof row.kind !== "string" ||
      typeof row.sha256 !== "string" ||
      !/^[a-f0-9]{64}$/.test(row.sha256) ||
      typeof row.url !== "string" ||
      (row.textures !== undefined &&
        (!Array.isArray(row.textures) || !row.textures.every(validTexture))) ||
      (row.mixing !== undefined && !validMixing(row.mixing)) ||
      (row.kind === "music" &&
        (typeof row.loop !== "boolean" || !finite(row.duration_ms) || row.duration_ms <= 0))
    )
      throw new Error("Invalid media catalog row");

    const url = new URL(row.url);
    const filename = url.pathname.split("/").at(-1);
    if (
      !["https:", "http:"].includes(url.protocol) ||
      url.username ||
      url.password ||
      !filename?.startsWith(row.sha256 + ".") ||
      !/\.[a-z0-9]{1,8}$/.test(filename.slice(64))
    )
      throw new Error(`Invalid media object address for ${row.id}`);
    return row as MediaRow;
  });
}

function publish(binding: Binding, rows: MediaRow[]): void {
  if (binding.stop.signal.aborted) return;
  binding.rows = rows;
  for (const listener of binding.listeners) listener(rows);
}

async function refresh(binding: Binding, key: string, attempt = 0): Promise<void> {
  const { signal } = binding.stop;
  try {
    const url = new URL("/api/media", API_BASE);
    url.searchParams.set("release_id", binding.id);
    const response = await fetch(url, { headers: authHeaders(), signal });
    if (!response.ok) {
      if (response.status >= 400 && response.status < 500) {
        console.warn(`[media] Release ${binding.id} lookup refused (HTTP ${response.status})`);
        publish(binding, []);
        return;
      }
      throw new Error(`HTTP ${response.status}`);
    }
    const body: unknown = await response.json();
    const rows = readRows(body);
    if (signal.aborted) return;
    publish(binding, rows);
    try {
      await saveMediaCatalog(key, JSON.stringify(body));
    } catch (error) {
      console.warn("[media] Could not save the media catalog", error);
    }
  } catch (error) {
    if (signal.aborted) return;
    console.warn(`[media] Release ${binding.id} lookup failed`, error);
    binding.retry = setTimeout(() => void refresh(binding, key, attempt + 1), retryDelay(attempt));
  }
}

async function load(binding: Binding): Promise<void> {
  const key = `${API_BASE}/release/${binding.id}`;
  try {
    const saved = await readMediaCatalog(key);
    if (saved !== null) publish(binding, readRows(JSON.parse(saved)));
  } catch (error) {
    console.warn("[media] Could not read the saved media catalog", error);
  }
  if (!binding.stop.signal.aborted) await refresh(binding, key);
}

export function bindMediaRelease(
  id?: string,
  beds?: Readonly<Record<string, string>>,
  prepare?: () => () => void,
): void {
  if (!current && id === undefined) return;
  if (current && current.id === id) {
    if (beds) current.beds = beds;
    return;
  }
  if (current) {
    current.stop.abort();
    clearTimeout(current.retry);
    current.release?.();
  }
  current =
    id === undefined
      ? undefined
      : {
          id,
          beds: beds ?? {},
          listeners: new Set(),
          stop: new AbortController(),
        };
  if (current) {
    current.release = prepare?.();
    void load(current);
  }
  for (const listener of bindingListeners) listener();
}

export function mediaRelease() {
  return current;
}

export function watchMediaRows(binding: Binding, listener: (rows: MediaRow[]) => void): () => void {
  binding.listeners.add(listener);
  if (binding.rows) listener(binding.rows);
  return () => binding.listeners.delete(listener);
}
