import { call, element, host, showError, type Identity, type Room } from "./api";

const dialog = element<HTMLDialogElement>("room-dialog");
const project = element<HTMLSelectElement>("project");
const roomProject = element<HTMLSelectElement>("room-project");
let catalog: { id: string; label?: string }[] = [];
const sessions = element<HTMLSelectElement>("session");
const name = element<HTMLInputElement>("room-name");
const submit = element<HTMLButtonElement>("share");
const info = element("form-info");
const error = element("form-error");
const member = element<HTMLInputElement>("member");
const menu = element<HTMLDetailsElement>("manage");
const create = element<HTMLButtonElement>("create");
const tabs = ["chat", "members", "specs"];
let spanish = false;
let owner: boolean | undefined;
let collaboration = false;
let requestsEnabled = false;
let current: Room | undefined;
let saving = false;
let generation = 0;
let target: { sessionId: string; sessionTitle: string } | undefined;
let action: "create" | "edit" | "delete" | "add" | "remove" = "create";
let original: Room | undefined;

export function t(en: string, es: string) {
  return spanish ? es : en;
}

export function localize(locale: string) {
  spanish = locale.startsWith("es");
  document.documentElement.lang = spanish ? "es" : "en";
  for (const node of document.querySelectorAll<HTMLElement>("[data-es]")) {
    node.dataset.en ??= node.textContent ?? "";
    node.textContent = t(node.dataset.en, node.dataset.es ?? "");
  }
  member.placeholder = t("Username", "Usuario");
  element<HTMLTextAreaElement>("prompt").placeholder = t("Write a message…", "Escribe un mensaje…");
}

function showTab(active: string) {
  for (const tab of tabs) {
    element(`${tab}-view`).hidden = tab !== active;
    element(`${tab}-tab`).setAttribute("aria-pressed", String(tab === active));
  }
}

function validate() {
  submit.disabled = saving || ((action === "edit" || action === "create") && !name.value.trim()) ||
    ((action === "create" || action === "add") && (!project.value || !sessions.value));
}

function suggestName() {
  const option = sessions.selectedOptions[0];
  name.value = (option?.dataset.title ?? option?.text ?? "").slice(0, 100);
  validate();
}

async function loadSessions() {
  const request = ++generation;
  sessions.replaceChildren();
  error.textContent = "";
  info.textContent = t("Loading sessions…", "Cargando sesiones…");
  suggestName();
  try {
    const list = await call("sessions.list", { projectId: project.value, unshared: action === "add" });
    if (request !== generation) return;
    sessions.replaceChildren(...list.map(s => {
      const option = new Option(`${s.title} · ${s.id}`, s.id);
      option.dataset.title = s.title;
      return option;
    }));
    info.textContent = !list.length ? t("Start a new chat in this project, then refresh sessions.",
      "Abre un nuevo chat en este proyecto y actualiza las sesiones.") : action === "add" ?
      t("All room members will have access to this project and chat history.",
        "Todos los miembros de la sala tendrán acceso al proyecto y al historial de este chat.") : "";
    suggestName();
  } catch (reason) {
    if (request !== generation) return;
    info.textContent = "";
    error.textContent = reason instanceof Error ? reason.message : String(reason);
  }
}

function openForm(mode: typeof action, room?: Room) {
  if (dialog.open || saving) return;
  original = room;
  action = mode;
  const creating = mode === "create" || mode === "add";
  const deleting = mode === "delete" || mode === "remove";
  const label = mode === "add" ? t("Add project", "Añadir proyecto") :
    mode === "remove" ? t("Remove project", "Quitar proyecto") :
    creating ? t("Create room", "Crear sala") :
    deleting ? t("Delete room", "Eliminar sala") : t("Edit name", "Editar nombre");
  element("dialog-title").textContent = label;
  submit.textContent = mode === "edit" ? t("Save", "Guardar") : label;
  submit.className = deleting ? "danger" : "primary";
  element("source").hidden = !creating;
  element("name-row").hidden = deleting || mode === "add";
  name.disabled = deleting;
  name.value = room?.name ?? "";
  info.textContent = room ? `${room.name} · ${room.projectId} · ${room.sessionTitle}` : "";
  error.textContent = "";
  if (mode === "remove") info.textContent += t(
    ". Remove access through this room for all members? Files and the original chat will remain.",
    ". ¿Quitar el acceso por esta sala a todos los participantes? Se conservan el chat y los archivos.");
  if (mode === "delete") info.textContent += t(
    ". Permanently remove this room for everyone? The original chat, files and already submitted work remain.",
    ". ¿Eliminar esta sala para todos? Se conservan el chat, los archivos y las tareas ya enviadas.");
  if (creating) {
    const available = catalog.filter(p => !room?.projects.some(item => item.projectId === p.id));
    project.replaceChildren(...available.map(p => new Option(p.label ?? p.id, p.id)));
    element("reload").hidden = !!target;
    if (target) {
      sessions.replaceChildren(new Option(target.sessionTitle || target.sessionId, target.sessionId));
      suggestName();
    } else {
      void loadSessions();
    }
  }
  validate();
  dialog.showModal();
  if (deleting) element("cancel").focus();
}

function openTarget() {
  if (!target || dialog.open || !project.value || saving) return;
  if (owner) openForm("create");
}

export function setIdentity({ username, capabilities }: Identity, projects: { id: string; label?: string }[]) {
  lastList = "";
  owner = capabilities.manage;
  if (!owner) target = undefined;
  collaboration = capabilities.collaboration;
  requestsEnabled = capabilities.accessRequests;
  catalog = projects;
  element("identity").textContent = `${username} · ${owner ? t("Owner", "Propietario") : t("Member", "Miembro")}`;
  create.hidden = !owner;
  create.disabled = !projects.length;
  project.replaceChildren(...projects.map(p => new Option(p.id, p.id)));
  openTarget();
}

export function resetIdentity() {
  owner = collaboration = requestsEnabled = false;
  catalog = [];
  target = original = undefined;
  generation++;
  dialog.close();
  project.replaceChildren();
  sessions.replaceChildren();
  create.hidden = true;
  element("candidates").replaceChildren();
  element("invite-scope").textContent = "";
}

function renderMembers(room: Room) {
  element("members-tab").textContent = `${t("Members", "Participantes")} (${room.members.length})`;
  element("invite-form").hidden = !owner || !collaboration;
  element("leave").hidden = !!owner;
  element("codes").hidden = !owner || !requestsEnabled;
  element("invite-scope").textContent = room.projects.map(p => `${p.projectId} · ${p.sessionTitle}`).join(", ");
  const rows = room.members.map(user => {
    const row = document.createElement("div");
    row.className = "toolbar";
    const label = document.createElement("span");
    label.className = "grow";
    const role = user.role === "owner" ? t("Owner", "Propietario") : t("Member", "Miembro");
    label.textContent = `${user.username} · ${role}`;
    row.append(label);
    if (owner && user.role === "member") {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = t("Remove", "Retirar");
      remove.onclick = () => void manage("rooms.revoke", room, user.username);
      row.append(remove);
    }
    return row;
  });
  element("members").replaceChildren(...rows);
}

let lastList = "";
export function renderRooms(list: Room[], room?: Room) {
  const changed = current?.id !== room?.id || current?.state !== room?.state || current?.sessionId !== room?.sessionId;
  const signature = JSON.stringify([list, room?.id, room?.sessionId, spanish, owner, collaboration, requestsEnabled, catalog]);
  if (signature === lastList) return;
  lastList = signature;
  current = room;
  document.body.classList.toggle("selected", !!room);
  element("rooms").replaceChildren(...list.map(item => {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.id = item.id;
    button.setAttribute("aria-current", String(room?.id === item.id));
    const meta = document.createElement("small");
    const state = item.state === "active" ? t("Active", "Activa") : t("Closed", "Cerrada");
    const ids = item.projects.map(p => p.projectId).join(", ");
    meta.textContent = `${t("Projects", "Proyectos")}: ${ids} · ${state} · ${item.members.length}`;
    button.append(item.name, meta);
    button.onclick = () => void navigate(item.id);
    return button;
  }));
  if (changed) {
    menu.open = false;
    member.value = "";
    showTab("chat");
    if (original && original.id !== room?.id) dialog.close();
  }
  element("list-empty").hidden = !!list.length;
  element("detail").hidden = !room;
  element("empty").hidden = !!room;
  element("status").textContent = owner && !catalog.length ? t("Configure a project first.", "Configura primero un proyecto.") :
    list.length ? t("Choose a room.", "Selecciona una sala.") :
    owner ? t("Create a room from an existing chat.", "Crea una sala a partir de un chat existente.") :
      requestsEnabled ? t("Request access with a code from the owner.", "Solicita acceso con el código del propietario.") :
        t("Ask the owner to invite you.", "Pide al propietario que te invite.");
  element("room-title").textContent = room?.name ?? "";
  element("target").textContent = room ? `${t("Project", "Proyecto")} ${room.projectId} · ${room.sessionTitle}` : "";
  element("target").title = room?.sessionId ?? "";
  menu.hidden = !owner;
  const active = room?.state === "active";
  roomProject.replaceChildren(...(room?.projects ?? []).map(item => {
    const label = catalog.find(p => p.id === item.projectId)?.label ?? item.projectId;
    return new Option(`${label} · ${item.sessionTitle}`, item.sessionId);
  }));
  roomProject.value = room?.sessionId ?? "";
  element("add-project").hidden = !active || !owner || room.projects.length >= catalog.length;
  element("remove-project").hidden = !active || !owner || room.projects.length < 2;
  element("active").hidden = !active;
  element("closed").hidden = active;
  element("close-room").hidden = !active;
  element("reopen-room").hidden = active;
  if (room && active) renderMembers(room);
  else element("members").replaceChildren();
}

type Navigate = (id: string, confirm?: boolean, sessionId?: string) => Promise<void>;
let navigate: Navigate;
let canLeave: () => Promise<boolean>;

async function manage(op: "rooms.invite" | "rooms.revoke" | "rooms.close" | "rooms.reopen", room: Room, username = "") {
  if (saving || current?.id !== room.id) return;
  menu.open = false;
  saving = true;
  try {
    if (op === "rooms.close" && !await canLeave()) return;
    if (current?.id !== room.id) return;
    const input = op === "rooms.invite" ?
      { usernames: username.split(",").map(n => n.trim()), revision: room.revision } : { username };
    await call(op, { roomId: room.id, ...input });
    if (current?.id !== room.id) return;
    if (op === "rooms.invite") member.value = "";
    await navigate(room.id, false);
  } catch (reason) { showError(reason); }
  finally { saving = false; }
}

async function save() {
  if (saving || submit.disabled) return;
  saving = true;
  validate();
  try {
    let id = "";
    let sessionId: string | undefined;
    if (action === "create") {
      const input = { projectId: project.value, sessionId: sessions.value, name: name.value };
      if (!await canLeave()) return;
      id = (await call("rooms.share", input)).id;
      // Reusing a room returns its primary chat, which may differ from the shared one.
      sessionId = input.sessionId;
    } else if (original) {
      const input = { roomId: original.id, revision: original.revision };
      if (action === "add" || action === "remove") {
        if (!await canLeave()) return;
        id = original.id;
        if (action === "add") {
          sessionId = sessions.value;
          await call("rooms.addProject", { ...input, projectId: project.value, sessionId });
        } else {
          const updated = await call("rooms.removeProject", { ...input, projectId: original.projectId });
          sessionId = updated.sessionId;
        }
      } else if (action === "delete") {
        if (!await canLeave()) return;
        await call("rooms.delete", input);
      } else {
        id = (await call("rooms.update", { ...input, name: name.value })).id;
      }
    }
    dialog.close();
    await navigate(id, false, sessionId);
  } catch (reason) {
    error.textContent = reason instanceof Error ? reason.message : String(reason);
  } finally { saving = false; validate(); }
}

export function bindRooms(go: Navigate, confirm: () => Promise<boolean>) {
  navigate = go;
  canLeave = confirm;
  for (const tab of tabs) element(`${tab}-tab`).onclick = () => {
    showTab(tab);
    if (tab === "members" && owner && collaboration) {
      const roomId = current?.id;
      void call("users.list").then(users => {
        if (!owner || current?.id !== roomId) return;
        element("candidates").replaceChildren(...users.filter(u => !u.suspended &&
          !current?.members.some(m => m.username === u.username)).map(u => new Option(u.username, u.username)));
      }).catch(showError);
    }
  };
  create.onclick = () => openForm("create");
  roomProject.onchange = () => {
    if (!current) return;
    const sessionId = roomProject.value;
    roomProject.value = current.sessionId;
    void navigate(current.id, true, sessionId);
  };
  element("add-project").onclick = () => { if (current) openForm("add", current); };
  element("remove-project").onclick = () => { if (current) openForm("remove", current); };
  element("back").onclick = () => void navigate("");
  element("reload").onclick = () => void loadSessions();
  project.onchange = () => { if (!target) void loadSessions(); };
  sessions.onchange = suggestName;
  name.oninput = validate;
  dialog.oncancel = event => { if (saving) event.preventDefault(); };
  dialog.onclose = () => { generation++; target = undefined; original = undefined; };
  element("cancel").onclick = () => { if (!saving) dialog.close(); };
  // The host's sandbox permits scripts but blocks native form submission.
  submit.onclick = () => void save();
  name.onkeydown = event => { if (event.key === "Enter" && !event.isComposing) submit.click(); };
  for (const mode of ["edit", "delete"] as const) {
    element(mode).onclick = () => { menu.open = false; if (current) openForm(mode, current); };
  }
  element("close-room").onclick = () => { if (current) void manage("rooms.close", current); };
  element("reopen-room").onclick = () => { if (current) void manage("rooms.reopen", current); };
  member.onkeydown = event => { if (event.key === "Enter" && !event.isComposing) element("invite").click(); };
  element("invite").onclick = () => {
    if (current && member.value.trim()) void manage("rooms.invite", current, member.value.trim());
  };
  host.onItem(item => {
    if (owner === false || dialog.open || !item || !("kind" in item) || item.kind !== "session" ||
        item.action !== "share-session") return;
    target = item;
    openTarget();
  });
}
