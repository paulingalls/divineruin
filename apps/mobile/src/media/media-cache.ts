import type { MediaRow } from "./media-catalog";

const catalogs = new Map<string, string>();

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
