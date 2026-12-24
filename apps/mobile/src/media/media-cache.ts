import type { MediaRow } from "./media-catalog";

const catalogs = new Map<string, string>();

export function setDevelopmentCacheLimit(limit?: number): void {
  throw new Error(`The browser has no file cache to limit to ${limit ?? "the default"}`);
}

export function developmentMediaCacheState() {
  return { leases: {}, files: [], limit: 0 };
}

export function readMediaCatalog(key: string): Promise<string | null> {
  return Promise.resolve(catalogs.get(key) ?? null);
}

export function saveMediaCatalog(key: string, body: string): Promise<void> {
  catalogs.set(key, body);
  return Promise.resolve();
}

export function requestMediaFile(row: MediaRow, ready: (uri: string) => void): () => void {
  let wanted = true;
  void Promise.resolve().then(() => {
    if (wanted) ready(row.url);
  });
  return () => {
    wanted = false;
  };
}
