import assert from "node:assert/strict";
import { mkdirSync, readFileSync, renameSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { chromium } from "playwright-core";

const evidence = "/tmp/evidence";
mkdirSync(evidence, { recursive: true });
const read = path => readFileSync(path, "utf8");
const [session, other, unrelated, secondB] = JSON.parse(read("/home/room1/sessions.json"));
const browser = await chromium.launch({ executablePath: "/usr/bin/chromium" });

async function eventually(condition, label) {
  const end = Date.now() + 20000;
  while (Date.now() < end) {
    if (await condition()) return;
    await delay(200);
  }
  throw new Error(`Timed out: ${label}`);
}

async function login(port) {
  const context = await browser.newContext({ baseURL: `http://127.0.0.1:${port}`, locale: "en-US" });
  context.setDefaultTimeout(12000);
  const response = await context.request.post("/auth/session", { data: { password: read(`/run/web-${port}`) } });
  assert.equal(response.status(), 200);
  return context;
}

async function openRooms(page, username) {
  await page.goto("/");
  // On first sign-in the member's initial chat view can replace an early sidebar selection.
  if (username !== "room1") await page.getByText("Fixture", { exact: true }).first().waitFor();
  await page.getByText("Rooms", { exact: true }).first().click();
  const panel = page.getByRole("main").frameLocator("iframe[title=Rooms]").frameLocator("iframe");
  await panel.locator("#identity").filter({ hasText: username }).waitFor();
  return panel;
}

async function sharedProjects(context) {
  const response = await context.request.get("/api/config/settings");
  assert.ok(response.ok());
  const { projects } = await response.json();
  return projects.filter(p => p.path.startsWith("/run/openchamber-rooms/shared/"));
}

async function openSharedFile(context, own, foreign) {
  const page = await context.newPage();
  await page.goto("/");
  const project = page.getByText(`Proyecto ${own} ·`, { exact: false }).first();
  await project.hover();
  assert.equal(await page.getByText(`Proyecto ${foreign} ·`, { exact: false }).count(), 0);
  await page.getByRole("button", { name: "New session", exact: true }).last().click();
  await page.getByRole("button", { name: "Files", exact: true }).last().click();
  await page.getByText("specs", { exact: true }).first().click();
  await page.getByText("proyecto.md", { exact: true }).first().click();
  await page.getByText(own === "A" ? /Mostrar el nombre/ : /Mostrar el número/).first().waitFor();
  await page.screenshot({ path: `${evidence}/11-project-${own}.png` });
  await page.close();
}

async function restart() {
  const pid = read("/run/rooms.pid");
  process.kill(Number(pid), "SIGTERM");
  await eventually(() => read("/run/rooms.pid") !== pid, "Rooms restart");
}

async function run() {
  const owner = await login(3101);
  const member = await login(3102);
  const page = await owner.newPage();
  const guestPage = await member.newPage();
  await page.goto("/");
  for (const label of ["Proyecto A · Catálogo", "Proyecto B · Pedidos"]) {
    await page.getByText(label, { exact: true }).first().waitFor();
  }
  console.log("Owner sees both registered projects on the Web home screen");
  // Keep the native chat's dock preferences independent of the full-page view.
  const chat = await (await login(3101)).newPage();
  await chat.goto(`/?session=${session}`);
  await chat.getByText("Native marker", { exact: true }).first().waitFor();
  const panel = await openRooms(page, "room1");
  const guest = await openRooms(guestPage, "user1");
  const click = id => panel.locator(`#${id}`).click();
  const shot = name => page.screenshot({ path: `${evidence}/${name}.png` });
  const room = panel.locator("#rooms button");
  const menu = async id => {
    await panel.locator("#manage summary").click();
    await click(id);
  };
  const create = async () => {
    await click("create");
    await panel.locator("#project").selectOption("A");
    await panel.locator("#session").selectOption(session);
    assert.equal(await panel.locator(`#session option[value="${unrelated}"]`).count(), 0);
    await panel.locator("#room-name").fill("Delivery");
    await shot("01-create");
    await click("share");
    await panel.locator("#room-dialog").waitFor({ state: "hidden" });
    await panel.locator("#target").filter({ hasText: "A · Review A" }).waitFor();
    assert.equal(await panel.locator("#target").getAttribute("title"), session);
    assert.equal(await room.count(), 1);
  };
  await panel.locator("#list-empty").waitFor();
  await create();
  const id = await room.getAttribute("data-id");
  assert.ok(id);
  await click("members-tab");
  assert.equal(await panel.locator("#members").innerText(), "room1 · Owner");
  assert.equal(await panel.locator("#members button").count(), 0);
  console.log("01: owner creates a room from the sidebar");
  await chat.getByRole("button", { name: "Open session actions" }).click();
  await chat.getByRole("menuitem", { name: "Export" }).hover();
  await chat.getByText("Share in Rooms", { exact: true }).click();
  const shortcut = chat.frameLocator("iframe[title=Rooms]").frameLocator("iframe");
  await shortcut.locator("#room-dialog").waitFor();
  assert.equal(await shortcut.locator("#session").inputValue(), session);
  await shortcut.locator("#project").selectOption("B");
  await shortcut.locator("#share").click();
  await shortcut.locator("#form-error").filter({ hasText: "in this project" }).waitFor();
  await shortcut.locator("#project").selectOption("A");
  await shortcut.locator("#share").click();
  await shortcut.locator("#room-dialog").waitFor({ state: "hidden" });
  assert.equal(await shortcut.locator("#rooms button").getAttribute("data-id"), id);
  await chat.getByRole("button", { name: "Rooms", exact: true }).last().click();
  await chat.goto(`/?session=${session}`);
  console.log("02: Share in Rooms selects the original room");
  await menu("edit");
  await panel.locator("#room-name").fill("  ");
  assert.ok(await panel.locator("#share").isDisabled());
  await click("cancel");
  assert.equal(await panel.locator("#room-title").innerText(), "Delivery");
  await menu("edit");
  await panel.locator("#room-name").fill("Reviewed");
  await shot("03-edit");
  await click("share");
  await panel.getByRole("heading", { name: "Reviewed" }).waitFor();
  await restart();
  await openRooms(page, "room1");
  await panel.getByRole("heading", { name: "Reviewed" }).waitFor();
  assert.equal(await room.getAttribute("data-id"), id);
  console.log("03: edit survives a server restart and reload");
  await guest.locator("#list-empty").waitFor();
  const invite = async () => {
    await click("members-tab");
    await panel.locator("#member").fill("user1");
    await click("invite");
    await panel.locator("#members").filter({ hasText: "user1" }).waitFor();
    await guest.locator("#refresh").click();
    await guest.locator("#rooms button").click();
    await guest.locator("#members-tab").click();
    await guest.locator("#members").filter({ hasText: "room1" }).waitFor();
    assert.ok(await guest.locator("#manage").isHidden());
    assert.ok(await guest.locator("#create").isHidden());
    assert.equal(await guest.locator("#members > div").count(), 2);
  };
  await invite();
  await shot("04-members");
  console.log("04: separate member sees the shared room and cannot administer it");
  await guest.locator("#chat-tab").click();
  await guest.locator("#messages").filter({ hasText: "Native marker" }).waitFor();
  const text = `Shared ${Date.now()}`;
  await guest.locator("#prompt").fill(text);
  await guest.locator("#send").click();
  await chat.getByText(`[user1] ${text}`, { exact: true }).first().waitFor();
  await chat.getByText("Rooms test reply", { exact: true }).nth(1).waitFor();
  await click("chat-tab");
  for (const view of [panel, guest]) {
    await view.locator("#messages").filter({ hasText: text }).waitFor();
    await view.locator('#messages [data-role="assistant"]').nth(1).waitFor();
  }
  const composer = chat.locator(".cm-content[contenteditable=true]").first();
  await composer.click();
  await chat.keyboard.insertText("Native follow-up");
  await chat.keyboard.press("Enter");
  await guest.locator("#messages").filter({ hasText: "Native follow-up" }).waitFor();
  const history = async target => {
    const response = await owner.request.get(`/api/session/${target}/message`);
    assert.ok(response.ok());
    return (await response.json()).data;
  };
  for (const target of [session, other]) {
    const messages = await history(target);
    assert.equal(messages.filter(m => m.text === `[user1] ${text}`).length, target === session ? 1 : 0);
  }
  assert.equal((await owner.request.get(`/api/session/${unrelated}/message`)).status(), 404);
  await shot("05-chat");
  console.log("05: bidirectional chat, agent response and session isolation");
  await guest.locator("#specs-tab").click();
  await guest.getByText("note.md", { exact: true }).click();
  await guest.locator("#spec-text").fill("Changed by user1");
  await guest.locator("#save-spec").click();
  await guest.locator("#spec-status").filter({ hasText: "Saved." }).waitFor();
  await guest.locator("#release-spec").click();
  assert.equal(read("/home/room1/A/specs/note.md"), "Changed by user1");
  assert.equal(read("/home/room1/B/specs/note.md"), "Project B\n");
  await click("specs-tab");
  await panel.getByText("note.md", { exact: true }).click();
  await panel.locator("#spec-text").waitFor();
  assert.equal(await panel.locator("#spec-text").inputValue(), "Changed by user1");
  await click("release-spec");
  console.log("06: editing affects only project A");
  await menu("close-room");
  await panel.locator("#closed").waitFor();
  await guest.locator("#closed").waitFor();
  await menu("reopen-room");
  await guest.locator("#list-empty").waitFor();
  await invite();
  console.log("07: reopen requires a new invitation");
  await menu("delete");
  await click("cancel");
  assert.equal(await room.count(), 1);
  await menu("delete");
  await shot("08-delete");
  await click("share");
  await panel.locator("#list-empty").waitFor();
  await guest.locator("#list-empty").waitFor();
  await restart();
  await openRooms(page, "room1");
  await panel.locator("#list-empty").waitFor();
  assert.ok((await history(session)).some(m => m.text === `[user1] ${text}`));
  assert.equal(read("/home/room1/A/specs/note.md"), "Changed by user1");
  await create();
  assert.notEqual(await room.getAttribute("data-id"), id);
  assert.equal(await panel.locator("#members-tab").innerText(), "Members (1)");
  console.log("08: deletion persists, retains upstream data and permits a fresh room");
  const second = await owner.newPage();
  const another = await openRooms(second, "room1");
  await another.locator("#manage summary").click();
  await another.locator("#delete").click();
  await menu("edit");
  await panel.locator("#room-name").fill("New revision");
  await click("share");
  await panel.getByRole("heading", { name: "New revision" }).waitFor();
  await another.locator("#share").click();
  await another.locator("#form-error").filter({ hasText: "Room changed" }).waitFor();
  assert.equal(await room.count(), 1);
  const socket = "/run/openchamber-rooms/rooms.sock";
  renameSync(socket, `${socket}.offline`);
  try {
    await click("refresh");
    await panel.locator("#error").waitFor();
  } finally {
    renameSync(`${socket}.offline`, socket);
  }
  await click("refresh");
  await panel.locator("#error").waitFor({ state: "hidden" });
  assert.equal(await panel.locator("#room-title").innerText(), "New revision");
  console.log("09: stale confirmation rejected and socket access restored");
  await invite();
  await click("create");
  await panel.locator("#project").selectOption("B");
  await panel.locator("#session").selectOption(unrelated);
  await panel.locator("#room-name").fill("Sala B");
  await click("share");
  await panel.locator("#target").filter({ hasText: "B · Review B" }).waitFor();
  await click("members-tab");
  await panel.locator("#member").fill("user2");
  await click("invite");
  await panel.locator("#members").filter({ hasText: "user2" }).waitFor();
  assert.equal(await room.count(), 2);
  const memberB = await login(3103);
  const guestB = await openRooms(await memberB.newPage(), "user2");
  for (const [view, own, foreign] of [[guest, "A", "B"], [guestB, "B", "A"]]) {
    await view.locator("#refresh").click();
    await view.locator("#rooms button").click();
    assert.equal(await view.locator("#rooms button").count(), 1);
    await view.locator("#target").filter({ hasText: `Project ${own} · Review ${own}` }).waitFor();
    await view.locator("#specs-tab").click();
    await view.getByText("proyecto.md", { exact: true }).click();
    await view.locator("#spec-text").waitFor();
    assert.ok((await view.locator("#spec-text").inputValue()).startsWith(`# Proyecto ${own} ·`));
    await view.locator("#release-spec").click();
    await view.locator("#chat-tab").click();
    await view.locator("#prompt").fill("CHECK ISOLATION");
    await view.locator("#send").click();
    await view.locator('#messages [data-role="assistant"]').filter({ hasText: `${own} OK / ${foreign} BLOCKED` }).waitFor();
    assert.equal(read(`/home/room1/${own}/specs/proof.md`), `Executed ${own}\n`);
    assert.equal(read(`/home/room1/${foreign}/marker`), foreign);
    assert.ok(!(await view.locator("#messages").innerText()).includes(`${foreign} OK`));
  }
  console.log("10: separate room membership and real OpenCode read/write/execute probes in both directions");
  const [a] = await sharedProjects(member);
  const [b] = await sharedProjects(memberB);
  const readFile = (context, project) => context.request.get(`/api/fs/read?path=${project.path}/specs/proyecto.md`);
  assert.equal((await readFile(member, b)).status(), 403);
  assert.equal((await readFile(memberB, a)).status(), 403);
  await openSharedFile(member, "A", "B");
  await openSharedFile(memberB, "B", "A");
  console.log("11: native Projects and Files show each member only their assigned project");

  await room.filter({ hasText: "New revision" }).click();
  await click("add-project");
  await panel.locator("#project").selectOption("B");
  await panel.locator("#session").selectOption(secondB);
  await click("share");
  await panel.locator("#target").filter({ hasText: "Project B · Other B" }).waitFor();
  await guest.locator("#refresh").click();
  await guest.locator("#room-project").selectOption(secondB);
  await guest.locator("#target").filter({ hasText: "Project B · Other B" }).waitFor();
  await guest.locator("#prompt").fill("CHECK ISOLATION");
  await guest.locator("#send").click();
  await guest.locator('#messages [data-role="assistant"]').filter({ hasText: "B OK / A BLOCKED" }).waitFor();
  assert.equal((await guest.locator("#messages").innerText()).includes("A OK / B BLOCKED"), false);
  assert.deepEqual((await sharedProjects(member)).map(p => p.path), [a.path, b.path]);
  assert.equal((await readFile(member, b)).status(), 200);
  const sidebar = await member.newPage();
  await sidebar.goto("/");
  const nativeB = sidebar.getByText("Proyecto B · Pedidos · Rooms", { exact: true }).first();
  await nativeB.waitFor();
  await shot("12-multiple-projects");
  await click("remove-project");
  await click("share");
  await panel.locator("#target").filter({ hasText: "Project A · Review A" }).waitFor();
  assert.equal((await readFile(member, b)).status(), 403);
  assert.equal((await readFile(memberB, b)).status(), 200);
  await guest.locator("#refresh").click();
  await guest.locator("#target").filter({ hasText: "Project A · Review A" }).waitFor();
  assert.deepEqual((await sharedProjects(member)).map(p => p.path), [a.path]);
  await sidebar.reload();
  await sidebar.getByText("Proyecto A · Catálogo · Rooms", { exact: true }).first().waitFor();
  await nativeB.waitFor({ state: "hidden" });
  await sidebar.close();
  console.log("12: additional project, independent chat, immediate revocation and retained access in another room");
  await checkAccess(panel, a, readFile);
}

async function checkAccess(panel, project, readFile) {
  const applicant = await login(3104);
  const outsider = await login(3105);
  for (const context of [applicant, outsider]) {
    const { guests } = await (await context.request.get("/api/guests")).json();
    assert.equal(guests.find(g => g.id === "rooms" && g.enabled).version, "0.5.0");
    assert.deepEqual(await sharedProjects(context), []);
    assert.equal((await readFile(context, project)).status(), 403);
  }
  const response = await outsider.request.post("/api/guests/rooms/service/request", {
    data: { method: "POST", path: "/rooms", body: JSON.stringify({ v: 1, requestId: "deny", op: "me" }) },
  });
  assert.equal(JSON.parse((await response.json()).body).error.code, "FORBIDDEN");
  console.log("13: same plugin in five instances, no grants through socket access alone");
  const view = await openRooms(await applicant.newPage(), "user3");
  assert.ok(await view.locator("#users").isHidden());
  await panel.locator("#members-tab").click();
  await panel.locator("#generate").click();
  await panel.locator("#code-output").waitFor();
  const code = await panel.locator("#code-output").inputValue();
  await view.locator("#access-requests").click();
  await view.locator("#access-code").fill(code);
  await view.locator("#reason").fill("Project review");
  await view.locator("#submit-request").click();
  await view.locator("#access-content").filter({ hasText: "pending" }).waitFor();
  assert.deepEqual(await sharedProjects(applicant), []);
  await view.locator("#access-close").click();
  await panel.locator("#refresh").click();
  await panel.locator("#access-requests").filter({ hasText: "(1)" }).click();
  const pending = panel.locator("#access-content article").filter({ hasText: "Project review" });
  await pending.filter({ hasText: "user3" }).getByText("Approve", { exact: true }).click();
  await pending.filter({ hasText: "approved" }).waitFor();
  await panel.locator("#access-close").click();
  await view.locator("#refresh").click();
  await view.locator("#rooms button").click();
  await view.locator("#messages").filter({ hasText: "Native marker" }).waitFor();
  assert.equal((await readFile(applicant, project)).status(), 200);
  console.log("14: explicit account requests access, owner approves and existing shared chat is visible");
  await panel.locator("#users").click();
  const user = panel.locator("#access-content article").filter({ hasText: "user3" });
  await user.getByText("Suspend", { exact: true }).click();
  await user.getByText("Confirm removal from all rooms").click();
  await user.getByText("Reactivate").waitFor();
  assert.equal((await readFile(applicant, project)).status(), 403);
  await view.locator("#refresh").click();
  await view.locator("#identity").filter({ hasText: "Access denied" }).waitFor();
  assert.ok(await view.locator("#access-actions").isHidden());
  assert.equal(await view.locator("#messages").textContent(), "");
  await user.getByText("Reactivate").click();
  await user.getByText("Suspend", { exact: true }).waitFor();
  assert.deepEqual(await sharedProjects(applicant), []);
  await panel.locator("#access-close").click();
  await view.locator("#refresh").click();
  await view.locator("#identity").filter({ hasText: "user3" }).waitFor();
  await view.locator("#list-empty").waitFor();
  console.log("15: suspension withdraws project access; reactivation grants nothing");
  await view.locator("#access-requests").click();
  const submit = async reason => {
    await view.locator("#access-code").fill(code);
    await view.locator("#reason").fill(reason);
    await view.locator("#submit-request").click();
    const request = view.locator("#access-content article").filter({ hasText: reason });
    await request.filter({ hasText: "pending" }).waitFor();
    return request;
  };
  const withdrawn = await submit("Withdraw this request");
  await withdrawn.getByText("Cancel request").click();
  await withdrawn.filter({ hasText: "cancelled" }).waitFor();
  await submit("Second review");
  await view.locator("#access-close").click();
  await panel.locator("#refresh").click();
  await panel.locator("#access-requests").filter({ hasText: "(1)" }).click();
  const second = panel.locator("#access-content article").filter({ hasText: "Second review" });
  await second.getByText("Reject", { exact: true }).click();
  await second.filter({ hasText: "rejected" }).waitFor();
  await panel.locator("#access-close").click();
  assert.equal((await readFile(applicant, project)).status(), 403);
  await view.locator("#activity").click();
  const notice = view.locator("#access-content article").filter({ hasText: "access.rejected" });
  await notice.getByText("Mark read").click();
  await notice.locator("button").waitFor({ state: "hidden" });
  await view.locator("#access-close").click();
  console.log("16: applicant cancels, owner rejects a new request and applicant reads the notification");
  await panel.locator("#members-tab").click();
  await panel.locator("#member").fill("user3");
  await panel.locator("#invite").click();
  await panel.locator("#members").filter({ hasText: "user3" }).waitFor();
  await view.locator("#refresh").click();
  await view.locator("#rooms button").click();
  await view.locator("#members-tab").click();
  assert.equal((await readFile(applicant, project)).status(), 200);
  await view.locator("#leave").click();
  await view.locator("#list-empty").waitFor();
  assert.equal((await readFile(applicant, project)).status(), 403);
  console.log("17: fresh direct invitation restores access and leaving withdraws the last grant");
}

try {
  await run();
} catch (error) {
  for (const [i, context] of browser.contexts().entries()) {
    for (const [j, page] of context.pages().entries()) {
      await page.screenshot({ path: `${evidence}/failure-${i}-${j}.png` }).catch(() => {});
    }
  }
  console.error(error.message.replace(/\/guest-files\/[^/]+/g, "/guest-files/[redacted]"));
  process.exitCode = 1;
} finally {
  await browser.close();
}
