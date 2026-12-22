// Loaded inside the authenticated OpenChamber Web process, under the member's Unix UID.
import { randomUUID } from "node:crypto";
import { createConnection } from "node:net";

const socket = process.env.ROOMS_WEB_SOCKET;
const prefix = "/run/openchamber-rooms/shared/";
const managed = path => typeof path === "string" && path.startsWith(prefix);
const projectPath = item => prefix + item.handle;
const projectId = path => `path_${Buffer.from(path).toString("base64url")}`;

function call(op, input = {}) {
  return new Promise((resolve, reject) => {
    const client = createConnection(socket);
    let response = "";
    client.setEncoding("utf8");
    client.setTimeout(5000, () => client.destroy(new Error("Rooms timeout")));
    client.on("error", reject);
    client.on("end", () => reject(new Error("Incomplete Rooms response")));
    client.on("connect", () => client.write(`${JSON.stringify({ v: 1, requestId: randomUUID(), op, input })}\n`));
    client.on("data", chunk => {
      response += chunk;
      if (response.length > 2097152) return client.destroy(new Error("Rooms frame too large"));
      if (!response.endsWith("\n")) return;
      client.destroy();
      try {
        const reply = JSON.parse(response);
        if (reply.ok) resolve(reply.data);
        else reject(new Error(reply.error.code));
      } catch (error) { reject(error); }
    });
  });
}

// Virtual projects must never be copied into durable personal settings.
export function personal(settings) {
  if (!socket || !settings) return settings;
  const clean = { ...settings };
  if (Array.isArray(clean.projects)) clean.projects = clean.projects.filter(item => !managed(item?.path));
  if (typeof clean.activeProjectId === "string" && clean.activeProjectId.startsWith("path_") &&
      managed(Buffer.from(clean.activeProjectId.slice(5), "base64url").toString())) delete clean.activeProjectId;
  return clean;
}

export async function visible(settings) {
  if (!socket) return settings;
  const clean = personal(settings);
  const grants = await call("projects.list").catch(() => []);
  const shared = grants.map(item => {
    const path = projectPath(item);
    return { id: projectId(path), path, label: `${item.label} · Rooms`, labelSource: "manual" };
  });
  clean.projects = [...(clean.projects ?? []), ...shared];
  if (!clean.activeProjectId && clean.projects.length) clean.activeProjectId = clean.projects[0].id;
  return clean;
}

export async function file(req, res, next) {
  const path = req.query.path;
  if (!socket || !managed(path)) return next();
  res.setHeader("Cache-Control", "no-store");
  const [handle, ...parts] = path.slice(prefix.length).split("/");
  try {
    const project = (await call("projects.list")).find(item => item.handle === handle);
    if (!project) return res.status(403).json({ error: "No active room for this project" });
    const input = { projectId: project.id, path: parts.join("/") };
    if (req.path.endsWith("/list")) {
      const entries = await call("files.list", input);
      return res.json({ path, entries: entries.map(entry => ({
        ...entry, path: `${path}/${entry.name}`, isSymbolicLink: false,
      })) });
    }
    if (req.path.endsWith("/read") || req.path.endsWith("/raw")) {
      const text = await call("files.read", input);
      res.setHeader("X-Content-Type-Options", "nosniff");
      res.setHeader("X-File-Encoding", "utf-8");
      return res.type("text/plain").send(text);
    }
    const info = await call("files.stat", input);
    return res.json({ path, exists: true, ...info });
  } catch (error) {
    const status = { NOT_FOUND: 404, INVALID: 400, FORBIDDEN: 403 }[error.message] ?? 503;
    return res.status(status).json({ error: "Shared project unavailable" });
  }
}

export async function directory(path) {
  if (!socket || !managed(path)) return null;
  const grants = await call("projects.list").catch(() => []);
  return { path, isDirectory: grants.some(item => projectPath(item) === path) };
}
