import { connectHost } from "@openchamber/sdk";

const PROTOCOL_VERSION = 1;
// Larger specs need the SDK's byte transport.
const SDK_BODY_LIMIT_CHARS = 64_000;

export const host = connectHost();
export const utf8 = new TextEncoder();
export const element = <T extends HTMLElement = HTMLElement>(id: string) => {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing Rooms element: ${id}`);
  return node as T;
};

type Role = "owner" | "member";
type Member = { username: string; role: Role };
export type Identity = Member & {
  version: string;
  pendingRequests: number;
  capabilities: { manage: boolean; accessRequests: boolean; collaboration: boolean };
};
export type Account = { username: string; suspended: boolean };
export type Application = {
  id: string; username: string; reason: string; state: string;
  room_id?: string; revision?: number; expires_at: number;
};
export type Project = {
  sessionTitle: string;
  projectId: string;
  sessionId: string;
};
export type Room = Project & {
  id: string;
  name: string;
  revision: number;
  projects: Project[];
  state: "active" | "closed";
  role: Role;
  members: Member[];
};
export type Submission = {
  actor: string;
  nonce: string;
  text: string;
  state: "pending" | "dispatching" | "accepted" | "uncertain" | "cancelled";
};
export type History = {
  room: Room;
  messages: { role: string; text: string }[];
  submissions: Submission[];
};
export type Lease = { token: string; generation: number; expiresAt: number };
type Spec = { name: string; text: string; version: string };
export type Permission = { id: string; action: string; resources: string[] };
export type Answer = string | number | boolean | string[];
export type Field = {
  key: string;
  type: "string" | "boolean" | "integer" | "number" | "multiselect" | "external";
  title?: string;
  description?: string;
  format?: string;
  required?: boolean;
  hidden?: boolean;
  default?: Answer;
  custom?: boolean;
  placeholder?: string;
  options?: { label: string; value: string }[];
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
  when?: { key: string; op: "eq" | "neq"; value: string | number | boolean }[];
};
export type Form = { id: string; title: string; fields: Field[] };

type Results = {
  me: Identity;
  "users.list": Account[];
  "users.get": Account & { rooms: string[]; projects: string[] };
  "users.suspend": Account;
  "users.reactivate": Account;
  "notifications.list": { id: number; event: string; target: string; created_at: number; seen: number }[];
  "notifications.read": { read: boolean };
  "audit.list": { actor: string; action: string; target: string; created_at: number }[];
  "rooms.leave": { left: string };
  "accessCodes.create": { code: string; link: string; expiresAt: number };
  "accessCodes.revoke": { revoked: boolean };
  "accessRequests.list": Application[];
  "projects.list": { id: string; label?: string }[];
  "sessions.list": { id: string; title: string }[];
  "rooms.delete": { deleted: string };
  "rooms.list": Room[];
  "chat.history": History;
  "requests.list": Permission[];
  "forms.list": Form[];
  "specs.list": Pick<Spec, "name" | "version">[];
  "specs.release": { released: boolean };
} & Record<`accessRequests.${"create" | "approve" | "reject" | "cancel"}`, Pick<Application, "id" | "state">>
  & Record<`rooms.${"share" | "update" | "invite" | "revoke" | "close" | "reopen" | "addProject" | "removeProject"}`, Room>
  & Record<`chat.${"send" | "confirm"}`, Submission>
  & Record<`specs.${"read" | "save"}`, Spec>
  & Record<`specs.${"acquire" | "renew"}`, Lease>
  & Record<"forms.reply" | "requests.reply", { resolved: boolean }>;

class RoomsError extends Error {
  constructor(message: string, readonly code: string) {
    super(message);
  }
}

export function hasErrorCode(error: unknown, ...codes: string[]) {
  return error instanceof RoomsError && codes.includes(error.code);
}

export async function call<K extends keyof Results>(
  op: K, input: Record<string, unknown> = {},
): Promise<Results[K]> {
  const json = JSON.stringify({ v: PROTOCOL_VERSION, requestId: crypto.randomUUID(), op, input });
  const payload = json.length <= SDK_BODY_LIMIT_CHARS ? { body: json } : { bytes: utf8.encode(json) };
  const result = await host.serviceRequest({ method: "POST", path: "/rooms", ...payload });
  const body = JSON.parse(result.body);
  if (body?.ok !== true) {
    throw new RoomsError(body?.error?.message || "Rooms unavailable", body?.error?.code || "OFFLINE");
  }
  return body.data;
}

export function showError(error: unknown) {
  element("error").textContent = error instanceof Error ? error.message : String(error);
}
