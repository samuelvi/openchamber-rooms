import { call, showError, type Answer, type Field, type Form, type Permission } from "./api";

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

export function renderRequests(container: HTMLElement, roomId: string, permissions: Permission[], forms: Form[]) {
  const signature = JSON.stringify([roomId, permissions, forms]);
  if (container.dataset.signature === signature) return;
  container.dataset.signature = signature;
  container.replaceChildren();
  for (const permission of permissions) {
    const section = document.createElement("section");
    const text = document.createElement("p");
    text.textContent = `${permission.action}: ${(permission.resources || []).join(", ")}`;
    section.append(text);
    for (const decision of ["once", "reject"]) {
      const button = document.createElement("button");
      button.textContent = decision === "once" ? "Allow once" : "Reject";
      button.onclick = async () => {
        const buttons = section.querySelectorAll("button");
        buttons.forEach(item => item.disabled = true);
        try {
          await call("requests.reply", { roomId, requestId: permission.id, decision });
          section.remove();
          delete container.dataset.signature;
        } catch (error) {
          buttons.forEach(item => item.disabled = false);
          showError(error);
        }
      };
      section.append(button);
    }
    container.append(section);
  }
  for (const item of forms) {
    const form = document.createElement("form");
    const title = document.createElement("h3");
    title.textContent = item.title;
    form.append(title);
    const controls = new Map<string, HTMLInputElement | HTMLSelectElement>();
    const labels = new Map<string, HTMLLabelElement>();
    const value = (field: Field): Answer | undefined => {
      const control = controls.get(field.key)!;
      if (field.type === "multiselect") {
        return Array.from((control as HTMLSelectElement).selectedOptions).map(option => option.value);
      }
      if (field.type === "boolean") return (control as HTMLInputElement).checked;
      if (field.type === "number" || field.type === "integer") return control.value === "" ? undefined : Number(control.value);
      return control.value || undefined;
    };
    const collect = () => {
      const answer: Record<string, Answer> = Object.create(null);
      for (const field of item.fields) {
        if (field.type === "external") continue;
        const enabled = active(field, answer);
        const control = controls.get(field.key)!;
        labels.get(field.key)!.hidden = !enabled || !!field.hidden;
        control.disabled = !enabled || !!field.hidden;
        control.required = enabled && !field.hidden && !!field.required && field.type !== "boolean";
        const current = field.hidden ? field.default : value(field);
        if (enabled && current !== undefined) answer[field.key] = current;
      }
      return answer;
    };
    let unsupported = false;
    for (const field of item.fields) {
      const label = document.createElement("label");
      label.textContent = `${field.title || field.key}${field.description ? ` — ${field.description}` : ""} `;
      if (field.type === "external" || field.custom) {
        unsupported = true;
        label.append("Complete this form in the original OpenCode interface.");
        form.append(label);
        continue;
      }
      let control: HTMLInputElement | HTMLSelectElement;
      if (field.options) {
        const select = document.createElement("select");
        select.multiple = field.type === "multiselect";
        if (!select.multiple) select.add(new Option("Select…", ""));
        for (const option of field.options) {
          const entry = new Option(option.label, option.value);
          entry.selected = Array.isArray(field.default) ? field.default.includes(option.value) : field.default === option.value;
          select.add(entry);
        }
        control = select;
      } else {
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
        control = input;
      }
      controls.set(field.key, control);
      labels.set(field.key, label);
      label.append(control);
      form.append(label);
    }
    const submit = document.createElement("button");
    submit.textContent = "Submit answers";
    submit.disabled = unsupported;
    submit.type = "submit";
    form.append(submit);
    if (!unsupported) {
      collect();
      form.oninput = () => { collect(); };
      form.onsubmit = async event => {
        event.preventDefault();
        const answer = collect();
        if (!form.reportValidity()) return;
        submit.disabled = true;
        try {
          await call("forms.reply", { roomId, formId: item.id, answer });
          form.remove();
          delete container.dataset.signature;
        } catch (error) { submit.disabled = false; showError(error); }
      };
    } else {
      form.onsubmit = event => event.preventDefault();
    }
    container.append(form);
  }
}
