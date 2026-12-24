export function nativeMediaGates(
  apiToken: string,
  hash: string,
  held: string[],
  cacheFiles: () => Promise<string[]>,
) {
  const attempts: { started: number; finished?: number; files: string[] }[] = [];
  const requests: string[] = [];
  const list = Promise.withResolvers<void>();
  const bytes = Promise.withResolvers<void>();
  const pending = new Map(
    held.map((digest) => [digest, { ...Promise.withResolvers<void>(), arrived: false }]),
  );
  const violations: Error[] = [];
  const state = { active: 0, peak: 0, hasList: false, offline: false };
  return Object.assign(state, {
    attempts,
    requests,
    list,
    bytes,
    pending,
    violations,
    releaseAll() {
      list.resolve();
      bytes.resolve();
      for (const gate of pending.values()) gate.resolve();
    },
    async intercept(
      this: void,
      request: Request,
      forward: (request: Request) => Promise<Response>,
    ) {
      const url = new URL(request.url);
      if (url.pathname === "/api/media") {
        if (state.offline) return new Response("Media offline", { status: 503 });
        if (
          request.headers.get("Authorization") !== `Bearer ${apiToken}` ||
          !url.searchParams.has("release_id")
        ) {
          violations.push(
            new Error("The app did not authenticate and pin the release list request"),
          );
          return new Response("Missing pinned authentication", { status: 401 });
        }
        state.hasList = true;
        await list.promise;
        return forward(request);
      }
      if (!url.pathname.startsWith("/media/")) return;
      if (request.headers.has("Authorization")) {
        violations.push(new Error("The app sent credentials to a media object"));
        return new Response("Unexpected credentials", { status: 400 });
      }
      if (state.offline) return new Response("Media offline", { status: 503 });
      const digest = url.pathname.split("/").at(-1)?.split(".")[0] ?? "";
      requests.push(digest);
      const gate = pending.get(digest);
      if (gate) {
        const firstRequest = !gate.arrived;
        if (firstRequest) {
          gate.arrived = true;
          state.active++;
          state.peak = Math.max(state.peak, state.active);
        }
        try {
          await gate.promise;
          const response = await forward(request);
          return new Response(await response.arrayBuffer(), response);
        } finally {
          if (firstRequest) state.active--;
        }
      }
      if (!url.pathname.endsWith(`/${hash}.mp3`)) return;
      const attempt = { started: Date.now(), files: await cacheFiles(), finished: 0 };
      attempts.push(attempt);
      const number = attempts.length;
      if (number === 1) await bytes.promise;
      const response = await forward(request);
      if (!response.ok || number > 2) return response;
      const body = new Uint8Array(await response.arrayBuffer());
      if (number === 2) {
        const firstByte = body.at(0);
        if (firstByte === undefined) throw new Error("The market response contains no bytes");
        body[0] = firstByte ^ 1;
      }
      attempt.finished = Date.now();
      return new Response(number === 1 ? body.slice(0, body.length / 2) : body, {
        headers: { "Content-Type": "audio/mpeg" },
      });
    },
  });
}
