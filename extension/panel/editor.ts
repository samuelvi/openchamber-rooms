import { call, element, hasErrorCode, showError, type Lease, type Room } from "./api";

type Target = { roomId: string; projectId: string; path: string };
type Editor = { target: Target; lease: Lease; baseVersion: string; original: string; lost: boolean };
const LEASE_RENEWAL_MS = 30_000;
const text = element<HTMLTextAreaElement>("spec-text");
const save = element<HTMLButtonElement>("save-spec");
const status = element("spec-status");
const editorPanel = element("editor");
let editor: Editor | null = null;
let opening: Target | null = null;
let renewing = false;

export function dirty() {
  return editor !== null && text.value !== editor.original;
}

export function confirmDiscard(message: string): Promise<boolean> {
  const dialog = element<HTMLDialogElement>("discard");
  element("discard-message").textContent = message;
  dialog.returnValue = "keep";
  element("keep").onclick = () => dialog.close("keep");
  element("discard-confirm").onclick = () => dialog.close("discard");
  dialog.showModal();
  return new Promise(resolve => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "discard"), { once: true });
  });
}

async function release(target: Target, token: string) {
  try {
    await call("specs.release", { ...target, token });
  } catch (error) {
    if (!hasErrorCode(error, "FORBIDDEN", "NOT_FOUND", "INVALID", "LOCKED")) showError(error);
  }
}

export function closeEditor() {
  const previous = editor;
  editor = null;
  opening = null;
  editorPanel.classList.add("hidden");
  text.value = "";
  if (previous && !previous.lost) void release(previous.target, previous.lease.token);
}

export async function openSpec(room: Room, path: string) {
  if (editor || opening) {
    showError("Release the current editor first.");
    return;
  }
  const target = { roomId: room.id, projectId: room.projectId, path };
  opening = target;
  let lease: Lease | undefined;
  try {
    lease = await call("specs.acquire", target);
    if (opening !== target) return;
    const spec = await call("specs.read", target);
    if (opening !== target) return;
    text.value = spec.text;
    editor = { target, lease, baseVersion: spec.version, original: text.value, lost: false };
    lease = undefined;
    editorPanel.classList.remove("hidden");
    element("spec-name").textContent = path;
    save.disabled = false;
    status.textContent = "Reserved for editing.";
  } catch (error) {
    if (opening === target) showError(error);
  } finally {
    if (opening === target) opening = null;
    if (lease) void release(target, lease.token);
  }
}

function reservation({ target, lease }: Editor) {
  return { ...target, token: lease.token, generation: lease.generation };
}

save.addEventListener("click", async () => {
  const current = editor;
  if (!current || current.lost) return;
  save.disabled = true;
  const draft = text.value;
  try {
    const spec = await call("specs.save", {
      ...reservation(current), baseVersion: current.baseVersion, text: draft,
    });
    if (editor !== current) return;
    current.baseVersion = spec.version;
    current.original = draft;
    if (!current.lost) status.textContent = dirty() ? "New changes not yet saved." : "Saved.";
  } catch (error) {
    if (editor === current) showError(error);
  } finally {
    if (editor === current) save.disabled = current.lost;
  }
});

element("release-spec").addEventListener("click", async () => {
  if (dirty() && !await confirmDiscard("Discard unsaved spec changes?")) return;
  closeEditor();
});

setInterval(async () => {
  const current = editor;
  if (!current || current.lost || renewing) return;
  renewing = true;
  try {
    const lease = await call("specs.renew", reservation(current));
    if (editor === current) current.lease = lease;
  } catch (error) {
    if (editor !== current) return;
    current.lost = true;
    save.disabled = true;
    status.textContent = "Reservation lost. Copy your draft before releasing the editor.";
    showError(error);
  } finally {
    renewing = false;
  }
}, LEASE_RENEWAL_MS);
