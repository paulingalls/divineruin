import { AsyncLocalStorage } from "node:async_hooks";
import type { SQL } from "bun";

export interface ReleaseContext {
  id: string | null;
  query: () => SQL;
  catalogs: Map<symbol, unknown>;
}

export const releaseContext = new AsyncLocalStorage<ReleaseContext>();

export function catalogCell<T>(name: string, initial: T) {
  const key = Symbol(name);
  let unscoped = initial;
  return {
    get(): T {
      const context = releaseContext.getStore();
      if (!context) return unscoped;
      if (!context.catalogs.has(key)) throw new Error(`Catalog ${name} was not loaded`);
      return context.catalogs.get(key) as T;
    },
    set(value: T): void {
      const context = releaseContext.getStore();
      if (context) context.catalogs.set(key, value);
      else unscoped = value;
    },
  };
}
