// Build-time integration for a private Web image. Reject untested layouts before writing.
import { copyFileSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const root = process.argv[2];
const pkg = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
const versions = ["2.11.0", "2.11.1"];
if (pkg.name !== "@openchamber/web" || !versions.includes(pkg.version)) {
  throw new Error(`Expected @openchamber/web ${versions.join(" or ")}`);
}
const lib = join(root, "build/server/lib");
const changes = new Map();
function prepare(module, replacements) {
  const path = join(lib, module, "routes.js");
  let text = readFileSync(path, "utf8");
  for (const [before, after] of replacements) {
    if (text.split(before).length !== 2 || text.includes("web-projects.mjs")) {
      throw new Error(`Unexpected ${module} route layout: ${before}`);
    }
    text = text.replace(before, after);
  }
  changes.set(path, `import * as roomsWeb from '../web-projects.mjs';\n${text}`);
}
prepare("opencode", [
  ["...formatSettingsResponse(settings),", "...await roomsWeb.visible(formatSettingsResponse(settings)),"],
  ["persistSettings(req.body ?? {}, { surface, client })", "persistSettings(roomsWeb.personal(req.body ?? {}), { surface, client })"],
  ["res.json(updated);", "res.json(await roomsWeb.visible(updated));"],
]);
prepare("fs", [
  ...["list", "read", "raw", "stat", "directory-stat"].map(name => [
    `app.get('/api/fs/${name}', async`, `app.get('/api/fs/${name}', roomsWeb.file, async`,
  ]),
  ["directoryPaths.map(async (directoryPath) => {", `directoryPaths.map(async (directoryPath) => {
                const shared = await roomsWeb.directory(directoryPath);
                if (shared) return shared;`],
]);
copyFileSync(new URL("./web-projects.mjs", import.meta.url), join(lib, "web-projects.mjs"));
for (const [path, content] of changes) writeFileSync(path, content);
