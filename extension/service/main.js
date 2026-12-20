const http = require("node:http");
const net = require("node:net");

const port = Number(process.env.OPENCHAMBER_SERVICE_PORT);
const token = process.env.OPENCHAMBER_SERVICE_TOKEN;
const sockets = JSON.parse(process.env.OPENCHAMBER_SERVICE_SOCKETS || "{}");
const roomsSocket = sockets.rooms;
const MAX_FRAME = 2 * 1024 * 1024;
if (!port || !token || !roomsSocket) throw new Error("Rooms service environment is incomplete");

function response(res, status, body) {
  res.writeHead(status, {"content-type": "application/json; charset=utf-8"});
  res.end(JSON.stringify(body));
}
function callRooms(body) {
  return new Promise((resolve, reject) => {
    const connection = net.createConnection(roomsSocket);
    const chunks = [];
    let size = 0;
    let settled = false;
    function finish(error, value) {
      if (settled) return;
      settled = true;
      connection.destroy();
      if (error) reject(error); else resolve(value);
    }
    connection.setTimeout(15000);
    connection.on("connect", () => connection.write(JSON.stringify(body) + "\n"));
    connection.on("data", (chunk) => {
      const newline = chunk.indexOf(10);
      const part = newline < 0 ? chunk : chunk.subarray(0, newline);
      size += part.length;
      if (size >= MAX_FRAME) {
        finish(new Error("Rooms response exceeds 2 MiB"));
        return;
      }
      chunks.push(part);
      if (newline < 0) return;
      try { finish(null, JSON.parse(Buffer.concat(chunks, size).toString("utf8"))); }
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
  const chunks = [];
  let size = 0;
  req.on("data", (chunk) => {
    if (res.writableEnded) return;
    size += chunk.length;
    if (size >= MAX_FRAME) {
      response(res, 413, {ok: false, error: {code: "INVALID", message: "Request exceeds 2 MiB"}});
      return;
    }
    chunks.push(chunk);
  });
  req.on("end", async () => {
    if (res.writableEnded) return;
    let request;
    try {
      request = JSON.parse(new TextDecoder("utf-8", {fatal: true}).decode(Buffer.concat(chunks, size)));
    } catch {
      return response(res, 400, {ok: false, error: {code: "INVALID", message: "Invalid JSON"}});
    }
    try {
      response(res, 200, await callRooms(request));
    } catch (error) {
      response(res, 502, {ok: false, error: {code: "OFFLINE", message: "Rooms backend unavailable"}});
    }
  });
});
server.listen(port, "127.0.0.1");
