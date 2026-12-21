const http = require("node:http");
const net = require("node:net");

const port = Number(process.env.OPENCHAMBER_SERVICE_PORT);
const token = process.env.OPENCHAMBER_SERVICE_TOKEN;
const sockets = JSON.parse(process.env.OPENCHAMBER_SERVICE_SOCKETS || "{}");
const roomsSocket = sockets.rooms;
const MAX_FRAME_MIB = 2;
const MAX_FRAME = MAX_FRAME_MIB * 1024 * 1024;
const SOCKET_TIMEOUT_MS = 15_000;
if (!port || !token || !roomsSocket) throw new Error("Rooms service environment is incomplete");

class FrameBuffer {
  #chunks = [];
  #size = 0;

  append(chunk) {
    // Both directions must leave one byte for the socket's newline delimiter.
    if (this.#size + chunk.length >= MAX_FRAME) return false;
    this.#chunks.push(chunk);
    this.#size += chunk.length;
    return true;
  }

  bytes() {
    return Buffer.concat(this.#chunks, this.#size);
  }
}

function response(res, status, body) {
  res.writeHead(status, {"content-type": "application/json; charset=utf-8"});
  res.end(JSON.stringify(body));
}

function failure(res, status, code, message) {
  response(res, status, {ok: false, error: {code, message}});
}

function callRooms(body) {
  return new Promise((resolve, reject) => {
    const connection = net.createConnection(roomsSocket);
    const frame = new FrameBuffer();
    let settled = false;
    function finish(error, value) {
      if (settled) return;
      settled = true;
      connection.destroy();
      if (error) reject(error); else resolve(value);
    }
    connection.setTimeout(SOCKET_TIMEOUT_MS);
    connection.on("connect", () => connection.write(`${JSON.stringify(body)}\n`));
    connection.on("data", (chunk) => {
      const newline = chunk.indexOf("\n");
      const part = newline < 0 ? chunk : chunk.subarray(0, newline);
      if (!frame.append(part)) {
        finish(new Error(`Rooms response exceeds ${MAX_FRAME_MIB} MiB`));
        return;
      }
      if (newline < 0) return;
      try { finish(null, JSON.parse(frame.bytes().toString("utf8"))); }
      catch (error) { finish(error); }
    });
    connection.on("end", () => {
      finish(new Error("Rooms closed before sending a complete frame"));
    });
    connection.on("timeout", () => finish(new Error("Rooms timeout")));
    connection.on("error", (error) => finish(error));
  });
}
const server = http.createServer((req, res) => {
  if (req.url === "/health" && req.method === "GET") return response(res, 200, {ok: true});
  if (req.headers.authorization !== `Bearer ${token}`) return response(res, 401, {ok: false});
  if (req.url !== "/rooms" || req.method !== "POST") return response(res, 404, {ok: false});
  const frame = new FrameBuffer();
  req.on("data", (chunk) => {
    if (res.writableEnded) return;
    if (!frame.append(chunk)) {
      failure(res, 413, "INVALID", `Request exceeds ${MAX_FRAME_MIB} MiB`);
    }
  });
  req.on("end", async () => {
    if (res.writableEnded) return;
    let request;
    try {
      request = JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(frame.bytes()));
    } catch {
      return failure(res, 400, "INVALID", "Invalid JSON");
    }
    try {
      response(res, 200, await callRooms(request));
    } catch {
      failure(res, 502, "OFFLINE", "Rooms backend unavailable");
    }
  });
});
server.listen(port, "127.0.0.1");
