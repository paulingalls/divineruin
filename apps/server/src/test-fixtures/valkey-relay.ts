import type { Socket } from "bun";

// "reconnect" serves new connections while already stalled ones stay stalled.
type Mode = "refused" | "handshake" | "command" | "session" | "reconnect" | "pass";

type Connection = {
  client: Socket<Connection>;
  upstream?: Socket<undefined>;
  requests: Uint8Array[];
  replies: Uint8Array[];
  holdRequests: boolean;
};

export function valkeyRelay() {
  const backend = new URL(process.env.REDIS_URL!);
  const connections = new Set<Connection>();
  let mode: Mode = "pass";
  let port = 0;

  function flush(socket: Socket<unknown>, chunks: Uint8Array[]) {
    for (const chunk of chunks) {
      if (socket.write(chunk) !== chunk.length) throw new Error("Valkey relay short write");
    }
    chunks.length = 0;
  }

  function forward(connection: Connection) {
    if (connection.upstream) flush(connection.upstream, connection.requests);
  }

  function listen() {
    const listener = Bun.listen<Connection>({
      hostname: "127.0.0.1",
      port,
      socket: {
        open(client) {
          const connection: Connection = { client, requests: [], replies: [], holdRequests: false };
          client.data = connection;
          connections.add(connection);
          void Bun.connect<undefined>({
            hostname: backend.hostname,
            port: Number(backend.port),
            socket: {
              open(upstream) {
                client.data.upstream = upstream;
                if (!connections.has(connection)) upstream.terminate();
                else if (!connection.holdRequests) forward(connection);
              },
              data(_upstream, bytes) {
                if (mode === "handshake") client.data.replies.push(Buffer.from(bytes));
                else if (client.readyState === 1) flush(client, [bytes]);
              },
              close() {
                client.end();
              },
            },
          }).catch(() => client.terminate());
        },
        data(client, bytes) {
          const { requests } = client.data;
          const command = Buffer.from(bytes).toString().split("\r\n")[2];
          requests.push(Buffer.from(bytes));
          client.data.holdRequests ||=
            (mode === "command" && (command === "EVAL" || command === "PING")) ||
            (mode === "session" && command === "GET");
          if (!client.data.holdRequests) forward(client.data);
        },
        close(client) {
          if (mode === "pass" || mode === "refused") {
            connections.delete(client.data);
            client.data.upstream?.end();
          }
        },
      },
    });
    port = listener.port;
    return listener;
  }

  let listener: ReturnType<typeof listen> | undefined = listen();

  function disconnect() {
    listener?.stop(true);
    listener = undefined;
    for (const connection of connections) connection.upstream?.terminate();
    connections.clear();
  }

  const url = new URL(backend);
  url.hostname = "127.0.0.1";
  url.port = String(port);
  return {
    url: url.href,
    set(modeToSet: Mode) {
      mode = modeToSet;
      if (mode === "refused") disconnect();
      else listener ??= listen();
      if (mode !== "pass") return;
      for (const connection of connections) {
        // A suspended Valkey can still execute received bytes after the client disconnects.
        connection.holdRequests = false;
        forward(connection);
        if (connection.client.readyState !== 1) {
          connection.upstream?.end();
          connections.delete(connection);
        } else {
          flush(connection.client, connection.replies);
        }
      }
    },
    close: disconnect,
  };
}
