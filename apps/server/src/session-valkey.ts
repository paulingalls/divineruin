import type { RedisClient } from "bun";
import { requireEnv } from "./env.ts";

export async function withSessionValkey<T>(run: (client: RedisClient) => Promise<T>): Promise<T> {
  requireEnv("REDIS_URL");
  const client = Bun.redis;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      (async () => {
        // Bun stops reconnecting once its retry budget is exhausted.
        if (!client.connected) await client.connect();
        return run(client);
      })(),
      new Promise<never>((_, reject) => {
        timer = setTimeout(() => {
          reject(new Error("Session Valkey deadline exceeded"));
          client.close();
        }, 400);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}
