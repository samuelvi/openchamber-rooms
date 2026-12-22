// One-way listener: the controller can connect to a network-isolated worker.
// The worker never receives a socket leading back into the controller.
import { createConnection, createServer } from "node:net";

const [mode, path, port] = process.argv.slice(2);
if (!["worker", "controller"].includes(mode) || !path || !port) {
  throw new Error("Usage: node project-bridge.mjs worker|controller SOCKET PORT");
}
const tcp = { host: "127.0.0.1", port: Number(port) };
const ipc = { path };
const worker = mode === "worker";
process.umask(0o077);
createServer(client => {
  const upstream = createConnection(worker ? tcp : ipc);
  client.on("error", () => upstream.destroy());
  upstream.on("error", () => client.destroy());
  client.on("close", () => upstream.destroy());
  upstream.on("close", () => client.destroy());
  client.pipe(upstream).pipe(client);
}).listen(worker ? ipc : tcp);
