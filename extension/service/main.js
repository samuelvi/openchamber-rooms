const http = require("node:http");
const net = require("node:net");

const port = Number(process.env.OPENCHAMBER_SERVICE_PORT);
const token = process.env.OPENCHAMBER_SERVICE_TOKEN;
const sockets = JSON.parse(process.env.OPENCHAMBER_SERVICE_SOCKETS || "{}");
const roomsSocket = sockets.rooms;
if (!port || !token || !roomsSocket) throw new Error("Rooms service environment is incomplete");

function response(res, status, body) {
  res.writeHead(status, {"content-type": "application/json; charset=utf-8"});
  res.end(JSON.stringify(body));
}
function callRooms(body) {
  return new Promise((resolve, reject) => {
    const connection = net.createConnection(roomsSocket);
    let output = "";
    connection.setTimeout(10000);
    connection.on("connect", () => connection.write(JSON.stringify(body) + "\n"));
    connection.on("data", (chunk) => { output += chunk.toString(); });
    connection.on("end", () => {
      try { resolve(JSON.parse(output.trim())); } catch (error) { reject(error); }
    });
    connection.on("timeout", () => connection.destroy(new Error("Rooms timeout")));
    connection.on("error", reject);
  });
}
const server = http.createServer((req, res) => {
  if (req.url === "/health" && req.method === "GET") return response(res, 200, {ok: true});
  if (req.headers.authorization !== `Bearer ${token}`) return response(res, 401, {ok: false});
  if (req.url !== "/rooms" || req.method !== "POST") return response(res, 404, {ok: false});
  let input = "";
  req.on("data", (chunk) => {
    input += chunk;
    if (Buffer.byteLength(input) > 2 * 1024 * 1024) req.destroy();
  });
  req.on("end", async () => {
    try {
      const request = JSON.parse(input);
      response(res, 200, await callRooms(request));
    } catch (error) {
      response(res, 502, {ok: false, error: {code: "OFFLINE", message: "Rooms backend unavailable"}});
    }
  });
});
server.listen(port, "127.0.0.1");
