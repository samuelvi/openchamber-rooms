import { call, element, showError, type Account, type Application, type Identity, type Room } from "./api";
import { t } from "./rooms";

type View = "users" | "access-requests" | "activity";
const dialog = element<HTMLDialogElement>("access-dialog");
const content = element("access-content");
const error = element("access-error");
const search = element<HTMLInputElement>("search-user");
const code = element<HTMLInputElement>("access-code");
const reason = element<HTMLInputElement>("reason");
const output = element<HTMLInputElement>("code-output");
const requests = element("access-requests");
const date = (seconds: number) => new Date(seconds * 1000).toLocaleString();
let identity: Identity;
let current: Room | undefined;
let list: Room[] = [];
let refresh: () => Promise<void>;
let revision = 0;
let view: View;

function row(text: string) {
  const article = document.createElement("article");
  article.className = "stack";
  const label = document.createElement("p");
  label.textContent = text;
  const actions = document.createElement("div");
  actions.className = "toolbar";
  article.append(label, actions);
  return { article, actions };
}

async function run(button: HTMLButtonElement, action: () => Promise<void>) {
  button.disabled = true;
  error.textContent = "";
  try {
    await action();
  } catch (failure) {
    if (dialog.open) error.textContent = failure instanceof Error ? failure.message : String(failure);
    else showError(failure);
  } finally { button.disabled = false; }
}

function button(text: string, action: () => Promise<void>) {
  const node = document.createElement("button");
  node.textContent = text;
  node.onclick = () => void run(node, action);
  return node;
}

async function reload() {
  await refresh();
  if (dialog.open) await show(view);
}

function requestRow(request: Application) {
  const room = list.find(r => r.id === request.room_id);
  const owner = identity.capabilities.manage;
  const scope = room?.projects.map(p => `${p.projectId} · ${p.sessionTitle}`).join(", ");
  const details = [owner && request.username, room?.name, scope, request.reason, request.state,
    request.state === "pending" && `${t("Expires", "Caduca")}: ${date(request.expires_at)}`];
  const { article, actions } = row(details.filter(Boolean).join("\n"));
  const id = request.id;
  if (request.state !== "pending") return article;
  if (!owner) {
    actions.append(button(t("Cancel request", "Cancelar solicitud"), async () => {
      await call("accessRequests.cancel", { id });
      await reload();
    }));
    return article;
  }
  if (room?.state === "active") {
    const changed = room.revision !== request.revision;
    const message = changed ? t("Room changed. Confirm current access", "La sala cambió. Confirmar acceso actual") :
      t("Approve", "Aprobar");
    const approve = button(message, async () => {
      await call("accessRequests.approve", { id, revision: room.revision, confirmChanges: changed });
      await reload();
    });
    approve.className = "primary";
    actions.append(approve);
  }
  actions.append(button(t("Reject", "Rechazar"), async () => {
    await call("accessRequests.reject", { id });
    await reload();
  }));
  return article;
}

function userRow({ username, suspended }: Account) {
  const { article, actions } = row(username + (suspended ? t(" · Suspended", " · Suspendido") : ""));
  actions.append(button(t("View access", "Ver accesos"), async () => {
    const user = await call("users.get", { username });
    const names = list.filter(room => user.rooms.includes(room.id)).map(room => room.name);
    const detail = document.createElement("p");
    detail.textContent = `${t("Rooms", "Salas")}: ${names.join(", ") || "—"}\n` +
      `${t("Projects", "Proyectos")}: ${user.projects.join(", ") || "—"}`;
    article.querySelector("small")?.remove();
    const container = document.createElement("small");
    container.append(detail);
    article.append(container);
  }));
  const toggle = button(suspended ? t("Reactivate", "Reactivar") : t("Suspend", "Suspender"), async () => {
    if (!suspended && !toggle.dataset.confirm) {
      toggle.dataset.confirm = "true";
      toggle.textContent = t("Confirm removal from all rooms", "Confirmar retirada de todas las salas");
      return;
    }
    await call(suspended ? "users.reactivate" : "users.suspend", { username });
    await reload();
  });
  actions.append(toggle);
  return article;
}

async function activity() {
  const notices = await call("notifications.list");
  const rows = notices.map(item => {
    const { article, actions } = row(`${date(item.created_at)} · ${item.event} · ${item.target}`);
    if (!item.seen) actions.append(button(t("Mark read", "Marcar como leído"), async () => {
      await call("notifications.read", { id: item.id });
      actions.replaceChildren();
    }));
    return article;
  });
  if (identity.capabilities.manage) {
    const audit = await call("audit.list");
    for (const item of audit) {
      rows.push(row(`${date(item.created_at)} · ${item.actor} · ${item.action} · ${item.target}`).article);
    }
  }
  return rows;
}

async function show(next: View) {
  const generation = ++revision;
  view = next;
  element("access-title").textContent = element(next).textContent;
  element("request-form").hidden = next !== "access-requests" || identity.capabilities.manage ||
    !identity.capabilities.accessRequests;
  search.hidden = next !== "users";
  search.placeholder = t("Search by username", "Buscar por usuario");
  content.replaceChildren();
  if (!dialog.open) dialog.showModal();
  const rows = next === "users" ? (await call("users.list")).map(userRow) :
    next === "activity" ? await activity() : (await call("accessRequests.list")).map(requestRow);
  if (generation !== revision) return;
  content.replaceChildren(...rows);
  if (!rows.length) content.textContent = t("No entries yet.", "Todavía no hay registros.");
  search.oninput = () => {
    for (const item of rows) item.hidden = !item.textContent?.toLowerCase().includes(search.value.toLowerCase());
  };
}

function clearLink() {
  output.hidden = true;
  output.value = "";
  element("code-status").textContent = "";
}

export function updateAccess(rooms: Room[], room?: Room) {
  if (current?.id !== room?.id || room?.state !== "active") clearLink();
  list = rooms;
  current = room;
}

export function resetAccess() {
  dialog.close();
  clearLink();
  element("access-actions").hidden = true;
  element("create").hidden = true;
  element("candidates").replaceChildren();
}

export function showCount(count: number) {
  const title = identity.capabilities.manage ? t("Access requests", "Solicitudes de acceso") :
    identity.capabilities.accessRequests ? t("Request access", "Solicitar acceso") : t("My requests", "Mis solicitudes");
  requests.textContent = count ? `${title} (${count})` : title;
}

export function bindAccess(me: Identity, refreshRooms: () => Promise<void>, canLeave: () => Promise<boolean>) {
  identity = me;
  refresh = refreshRooms;
  const { manage, accessRequests, collaboration } = me.capabilities;
  element("access-actions").hidden = false;
  element("users").hidden = !manage || !collaboration;
  requests.hidden = !accessRequests;
  showCount(0);
  for (const section of ["users", "activity", "access-requests"] as const) {
    const open = element<HTMLButtonElement>(section);
    open.onclick = () => void run(open, () => show(section));
  }
  element("access-close").onclick = () => dialog.close();
  dialog.onclose = () => {
    revision++;
    content.replaceChildren();
    search.value = code.value = reason.value = error.textContent = "";
  };
  const submit = element<HTMLButtonElement>("submit-request");
  submit.onclick = () => void run(submit, async () => {
    await call("accessRequests.create", { code: code.value.trim(), reason: reason.value.trim() });
    code.value = reason.value = "";
    await reload();
  });
  const leave = element<HTMLButtonElement>("leave");
  leave.onclick = () => void run(leave, async () => {
    const roomId = current?.id;
    if (!roomId || !await canLeave() || current?.id !== roomId) return;
    await call("rooms.leave", { roomId });
    await refresh();
  });
  output.onclick = () => output.select();
  for (const id of ["generate", "revoke-code"]) {
    const control = element<HTMLButtonElement>(id);
    control.onclick = () => void run(control, async () => {
      const roomId = current?.id;
      if (!roomId) return;
      clearLink();
      if (id === "generate") {
        const link = await call("accessCodes.create", { roomId });
        if (roomId !== current?.id) return;
        output.value = link.link;
        output.hidden = false;
        output.select();
        element("code-status").textContent = `${t("Expires", "Caduca")}: ${date(link.expiresAt)}`;
      } else {
        await call("accessCodes.revoke", { roomId });
        if (roomId === current?.id) element("code-status").textContent = t("Link revoked", "Enlace revocado");
      }
    });
  }
}
