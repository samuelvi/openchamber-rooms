import { connectHost } from "@openchamber/sdk";

const host = connectHost();
const state: {
  rooms: any[];
  room: any;
  actionSessionId: string | null;
  projects: any[];
  mounted: boolean;
} = { rooms: [], room: null, actionSessionId: null, projects: [], mounted: false };
const $ = (id: string) => document.getElementById(id) as HTMLElement;

async function call(op: string, input: Record<string, unknown> = {}) {
  const result = await host.serviceRequest({
    method: "POST",
    path: "/rooms",
    body: JSON.stringify({ v: 1, requestId: crypto.randomUUID(), op, input }),
  });
  const body = typeof result.body === "string" ? JSON.parse(result.body) : result.body;
  if (!body.ok) throw new Error(body.error?.message || body.error?.code || "Rooms unavailable");
  return body.data;
}

function showError(error: unknown) {
  $("error").textContent = error instanceof Error ? error.message : String(error);
}

function renderRooms() {
  const select = $("rooms") as HTMLSelectElement;
  select.replaceChildren(...state.rooms.map((room) => {
    const option = document.createElement("option");
    option.value = room.id;
    option.textContent = `${room.id.slice(0, 14)} · ${room.members.length} members`;
    return option;
  }));
  if (state.room) select.value = state.room.id;
}

function renderHistory(data: any) {
  const messages = Array.isArray(data.messages) ? data.messages : [];
  $("messages").replaceChildren(...messages.map((message: any) => {
    const node = document.createElement("article");
    node.className = "message";
    const role = document.createElement("strong");
    role.textContent = message.role || message.info?.role || "message";
    node.append(role, document.createTextNode("\n" + (message.text || message.content || JSON.stringify(message))));
    return node;
  }));
  $("status").textContent = `${data.room.members.map((member: any) => member.username).join(", ")} · ${messages.length} messages`;
}

async function refresh() {
  try {
    state.rooms = await call("rooms.list");
    renderRooms();
    const id = ($("rooms") as HTMLSelectElement).value;
    if (!id) {
      state.room = null;
      $("status").textContent = "No shared rooms.";
      return;
    }
    state.room = await call("rooms.get", { roomId: id });
    renderHistory(await call("chat.history", { roomId: id }));
    const specs = await call("specs.list", { roomId: id, projectId: state.room.projectId });
    $("specs").textContent = specs.map((spec: any) => `${spec.name} (${spec.version.slice(0, 8)})`).join(" · ") || "No specs.";
  } catch (error) {
    showError(error);
  }
}

async function shareSelected() {
  if (!state.actionSessionId) throw new Error("Run Share in Rooms from an open session.");
  const projectId = ($("project") as HTMLSelectElement).value;
  const room = await call("rooms.share", { projectId, sessionId: state.actionSessionId });
  state.actionSessionId = null;
  $("status").textContent = `Room created: ${room.id}`;
  await refresh();
}

host.onReady(async (context) => {
  if (state.mounted || context.surface === "background") return;
  state.mounted = true;
  try {
    const identity = await call("me");
    $("identity").textContent = identity.username;
    if (identity.role === "owner") {
      $("owner-controls").classList.remove("hidden");
      state.projects = await call("projects.list");
      ($("project") as HTMLSelectElement).replaceChildren(...state.projects.map((project: any) => {
        const option = document.createElement("option");
        option.value = project.id; option.textContent = project.id; return option;
      }));
      $("share").addEventListener("click", () => void shareSelected().catch(showError));
      $("invite").addEventListener("click", async () => {
        try {
          if (!state.room) throw new Error("Select a room");
          await call("rooms.invite", { roomId: state.room.id, username: ($("member") as HTMLInputElement).value });
          await refresh();
        } catch (error) { showError(error); }
      });
    }
    await refresh();
  } catch (error) { showError(error); }
});

host.onAction((item: any) => {
  if (item?.kind === "session" && item.action === "share-session") {
    state.actionSessionId = item.sessionId;
    $("status").textContent = `Session ${item.sessionTitle || item.sessionId} ready to share.`;
  }
});

$("rooms").addEventListener("change", () => void refresh());
$("refresh").addEventListener("click", () => void refresh());
$("send").addEventListener("click", async () => {
  if (!state.room) return;
  const prompt = $("prompt") as HTMLTextAreaElement;
  if (!prompt.value.trim()) return;
  ($("send") as HTMLButtonElement).disabled = true;
  try {
    await call("chat.send", { roomId: state.room.id, nonce: crypto.randomUUID(), text: prompt.value });
    prompt.value = "";
    await refresh();
  } catch (error) { showError(error); }
  finally { ($("send") as HTMLButtonElement).disabled = false; }
});
