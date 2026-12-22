import { call, showError, type Answer, type Field, type Form, type Permission } from "./api";

type Control = HTMLInputElement | HTMLSelectElement;
type FormControl = { field: Field; control: Control; label: HTMLLabelElement };
const DECISIONS = { once: "Allow once", reject: "Reject" };

function active(field: Field, answer: Record<string, Answer>) {
  return (field.when ?? []).every((condition) => {
    const current = answer[condition.key];
    if (current === undefined) return false;
    const equal = Array.isArray(current)
      ? current.some(value => value === condition.value)
      : current === condition.value;
    return condition.op === "eq" ? equal : !equal;
  });
}

function createControl(field: Field): Control {
  if (field.options) {
    const select = document.createElement("select");
    select.multiple = field.type === "multiselect";
    if (!select.multiple) select.add(new Option("Select…", ""));
    for (const option of field.options) {
      const entry = new Option(option.label, option.value);
      entry.selected = Array.isArray(field.default) ? field.default.includes(option.value) : field.default === option.value;
      select.add(entry);
    }
    return select;
  }

  const input = document.createElement("input");
  input.type = field.type === "boolean" ? "checkbox" :
    ["number", "integer"].includes(field.type) ? "number" :
    field.format === "email" ? "email" : field.format === "uri" ? "url" : "text";
  input.step = field.type === "integer" ? "1" : "any";
  if (field.minimum !== undefined) input.min = String(field.minimum);
  if (field.maximum !== undefined) input.max = String(field.maximum);
  if (field.minLength !== undefined) input.minLength = field.minLength;
  if (field.maxLength !== undefined) input.maxLength = field.maxLength;
  input.placeholder = field.placeholder || "";
  input.value = field.default === undefined ? "" : String(field.default);
  input.checked = field.default === true;
  return input;
}

function fieldValue(field: Field, control: Control): Answer | undefined {
  if (field.hidden) return field.default;
  if (field.type === "multiselect") {
    return Array.from((control as HTMLSelectElement).selectedOptions, option => option.value);
  }
  if (field.type === "boolean") return (control as HTMLInputElement).checked;
  if (field.type === "number" || field.type === "integer") return control.value === "" ? undefined : Number(control.value);
  return control.value || undefined;
}

function collectAnswers(controls: FormControl[]) {
  const answer: Record<string, Answer> = Object.create(null);
  // Conditions can reference answers from earlier fields, including hidden defaults.
  for (const { field, control, label } of controls) {
    const enabled = active(field, answer);
    const visible = enabled && !field.hidden;
    label.hidden = !visible;
    control.disabled = !visible;
    control.required = visible && !!field.required && field.type !== "boolean";
    const current = fieldValue(field, control);
    if (enabled && current !== undefined) answer[field.key] = current;
  }
  return answer;
}

async function reply(section: HTMLElement, op: "requests.reply" | "forms.reply",
                     input: Record<string, unknown>) {
  const buttons = section.querySelectorAll("button");
  for (const button of buttons) button.disabled = true;
  try {
    await call(op, input);
    section.remove();
  } catch (error) {
    for (const button of buttons) button.disabled = false;
    showError(error);
  }
}

type Target = { roomId: string; projectId: string; sessionId: string };
function renderPermission(target: Target, permission: Permission) {
  const section = document.createElement("section");
  const text = document.createElement("p");
  text.textContent = `${permission.action}: ${(permission.resources || []).join(", ")}`;
  section.append(text);
  for (const [decision, label] of Object.entries(DECISIONS)) {
    const button = document.createElement("button");
    button.textContent = label;
    button.onclick = () => void reply(section, "requests.reply", {
      ...target, requestId: permission.id, decision,
    });
    section.append(button);
  }
  return section;
}

function renderForm(target: Target, item: Form) {
  const form = document.createElement("form");
  const title = document.createElement("h3");
  title.textContent = item.title;
  form.append(title);
  const controls: FormControl[] = [];
  let unsupported = false;
  for (const field of item.fields) {
    const label = document.createElement("label");
    label.textContent = `${field.title || field.key}${field.description ? ` — ${field.description}` : ""} `;
    if (field.type === "external" || field.custom) {
      unsupported = true;
      label.append("Complete this form in the original OpenCode interface.");
    } else {
      const control = createControl(field);
      controls.push({ field, control, label });
      label.append(control);
    }
    form.append(label);
  }

  const submit = document.createElement("button");
  submit.textContent = "Submit answers";
  submit.disabled = unsupported;
  submit.type = "button";
  form.append(submit);
  if (!unsupported) {
    collectAnswers(controls);
    form.oninput = () => { collectAnswers(controls); };
  }
  form.onkeydown = event => {
    if (event.key === "Enter" && event.target instanceof HTMLInputElement && !event.isComposing) {
      event.preventDefault();
      submit.click();
    }
  };
  submit.onclick = () => {
    if (unsupported) return;
    const answer = collectAnswers(controls);
    if (form.reportValidity()) void reply(form, "forms.reply", { ...target, formId: item.id, answer });
  };
  return form;
}

export function renderRequests(container: HTMLElement, target: Target, permissions?: Permission[], forms?: Form[]) {
  // Keep the controls, focus and in-flight replies of unchanged requests.
  function update<T>(tag: "section" | "form", items: T[], render: (room: Target, item: T) => HTMLElement) {
    const children = container.querySelectorAll<HTMLElement>(`:scope > ${tag}`);
    const previous = new Map(Array.from(children, node => [node.dataset.signature, node]));
    const nodes = items.map(item => {
      const signature = JSON.stringify([target, item]);
      const node = previous.get(signature) ?? render(target, item);
      previous.delete(signature);
      node.dataset.signature = signature;
      return node;
    });
    for (const node of previous.values()) node.remove();
    const offset = tag === "form" ? container.querySelectorAll(":scope > section").length : 0;
    nodes.forEach((node, index) => {
      const current = container.children.item(offset + index);
      if (current !== node) container.insertBefore(node, current);
    });
  }
  if (permissions) update("section", permissions, renderPermission);
  if (forms) update("form", forms, renderForm);
}
