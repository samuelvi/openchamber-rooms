import { applyHostReady } from "@openchamber/sdk/ui";
import { bindAccess, resetAccess, showCount, updateAccess } from "./access";
import { call, element, hasErrorCode, host, showError, utf8, type History, type Identity, type Room, type Submission } from "./api";
import { closeEditor, confirmDiscard, dirty, openSpec } from "./editor";
import { renderRequests } from "./requests";
import { bindRooms, localize, renderRooms, resetIdentity, setIdentity, t } from "./rooms";

const REFRESH_INTERVAL_MS = 5_000;
const SCROLL_THRESHOLD_PX = 32;

const prompt = element<HTMLTextAreaElement>("prompt");
// The textarea caps ASCII input. Multibyte text can reach the same byte budget sooner.
const MAX_PROMPT_BYTES = prompt.maxLength;
const send = element<HTMLButtonElement>("send");
const check = element<HTMLButtonElement>("check-send");
const sendStatus = element("send-status");
const messageList = element("messages");
const requestPanel = element("requests");
const specList = element("specs");
let selected: Room | undefined;
let account: Identity | undefined;
let mounted = false;
let refreshId = 0;
let refreshing = false;
let lastHistory = "";

type Pending = Pick<Submission, "nonce" | "text"> & { roomId: string; projectId: string; sessionId: string };
const pending = new Map<string, Pending>();
const busy = new Set<string>();

function isFinal(state: Submission["state"]) {
  return state === "accepted" || state === "cancelled";
}

function updateControls() {
  const active = selected?.state === "active";
  const waiting = selected && pending.has(selected.sessionId);
  const sending = selected && busy.has(selected.sessionId);
  prompt.disabled = !active || !!waiting;
  send.disabled = prompt.disabled || !!sending;
  check.hidden = !waiting || !active;
  check.disabled = !!sending;
}

function selectRoom(room?: Room) {
  if (selected?.id !== room?.id || selected?.state !== room?.state || selected?.sessionId !== room?.sessionId) {
    closeEditor();
    messageList.replaceChildren();
    lastHistory = "";
    requestPanel.replaceChildren();
    specList.replaceChildren();
    sendStatus.textContent = "";
    prompt.value = room ? pending.get(room.sessionId)?.text ?? "" : "";
  }
  selected = room;
  updateControls();
}

function renderRoomList(list: Room[], preferred?: string, sessionId?: string) {
  const byId = new Map(list.map(room => [room.id, room]));
  const base = preferred === undefined ? list[0] : byId.get(preferred);
  const target = base?.projects.find(p => p.sessionId === sessionId);
  const room = base && target ? { ...base, ...target } : base;
  for (const [id, item] of pending) {
    const active = byId.get(item.roomId);
    if (active?.state !== "active" || !active.projects.some(p => p.sessionId === id)) pending.delete(id);
  }
  selectRoom(room);
  updateAccess(list, room);
  renderRooms(list, room);
  return room;
}

function renderHistory({ room, messages, submissions }: History) {
  const last = pending.get(room.sessionId);
  const submission = submissions.find(item =>
    item.actor === account?.username && (last ? item.nonce === last.nonce : item.state === "uncertain"));
  if (submission && !busy.has(room.sessionId)) {
    if (isFinal(submission.state)) {
      pending.delete(room.sessionId);
      if (prompt.value === submission.text) prompt.value = "";
    } else if (!last && !prompt.value) {
      pending.set(room.sessionId, { roomId: room.id, projectId: room.projectId, sessionId: room.sessionId,
        nonce: submission.nonce, text: submission.text });
      prompt.value = submission.text;
    }
    sendStatus.textContent = submission.state;
    updateControls();
  }
  const signature = JSON.stringify(messages);
  if (signature === lastHistory) return;
  lastHistory = signature;
  const atBottom = messageList.scrollHeight - messageList.scrollTop - messageList.clientHeight < SCROLL_THRESHOLD_PX;
  messageList.replaceChildren(...messages.map(message => {
    const node = document.createElement("article");
    node.className = "message";
    node.dataset.role = message.role;
    const role = document.createElement("strong");
    role.textContent = message.role;
    node.append(role, document.createTextNode(`\n${message.text}`));
    return node;
  }));
  if (atBottom) messageList.scrollTop = messageList.scrollHeight;
}

async function refresh(preferred: string | null = selected?.id ?? "", sessionId = selected?.sessionId) {
  const id = ++refreshId;
  refreshing = true;
  try {
    const [list, me] = await Promise.all([call("rooms.list"), call("me")]);
    if (id !== refreshId) return;
    if (me.username !== account?.username || me.role !== account?.role || me.version !== account?.version ||
        JSON.stringify(me.capabilities) !== JSON.stringify(account?.capabilities)) {
      disconnect();
      await initialize();
      return;
    }
    showCount(me.pendingRequests);
    element("error").textContent = "";
    const room = renderRoomList(list, preferred ?? undefined, sessionId);
    if (room?.state !== "active") return;
    const input = { roomId: room.id, projectId: room.projectId, sessionId: room.sessionId };
    const [history, permissions, forms, specs] = await Promise.allSettled([
      call("chat.history", input),
      call("requests.list", input),
      call("forms.list", input),
      call("specs.list", input),
    ]);
    if (id !== refreshId) return;
    element("error").textContent = "";
    for (const result of [history, permissions, forms, specs]) {
      if (result.status !== "rejected") continue;
      if (hasErrorCode(result.reason, "FORBIDDEN", "NOT_FOUND")) throw result.reason;
      showError(result.reason);
    }
    if (history.status === "fulfilled") renderHistory(history.value);
    renderRequests(requestPanel, input,
      permissions.status === "fulfilled" ? permissions.value : undefined,
      forms.status === "fulfilled" ? forms.value : undefined);
    if (specs.status !== "fulfilled") return;
    specList.replaceChildren(...specs.value.map(spec => {
      const button = document.createElement("button");
      button.textContent = spec.name;
      button.onclick = () => void openSpec(room, spec.name);
      return button;
    }));
    if (!specs.value.length) specList.textContent = "No specs.";
  } catch (error) {
    if (id !== refreshId) return;
    if (hasErrorCode(error, "FORBIDDEN")) {
      disconnect();
      showUnavailable(error);
      return;
    }
    if (hasErrorCode(error, "NOT_FOUND")) renderRoomList([], "");
    showError(error);
  } finally {
    if (id === refreshId) refreshing = false;
  }
}

async function canSwitch() {
  if (!dirty() && (!prompt.value || (selected && pending.has(selected.sessionId)))) return true;
  return confirmDiscard(t("Discard unsaved changes and leave this room?", "¿Descartar cambios y salir de esta sala?"));
}

bindRooms(async (id, confirm = true, sessionId) => {
  if (confirm && (selected?.id !== id || sessionId) && !await canSwitch()) return;
  if (!id) {
    selectRoom();
    renderRooms([]);
  }
  await refresh(id, sessionId);
}, canSwitch);

async function submit(op: "chat.send" | "chat.confirm") {
  if (selected?.state !== "active" || busy.has(selected.sessionId)) return;
  const roomId = selected.id;
  const { projectId, sessionId } = selected;
  let item = pending.get(sessionId);
  if (!item) {
    if (op === "chat.confirm" || !prompt.value.trim()) return;
    if (utf8.encode(prompt.value).length > MAX_PROMPT_BYTES) {
      showError(`Message exceeds ${MAX_PROMPT_BYTES / 1024} KiB.`);
      return;
    }
    item = { roomId, projectId, sessionId, nonce: crypto.randomUUID(), text: prompt.value };
    pending.set(sessionId, item);
  }
  busy.add(sessionId);
  updateControls();
  try {
    const result = await call(op, item);
    if (isFinal(result.state)) pending.delete(sessionId);
    if (selected?.id !== roomId || selected.sessionId !== sessionId) return;
    sendStatus.textContent = result.state;
    if (result.state === "accepted") prompt.value = "";
    await refresh();
  } catch (error) {
    if (op === "chat.confirm" && hasErrorCode(error, "NOT_FOUND", "FORBIDDEN")) {
      pending.delete(sessionId);
    }
    if (selected?.sessionId === sessionId) showError(error);
  } finally {
    busy.delete(sessionId);
    updateControls();
  }
}

function disconnect() {
  account = undefined;
  resetIdentity();
  resetAccess();
  renderRoomList([], "");
  element("status").textContent = "";
}

function showUnavailable(error: unknown) {
  element("identity").textContent = hasErrorCode(error, "FORBIDDEN") ?
    t("Access denied · Retry with Refresh", "Acceso denegado · Pulsa Actualizar") :
    t("Unavailable · Retry with Refresh", "Sin conexión · Pulsa Actualizar");
  showError(error);
}

element("refresh").onclick = () => void (account ? refresh() : initialize());
send.onclick = () => void submit("chat.send");
check.onclick = () => void submit("chat.confirm");

async function initialize() {
  try {
    const identity = await call("me");
    if (!identity.capabilities || !identity.version?.startsWith("0.5.")) {
      throw new Error(t("This plugin needs Rooms Server 0.5.x. Check the service socket.",
        "Este plugin requiere Rooms Server 0.5.x. Comprueba el socket del servicio."));
    }
    const projects = await call("projects.list");
    setIdentity(identity, projects);
    bindAccess(identity, refresh, canSwitch);
    account = identity;
    await refresh(null);
  } catch (error) {
    showUnavailable(error);
  }
}

host.onReady(context => {
  applyHostReady(context, document.documentElement);
  localize(context.locale);
  if (mounted || context.surface === "background") return;
  mounted = true;
  void initialize();
});

setInterval(() => {
  if (account && !document.hidden && !refreshing && !document.querySelector("dialog[open]")) void refresh();
}, REFRESH_INTERVAL_MS);
