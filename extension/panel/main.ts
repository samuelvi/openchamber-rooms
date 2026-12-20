import { call, element, host, RoomsError, showError, type History, type Room } from "./api";
import { closeEditor, confirmDiscard, dirty, openSpec } from "./editor";
import { renderRequests } from "./requests";

const rooms = element<HTMLSelectElement>("rooms");
const projects = element<HTMLSelectElement>("project");
const prompt = element<HTMLTextAreaElement>("prompt");
const send = element<HTMLButtonElement>("send");
const check = element<HTMLButtonElement>("check-send");
const share = element<HTMLButtonElement>("share");
const status = element("status");
const actions = {
  invite: "rooms.invite", revoke: "rooms.revoke",
  "close-room": "rooms.close", "reopen-room": "rooms.reopen",
} as const;
let selected: Room | undefined;
let sessionId: string | null = null;
let username = "";
let mounted = false;
let refreshId = 0;
let refreshing = false;
let sharing = false;
let managing = false;
let lastHistory = "";

type Pending = { roomId: string; nonce: string; text: string };
const pending = new Map<string, Pending>();
const busy = new Set<string>();

function updateControls() {
  const active = selected?.state === "active";
  const waiting = selected && pending.has(selected.id);
  const sending = selected && busy.has(selected.id);
  prompt.disabled = !active || !!waiting;
  send.disabled = prompt.disabled || !!sending;
  check.hidden = !waiting || !active;
  check.disabled = !!sending;
  share.disabled = sharing || !sessionId || !projects.value;
  for (const id of Object.keys(actions)) {
    const enabled = id === "reopen-room" ? selected?.state === "closed" : active;
    element<HTMLButtonElement>(id).disabled = managing || !enabled;
  }
}

function selectRoom(room?: Room) {
  if (selected?.id !== room?.id || selected?.state !== room?.state) {
    closeEditor();
    element("messages").replaceChildren();
    lastHistory = "";
    element("requests").replaceChildren();
    delete element("requests").dataset.signature;
    element("specs").replaceChildren();
    element("send-status").textContent = "";
    prompt.value = room ? pending.get(room.id)?.text ?? "" : "";
  }
  selected = room;
  updateControls();
}

function renderHistory(history: History) {
  const { room, messages, submissions } = history;
  const last = pending.get(room.id);
  const submission = last
    ? submissions.find(item => item.nonce === last.nonce && item.actor === username)
    : submissions.find(item => item.actor === username && item.state === "uncertain");
  if (submission && !busy.has(room.id)) {
    if (submission.state === "accepted" || submission.state === "cancelled") {
      pending.delete(room.id);
      if (prompt.value === submission.text) prompt.value = "";
    } else if (!last && !prompt.value) {
      pending.set(room.id, { roomId: room.id, nonce: submission.nonce, text: submission.text });
      prompt.value = submission.text;
    }
    element("send-status").textContent = submission.state;
    updateControls();
  }
  status.textContent = `${room.members.map(member => member.username).join(", ")} · ${messages.length} messages`;
  const signature = JSON.stringify(messages);
  if (signature === lastHistory) return;
  lastHistory = signature;
  const container = element("messages");
  const atBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 32;
  container.replaceChildren(...messages.map(message => {
    const node = document.createElement("article");
    node.className = "message";
    const role = document.createElement("strong");
    role.textContent = message.role;
    node.append(role, document.createTextNode("\n" + message.text));
    return node;
  }));
  if (atBottom) container.scrollTop = container.scrollHeight;
}

async function refresh(preferred = rooms.value) {
  const id = ++refreshId;
  refreshing = true;
  try {
    const list = await call("rooms.list");
    if (id !== refreshId) return;
    const room = list.find(item => item.id === preferred) ?? list[0];
    for (const id of pending.keys()) {
      if (!list.some(item => item.id === id && item.state === "active")) pending.delete(id);
    }
    rooms.replaceChildren(...list.map(item =>
      new Option(`${item.projectId} · ${item.sessionId} · ${item.state}`, item.id)));
    if (room) rooms.value = room.id;
    selectRoom(room);
    if (!room || room.state !== "active") {
      status.textContent = room ? "Room closed. Reopening requires new invitations." : "No shared rooms.";
      return;
    }
    const input = { roomId: room.id };
    const [history, requests, specs] = await Promise.allSettled([
      call("chat.history", input),
      Promise.all([call("requests.list", input), call("forms.list", input)]),
      call("specs.list", { ...input, projectId: room.projectId }),
    ]);
    if (id !== refreshId) return;
    element("error").textContent = "";
    for (const result of [history, requests, specs]) {
      if (result.status !== "rejected") continue;
      if (result.reason instanceof RoomsError && result.reason.code === "FORBIDDEN") throw result.reason;
      showError(result.reason);
    }
    if (history.status === "fulfilled") renderHistory(history.value);
    if (requests.status === "fulfilled") renderRequests(element("requests"), room.id, ...requests.value);
    if (specs.status !== "fulfilled") return;
    element("specs").replaceChildren(...specs.value.map(spec => {
      const button = document.createElement("button");
      button.textContent = spec.name;
      button.onclick = () => void openSpec(room, spec.name);
      return button;
    }));
    if (!specs.value.length) element("specs").textContent = "No specs.";
  } catch (error) {
    if (id !== refreshId) return;
    if (error instanceof RoomsError && error.code === "FORBIDDEN") selectRoom();
    showError(error);
  } finally {
    if (id === refreshId) refreshing = false;
  }
}

host.onItem(item => {
  const target = item && "kind" in item && item.kind === "session" && item.action === "share-session"
    ? item : null;
  sessionId = target?.sessionId ?? null;
  element("share-target").textContent = target
    ? `Share: ${target.sessionTitle || target.sessionId}` : "Choose Share in Rooms on a session.";
  updateControls();
});

async function canSwitch() {
  if (!dirty() && (!prompt.value || (selected && pending.has(selected.id)))) return true;
  return confirmDiscard("Discard unsaved changes and leave this room?");
}

share.onclick = async () => {
  const target = sessionId;
  if (!target || !await canSwitch() || sessionId !== target) return;
  sharing = true;
  updateControls();
  try {
    const room = await call("rooms.share", { projectId: projects.value, sessionId: target });
    if (sessionId !== target) return;
    sessionId = null;
    element("share-target").textContent = `Shared ${target}`;
    selectRoom(room);
    await refresh(room.id);
  } catch (error) { showError(error); }
  finally { sharing = false; updateControls(); }
};

for (const [id, op] of Object.entries(actions)) {
  element(id).onclick = async () => {
    if (!selected) return;
    const roomId = selected.id;
    if (op === "rooms.close" && (!await canSwitch() || selected?.id !== roomId)) return;
    managing = true;
    updateControls();
    try {
      const member = element<HTMLInputElement>("member").value.trim();
      await call(op, { roomId, username: member });
      await refresh();
    } catch (error) { showError(error); }
    finally { managing = false; updateControls(); }
  };
}

async function submit(op: "chat.send" | "chat.confirm") {
  if (selected?.state !== "active" || busy.has(selected.id)) return;
  const roomId = selected.id;
  let item = pending.get(roomId);
  if (!item) {
    if (op === "chat.confirm" || !prompt.value.trim()) return;
    if (new TextEncoder().encode(prompt.value).length > 16 * 1024) {
      showError("Message exceeds 16 KiB.");
      return;
    }
    item = { roomId, nonce: crypto.randomUUID(), text: prompt.value };
    pending.set(roomId, item);
  }
  busy.add(roomId);
  updateControls();
  try {
    const result = await call(op, item);
    if (result.state === "accepted" || result.state === "cancelled") pending.delete(roomId);
    if (selected?.id !== roomId) return;
    element("send-status").textContent = result.state;
    if (result.state === "accepted") prompt.value = "";
    await refresh();
  } catch (error) {
    if (op === "chat.confirm" && error instanceof RoomsError &&
        (error.code === "NOT_FOUND" || error.code === "FORBIDDEN")) {
      pending.delete(roomId);
    }
    if (selected?.id === roomId) showError(error);
  } finally {
    busy.delete(roomId);
    updateControls();
  }
}

rooms.onchange = async () => {
  const target = rooms.value;
  rooms.value = selected?.id ?? "";
  if (!await canSwitch()) return;
  selectRoom();
  rooms.value = target;
  void refresh(target);
};
element("refresh").onclick = () => void (username ? refresh() : initialize());
send.onclick = () => void submit("chat.send");
check.onclick = () => void submit("chat.confirm");

async function initialize() {
  try {
    const identity = await call("me");
    element("identity").textContent = identity.username;
    if (identity.role === "owner") {
      const list = await call("projects.list");
      projects.replaceChildren(...list.map(project => new Option(project.id, project.id)));
      element("owner-controls").classList.remove("hidden");
    }
    username = identity.username;
    await refresh();
  } catch (error) { showError(error); }
}

host.onReady(context => {
  if (mounted || context.surface === "background") return;
  mounted = true;
  void initialize();
});

setInterval(() => {
  if (username && !document.hidden && !refreshing && !element<HTMLDialogElement>("discard").open) void refresh();
}, 5000);
