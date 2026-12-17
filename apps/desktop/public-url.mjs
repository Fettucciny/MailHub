// Build step (apps.yml): put the server's public address into the app. It comes from the repository secret
// MAILHUB_PUBLIC_URL, so it isn't in this public repository. Without it, the app offers the home network and a
// typed address only.
//   MAILHUB_PUBLIC_URL=https://mail.example.com node public-url.mjs
import { readFileSync, writeFileSync } from "node:fs";

const url = (process.env.MAILHUB_PUBLIC_URL || "").trim().replace(/\/+$/, "");
const html = "src/index.html";
const caps = "src-tauri/capabilities/server.json";

let page = readFileSync(html, "utf8");
if (/^https:\/\/[^/\s]+$/.test(url)) {
  page = page.replaceAll("__MAILHUB_PUBLIC_URL__", url).replaceAll("__MAILHUB_PUBLIC_HOST__", new URL(url).host);
  const c = JSON.parse(readFileSync(caps, "utf8"));
  if (!c.remote.urls.includes(url + "/*")) c.remote.urls.unshift(url + "/*");
  writeFileSync(caps, JSON.stringify(c, null, 2) + "\n");
  // updates: ask the public address first, the home network if that fails (app_updates.py on the server)
  const conf = "src-tauri/tauri.conf.json";
  const t = JSON.parse(readFileSync(conf, "utf8"));
  const ep = url + "/api/app/update/{{target}}/{{arch}}/{{current_version}}";
  if (!t.plugins.updater.endpoints.includes(ep)) t.plugins.updater.endpoints.unshift(ep);
  writeFileSync(conf, JSON.stringify(t, null, 2) + "\n");
  console.log("public address set");
} else {
  page = page.replace(/\s*<label data-public>.*<\/label>/, "")
    .replace('value="http://192.168.50.10:8793">', 'value="http://192.168.50.10:8793" checked>');
  console.log("no public address: home network only");
}
writeFileSync(html, page);
