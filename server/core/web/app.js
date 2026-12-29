// MailHub web GUI (also the UI of the Windows, macOS and iOS apps). No build step, no frameworks.
// Mail content is never put into innerHTML here: messages render in a sandboxed iframe served with a
// script-blocking Content-Security-Policy.

const $app = document.getElementById("app");
const S = {
  me: null, info: null, accounts: [], view: "inbox", viewName: "All inboxes", list: [], more: false,
  loading: false, sel: new Set(), current: null, search: "", acctOpen: new Set(JSON.parse(localStorage.acctOpen || "[]")), inboxesOpen: localStorage.inboxesOpen === "1",
  threads: localStorage.threads !== "0", conv: [], openRow: null, filters: {}, drafts: [], sending: new Set(),
};

// ------------------------------------------------------------------ app shells (Windows/macOS: Tauri, iOS: native)
const TAURI = window.__TAURI__;
const IOS = window.webkit?.messageHandlers?.mailhub;
const native = {
  available: !!(TAURI?.core || IOS),
  post(msg) { try { IOS.postMessage(msg); } catch { /* not in the iOS app */ } },
  notify(title, body, messageId) {
    if (IOS) return this.post({ type: "notify", title, body, message: messageId || null });
    if (TAURI?.notification) return TAURI.notification.sendNotification({ title, body });
    if ("Notification" in window && Notification.permission === "granted") {
      const n = new Notification(title, { body, icon: "/static/icon-192.png", tag: "mailhub" });
      n.onclick = () => { window.focus(); if (messageId) location.hash = "m=" + messageId; };
    }
  },
  badge(count) {
    if (IOS) this.post({ type: "badge", count });
    else if (TAURI?.core) TAURI.core.invoke("set_badge", { count }).catch(() => {});
  },
  open(url) {
    if (IOS) this.post({ type: "open", url });
    else if (TAURI?.opener) TAURI.opener.openUrl(url).catch(() => window.open(url, "_blank", "noopener"));
    else window.open(url, "_blank", "noopener");
  },
  askNotifications() {
    if (IOS) return this.post({ type: "askNotifications" });
    if (TAURI?.notification) {
      TAURI.notification.isPermissionGranted().then((ok) => ok || TAURI.notification.requestPermission()).catch(() => {});
      return;
    }
    if ("Notification" in window && Notification.permission === "default") {
      const ask = () => { Notification.requestPermission(); document.removeEventListener("click", ask); };
      document.addEventListener("click", ask);
    }
  },
  changeServer() {
    if (IOS) this.post({ type: "changeServer" });
    else if (TAURI?.core) TAURI.core.invoke("change_server").catch(fail);
  },
};

// ------------------------------------------------------------------ helpers
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "html") el.innerHTML = v; // only ever used with our own static markup (icons)
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

const ICONS = {
  inbox: '<path d="M3 13h4l2 3h6l2-3h4M5 5h14l2 8v6H3v-6z"/>',
  send: '<path d="M4 12 20 4l-6 16-3-7z"/>', sent: '<path d="M4 12 20 4l-6 16-3-7z"/>',
  drafts: '<path d="M4 20h4L19 9l-4-4L4 16z"/>', archive: '<path d="M3 5h18v4H3zM5 9v10h14V9M10 13h4"/>',
  junk: '<path d="M12 3 2 20h20zM12 10v4M12 17v.5"/>', trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>',
  folder: '<path d="M3 6h6l2 2h10v11H3z"/>', star: '<path d="m12 3 2.8 5.8 6.2.9-4.5 4.4 1 6.2L12 17.4 6.5 20.3l1-6.2L3 9.7l6.2-.9z"/>',
  unread: '<circle cx="12" cy="12" r="5"/>', search: '<circle cx="11" cy="11" r="6"/><path d="m20 20-4-4"/>',
  reply: '<path d="M10 8 4 13l6 5M4 13h10a6 6 0 0 1 6 6"/>', replyall: '<path d="M11 8 5 13l6 5M7 8l-5 5 5 5M5 13h9a6 6 0 0 1 6 6"/>',
  forward: '<path d="m14 8 6 5-6 5M20 13H10a6 6 0 0 0-6 6"/>', more: '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
  back: '<path d="M15 5 8 12l7 7"/>', menu: '<path d="M4 7h16M4 12h16M4 17h16"/>', settings: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
  clip: '<path d="m20 11-8.5 8.5a5 5 0 0 1-7-7L13 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L14 7"/>',
  check: '<path d="m5 12 5 5 9-10"/>', shield: '<path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>', move: '<path d="M3 6h6l2 2h10v11H3zM10 13h6M13 10l3 3-3 3"/>',
  logout: '<path d="M15 4h4v16h-4M10 8l-4 4 4 4M6 12h10"/>', pen: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2 6M20 5v6h-6"/>',
  filter: '<path d="M4 6h16M7 12h10M10 18h4"/>', plane: '<path d="M10 21v-2l2-1.5V14l-8 2v-2l8-5V5a1.5 1.5 0 0 1 3 0v4l6 4v2l-6-1.5v4L17 19v2l-3.5-1z"/>',
  bed: '<path d="M3 18V6M3 15h18v3M21 15v-2a3 3 0 0 0-3-3h-7v5M7 11.5a1.5 1.5 0 1 0 0-.01"/>', train: '<rect x="6" y="3" width="12" height="14" rx="3"/><path d="M6 11h12M9 21l2-4M15 21l-2-4M9.5 14h.01M14.5 14h.01"/>',
  undo: '<path d="M9 14 4 9l5-5M4 9h11a5 5 0 0 1 0 10h-3"/>',
  scale: '<path d="M12 4v16M7 20h10M5 7h14M5 7l-3 6a3 3 0 0 0 6 0zM19 7l-3 6a3 3 0 0 0 6 0z"/>',
};
const icon = (name) => h("span", { html: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] || ICONS.folder}</svg>`, style: { display: "inline-flex" } });

async function api(method, path, body) {
  const opt = { method, headers: { "X-MailHub": "1" }, credentials: "same-origin" };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  let data = null;
  try { data = await r.json(); } catch { /* not json */ }
  if (r.status === 401 && path !== "/api/login") { S.me = null; boot(); throw new Error("Signed out"); }
  if (!r.ok) throw new Error((data && data.error) || `${r.status} ${r.statusText}`);
  return data;
}

function toast(text, opts = {}) {
  const el = h("div", { class: "toast" + (opts.error ? " err" : "") }, h("span", {}, text));
  if (opts.action) el.append(h("button", { onclick: () => { el.remove(); opts.action.run(); } }, opts.action.label));
  if (opts.undo) el.append(h("button", { onclick: async () => { el.remove(); try { await opts.undo(); if (!opts.quietUndo) toast("Undone"); } catch (e) { toast(e.message, { error: true }); } } }, "Undo"));
  document.getElementById("toasts").append(el);
  setTimeout(() => el.remove(), opts.ms || (opts.undo ? 9000 : opts.error ? 7000 : 3500));
  return el;
}
const fail = (e) => toast(e.message || String(e), { error: true });

const COLORS = ["#e5484d", "#f76b15", "#ffb224", "#30a46c", "#12a594", "#0090ff", "#3e63dd", "#8e4ec6", "#d6409f", "#978365"];
function avatar(name, addr, cls = "av") {
  const key = (addr || name || "?").toLowerCase();
  let n = 0; for (const c of key) n = (n * 31 + c.charCodeAt(0)) >>> 0;
  const letter = ((name || addr || "?").replace(/["'<]/g, "").trim()[0] || "?").toUpperCase();
  return h("div", { class: cls, style: { background: COLORS[n % COLORS.length] } }, letter);
}

function fmtDate(ts, long = false) {
  if (!ts) return "";
  const d = new Date(ts * 1000), now = new Date();
  if (long) return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return "Yesterday";
  if (now - d < 6 * 86400e3) return d.toLocaleDateString(undefined, { weekday: "short" });
  if (d.getFullYear() === now.getFullYear()) return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return d.toLocaleDateString();
}
const fmtSize = (n) => n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : n > 1e3 ? Math.round(n / 1e3) + " KB" : n + " B";
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const isMobile = () => matchMedia("(max-width: 760px)").matches;

function closeMenus() { document.querySelectorAll(".menu").forEach((m) => m.remove()); }
function popup(anchor, items) {
  closeMenus();
  const r = anchor.getBoundingClientRect();
  const m = h("div", { class: "menu" });
  for (const it of items) {
    if (it === "-") { m.append(h("div", { class: "sep" })); continue; }
    m.append(h("div", { onclick: () => { closeMenus(); it.run(); } }, it.label));
  }
  document.body.append(m);
  const left = Math.min(r.left, innerWidth - m.offsetWidth - 8);
  const top = r.bottom + m.offsetHeight > innerHeight ? Math.max(8, r.top - m.offsetHeight) : r.bottom + 4;
  Object.assign(m.style, { left: left + "px", top: top + "px" });
  setTimeout(() => document.addEventListener("click", closeMenus, { once: true }), 0);
}

// ------------------------------------------------------------------ boot, setup, login
async function boot() {
  try { S.info = await (await fetch("/api/state", { credentials: "same-origin" })).json(); }
  catch { $app.replaceChildren(h("div", { class: "splash" }, "Can't reach the MailHub server")); setTimeout(boot, 5000); return; }
  S.me = S.info.user;
  if (S.info.setup_needed) return showSetup();
  if (!S.me) return showLogin();
  showMain();
}

function authForm(title, sub, fields, button, submit) {
  const err = h("div", { class: "error" });
  const inputs = {};
  const form = h("form", { onsubmit: async (e) => {
    e.preventDefault(); err.textContent = ""; btn.disabled = true;
    try { await submit(Object.fromEntries(Object.entries(inputs).map(([k, v]) => [k, v.value]))); }
    catch (ex) { err.textContent = ex.message; } finally { btn.disabled = false; }
  } },
  h("h1", {}, title), h("p", {}, sub),
  fields.map(([name, label, type]) => h("label", { class: "field" }, h("span", {}, label),
    inputs[name] = h("input", { type, name, autocomplete: name === "password" ? "current-password" : name, required: true }))),
  err);
  const btn = h("button", { class: "btn primary", type: "submit" }, button);
  form.append(btn);
  $app.replaceChildren(h("div", { class: "auth" }, form));
  form.querySelector("input").focus();
}

function showSetup() {
  if (!S.info.setup_allowed) {
    $app.replaceChildren(h("div", { class: "auth" }, h("form", {}, h("h1", {}, "MailHub isn't set up yet"),
      h("p", {}, "Open MailHub from your home network to create the first (admin) account."))));
    return;
  }
  authForm("Welcome to MailHub", "Create the first account. It will be the household admin.",
    [["display", "Your name", "text"], ["username", "Username", "text"], ["password", "Password (8+ characters)", "password"]],
    "Create account", async (v) => { await api("POST", "/api/setup", v); boot(); });
}

function showLogin() {
  authForm("MailHub", "Sign in to your household mail.", [["username", "Username", "text"], ["password", "Password", "password"]],
    "Sign in", async (v) => {
      const r = await api("POST", "/api/login", v);
      if (window.__TAURI__ && r.token) localStorage.mhToken = "1";
      boot();
    });
}

// ------------------------------------------------------------------ main layout
let $nav, $list, $listScroll, $reader, $shell, $title, $searchInput, $rail, $cal;

function showMain() {
  $searchInput = h("input", { type: "search", placeholder: "Search mail", value: S.search,
    oninput: debounce((e) => { S.search = e.target.value.trim(); loadList(); }, 300) });
  const top = h("div", { class: "topbar" },
    h("button", { class: "icon-btn mobile-only", onclick: () => setMobile("m-nav"), title: "Folders" }, icon("menu")),
    h("div", { class: "brand desktop-only" }, h("img", { src: "/static/icon.svg", alt: "" }), "MailHub"),
    h("div", { class: "search" }, icon("search"), $searchInput,
      h("button", { class: "icon-btn filter-btn", title: "Search by sender, date, account or attachment", onclick: () => filterBox() }, icon("filter"))),
    h("div", { class: "spacer desktop-only" }),
    h("button", { class: "icon-btn mobile-only", onclick: () => compose({}), title: "New message" }, icon("pen")),
  );
  $nav = h("div", { class: "nav" });
  $title = h("h2", {});
  $listScroll = h("div", { class: "list-scroll", onscroll: onListScroll });
  $list = h("div", { class: "list" }, h("div", { class: "list-head" }, $title,
    h("button", { class: "icon-btn", title: "Mark all read", onclick: markAllRead }, icon("check")),
    h("button", { class: "icon-btn", title: "Refresh", onclick: () => { loadFolders(); loadList(); } }, icon("refresh"))), $listScroll);
  $reader = h("div", { class: "reader" }, h("div", { class: "reader-empty" }, "Select a message"));
  const railBtn = (app, ic, label, onclick) => h("button", { class: "rail-btn", "data-app": app, title: label, onclick }, icon(ic), h("span", {}, label));
  $rail = h("div", { class: "rail" },
    railBtn("mail", "inbox", "Mail", () => setApp("mail")),
    railBtn("calendar", "calendar", "Calendar", () => setApp("calendar")),
    railBtn("screening", "shield", "Screening", () => setApp("screening")),
    h("div", { class: "spacer" }),
    railBtn("settings", "settings", "Settings", () => settings()));
  $cal = h("div", { class: "cal" });
  $rail.querySelector('[data-app="screening"]').append(h("span", { class: "rail-badge", style: { display: "none" } }));
  $shell = h("div", { class: "shell" }, top, $rail, $nav, $list, $reader, $cal, buildScreening());
  $app.replaceChildren($shell);
  setApp(["calendar", "screening"].includes(S.app) ? S.app : "mail");
  loadScreening();
  clearInterval(S.scrTimer); S.scrTimer = setInterval(() => { if (document.visibilityState === "visible") loadScreening(); }, 5 * 60e3);
  loadFolders();
  loadList();
  connectEvents();
  askNotifications();
  openFromHash();
}

// Deep links: #m=<id> opens a message (used by notifications), #settings[=tab], #compose
function openFromHash() {
  const hsh = location.hash.slice(1);
  if (!hsh) return;
  history.replaceState(null, "", location.pathname);
  const [k, v] = hsh.split("=");
  if (k === "m" && +v) { setApp("mail"); S.sel = new Set([+v]); openMessage(+v, true); }
  else if (k === "draft" && +v) (S.accounts.length ? Promise.resolve() : loadFolders()).then(() => compose({ draft: +v }));
  else if (k === "trips") { CAL.mode = "trips"; setApp("calendar"); }
  else if (k === "calendar") setApp("calendar");
  else if (k === "screening") setApp("screening");
  else if (k === "settings") settings(v || "accounts");
  else if (k === "compose") (S.accounts.length ? Promise.resolve() : loadFolders()).then(() => compose({}));
}
window.addEventListener("hashchange", () => { if (S.me && $shell) openFromHash(); });

function setMobile(mode) {
  $shell.classList.remove("m-nav", "m-read");
  if (mode) $shell.classList.add(mode);
}

// ------------------------------------------------------------------ folders
async function loadFolders() {
  try { S.accounts = await api("GET", "/api/folders"); } catch (e) { return fail(e); }
  if (S.scheduled === undefined) { S.scheduled = []; loadScheduled(); loadDrafts(); }
  renderNav();
}

const VIEWS = [["inbox", "All inboxes", "inbox"], ["unread", "Unread", "unread"], ["flagged", "Flagged", "star"], ["junk", "All junk", "junk"]];

function renderNav() {
  const totalUnread = S.accounts.flatMap((a) => a.folders).filter((f) => f.special === "inbox").reduce((n, f) => n + f.unread, 0);
  const items = [h("button", { class: "btn primary compose desktop-only", onclick: () => compose({}) }, "New message")];
  const inboxes = S.accounts.map((a) => [a, a.folders.find((f) => f.special === "inbox")]).filter(([, f]) => f);
  for (const [id, name, ic] of VIEWS) {
    const el = navItem(ic, name, id === "inbox" ? totalUnread : 0, S.view === id, () => openView(id, name), id === "junk");
    items.push(el);
    if (id === "inbox" && inboxes.length > 1) {
      // a drop-down of each account's inbox under All inboxes (as on the iPhone); open while one of them is shown
      const open = S.inboxesOpen;
      el.append(chevron(open, () => { S.inboxesOpen = !open; localStorage.inboxesOpen = S.inboxesOpen ? "1" : "0"; renderNav(); }));
      const sub = h("div", { class: "nav-drop" + (open ? " open" : "") });
      for (const [a, inbox] of inboxes) {
        const row = navItem("inbox", a.email, inbox.unread, String(S.view) === String(inbox.id), () => openView(inbox.id, `Inbox · ${a.email}`));
        row.classList.add("nav-sub");
        row.title = `Inbox · ${a.email}`;
        sub.append(row);
      }
      items.push(sub);
    }
  }
  if (S.drafts.length) items.push(navItem("drafts", "Drafts", S.drafts.length, S.view === "drafts", () => openView("drafts", "Drafts"), true));
  const waiting = (S.scheduled || []).filter((x) => ["waiting", "sending", "failed"].includes(x.status)).length;
  if (waiting) items.push(navItem("send", "Scheduled", waiting, false, () => showScheduled(), true));
  if (!S.accounts.length) {
    items.push(h("div", { class: "help", style: { padding: "12px" } }, "No mail accounts yet. ",
      h("a", { href: "#", onclick: (e) => { e.preventDefault(); settings("accounts"); } }, "Add one")));
  }
  if (S.accounts.length) items.push(h("div", { class: "nav-section" }, "Accounts"));
  for (const a of S.accounts) {
    // each account's folders drop down from it (closed until opened; remembered)
    const open = S.acctOpen.has(a.id);
    const acctUnread = a.folders.filter((f) => f.special === "inbox").reduce((n, f) => n + f.unread, 0);
    const toggle = () => {
      open ? S.acctOpen.delete(a.id) : S.acctOpen.add(a.id);
      localStorage.acctOpen = JSON.stringify([...S.acctOpen]); renderNav();
    };
    const box = h("div", { class: "nav-acct" + (open ? "" : " collapsed") },
      h("div", { class: "nav-acct-head", title: `${a.label} · ${a.status}`, onclick: toggle },
        h("span", { class: "dot status-" + a.status }), h("span", { class: "em" }, a.email),
        !open && acctUnread ? h("span", { class: "count" }, acctUnread) : null, chevron(open)));
    if (a.error && a.status !== "ok") box.append(h("div", { class: "acct-error", onclick: () => settings("accounts") }, a.error));
    const fl = h("div", { class: "nav-folders" });
    for (const f of a.folders) {
      const depth = f.delim ? f.path.split(f.delim).length - 1 - (f.path.startsWith("[Gmail]") ? 1 : 0) : 0;
      const special = f.special === "noselect" ? null : f.special;
      const el = navItem(special || "folder", f.special === "inbox" ? "Inbox" : f.name, f.unread, String(S.view) === String(f.id),
        f.special === "noselect" ? null : () => openView(f.id, `${f.special === "inbox" ? "Inbox" : f.name} · ${a.email}`),
        f.special === "junk" || f.special === "trash" || f.special === "sent" || f.special === "drafts");
      el.style.paddingLeft = 10 + depth * 14 + "px";
      if (f.special === "noselect") el.classList.add("noselect");
      fl.append(el);
    }
    box.append(fl);
    items.push(box);
  }
  $nav.replaceChildren(...items);
  document.title = totalUnread ? `(${totalUnread}) MailHub` : "MailHub";
  if (totalUnread !== S.lastBadge) { S.lastBadge = totalUnread; native.badge(totalUnread); }
}

function chevron(open, onclick) {
  const el = h("span", { class: "chev" + (open ? " open" : ""), html: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 6 6 6-6 6"/></svg>' });
  if (onclick) { el.title = open ? "Hide" : "Show each inbox"; el.addEventListener("click", (e) => { e.stopPropagation(); onclick(); }); }
  return el;
}

function navItem(ic, name, count, active, onclick, quiet) {
  return h("div", { class: "nav-item" + (active ? " active" : ""), onclick }, icon(ic), h("span", { class: "name" }, name),
    count ? h("span", { class: "count" + (quiet ? " junk" : "") }, count) : null);
}

function openView(id, name) {
  S.view = id; S.viewName = name; clearSearch();
  renderNav(); loadList(); setMobile(null);
}

// ------------------------------------------------------------------ message list
async function loadList(append = false) {
  if (S.loading && append) return;
  S.loading = true;
  const keep = append ? null : $listScroll.scrollTop;
  try {
    let r;
    if (searching()) {
      const f = S.filters, p = new URLSearchParams({ q: S.search });
      for (const k of ["from", "after", "before", "account"]) if (f[k]) p.set(k, f[k]);
      if (f.attachment) p.set("attachment", "1");
      r = await api("GET", `/api/search?${p}`);
      $title.textContent = S.search ? `Search: ${S.search}` : "Search";
    } else if (S.view === "drafts") {
      await loadDrafts();
      $title.textContent = "Drafts"; S.list = []; S.more = false; renderDrafts();
      return;
    } else {
      let url = `/api/messages?folder=${S.view}&limit=60${S.threads ? "&threads=1" : ""}`;
      const last = S.list[S.list.length - 1];
      if (append && last) url += `&before_date=${last.date}&before_id=${last.id}`;
      r = await api("GET", url);
      $title.textContent = S.viewName;
    }
    S.list = append ? S.list.concat(r.messages) : r.messages;
    S.more = r.more;
    followRow();
    renderList();
    if (keep != null) $listScroll.scrollTop = keep;
  } catch (e) { fail(e); } finally { S.loading = false; }
}

function onListScroll() {
  if (S.more && !S.loading && $listScroll.scrollTop + $listScroll.clientHeight > $listScroll.scrollHeight - 400) loadList(true);
}

function renderList() {
  if (!S.list.length) {
    $listScroll.replaceChildren(filterChips(), h("div", { class: "list-empty" }, searching() ? "No matches" : "Nothing here"));
    return;
  }
  const frag = S.list.map((m) => {
    const note = m.spam_note || "";
    const badge = note.startsWith("rescue") ? h("span", { class: "badge", title: note }, "Rescued from junk")
      : note.startsWith("junk") ? h("span", { class: "badge junk", title: note }, "Moved to junk")
      : note.startsWith("suggest-rescue") ? h("span", { class: "badge", title: note }, "Probably not spam") : null;
    const sentView = /sent|drafts/.test(folderOf(m.folder_id)?.special || "");
    const talk = m.thread && m.thread.count > 1 && m.thread;
    const who = talk ? talk.people.map((p) => talk.people.length > 1 && !p.includes(",") ? p.split(" ")[0] : p).join(", ") : sentView ? "To: " + (m.to.map((t) => t.name || t.email).join(", ") || "(no recipient)") : (m.from_name || m.from || "(unknown)");
    return h("div", {
      class: "msg" + (m.seen ? "" : " unread") + (S.sel.has(m.id) ? " sel" : ""), "data-id": m.id,
      onclick: (e) => clickMessage(e, m), oncontextmenu: (e) => { e.preventDefault(); clickMessage({}, m, true); messageMenu(e.target, m); },
    }, avatar(sentView ? m.to[0]?.name : m.from_name, sentView ? m.to[0]?.email : m.from),
    h("div", { class: "from" }, who, talk ? h("span", { class: "talk", title: `${talk.count} messages` }, talk.count) : null), h("div", { class: "date" }, fmtDate(m.date),
      h("span", { class: "marks" }, m.has_att ? icon("clip") : null, m.flagged ? h("span", { class: "flag-on" }, icon("star")) : null)),
    h("div", { class: "subj" }, badge, m.subject || "(no subject)"), h("div", { class: "snip" }, m.snippet));
  });
  if (S.more) frag.push(h("div", { class: "list-more" }, "Loading more…"));
  $listScroll.replaceChildren(filterChips(), ...frag);
}

// ---- search by sender, date, account, attachment
const searching = () => !!(S.search || Object.values(S.filters).some(Boolean));
function clearSearch() { S.search = ""; S.filters = {}; $searchInput.value = ""; markFilter(); }
function markFilter() { $shell?.querySelector(".filter-btn")?.classList.toggle("on", Object.values(S.filters).some(Boolean)); }

function filterChips() {
  const f = S.filters, day = (d) => new Date(d + "T00:00").toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  const names = { from: (v) => `From ${v}`, after: (v) => `Since ${day(v)}`, before: (v) => `Before ${day(v)}`, account: (v) => accountOf(+v)?.email || "", attachment: () => "With attachment" };
  const on = Object.keys(names).filter((k) => f[k]);
  return h("div", { class: "filter-chips", style: { display: on.length ? "" : "none" } }, on.map((k) => h("span", { class: "chip" }, names[k](f[k]),
    h("button", { title: "Remove", onclick: () => { delete S.filters[k]; markFilter(); loadList(); } }, "×"))));
}

function filterBox() {
  const old = document.querySelector(".filter-box");
  if (old) { old.remove(); return; }
  const f = S.filters;
  const from = h("input", { type: "text", value: f.from || "", placeholder: "Name or address" });
  const after = h("input", { type: "date", value: f.after || "" }), before = h("input", { type: "date", value: f.before || "" });
  const account = h("select", {}, h("option", { value: "" }, "All accounts"), S.accounts.map((a) => h("option", { value: a.id }, a.email)));
  account.value = f.account || "";
  const att = h("input", { type: "checkbox", checked: !!f.attachment });
  const go = () => {
    S.filters = { from: from.value.trim(), after: after.value, before: before.value, account: account.value, attachment: att.checked };
    S.search = $searchInput.value.trim(); box.remove(); markFilter(); if (S.app !== "mail") setApp("mail"); loadList();
  };
  const row = (label, el) => h("label", { class: "field" }, h("span", {}, label), el);
  const box = h("div", { class: "filter-box", onkeydown: (e) => { if (e.key === "Enter") go(); if (e.key === "Escape") box.remove(); } },
    row("From", from), h("div", { class: "two" }, row("Since", after), row("Before", before)), row("Account", account),
    h("label", { class: "check" }, att, "Has an attachment"),
    h("div", { class: "foot" }, h("button", { class: "btn", onclick: () => { box.remove(); clearSearch(); loadList(); } }, "Clear"), h("button", { class: "btn primary", onclick: go }, "Search")));
  $shell.querySelector(".search").append(box);
  from.focus();
}

// ---- drafts: mail being written, kept on the server (every device sees them)
async function loadDrafts() {
  try { S.drafts = (await api("GET", "/api/drafts")).drafts; } catch { return; }
  renderNav();
}

function renderDrafts() {
  if (S.view !== "drafts" || searching()) return;
  $listScroll.replaceChildren(...(S.drafts.length ? S.drafts.map((d) => h("div", { class: "msg", onclick: () => compose({ draft: d.id }) },
    h("div", { class: "av draft" }, icon("pen")), h("div", { class: "from" }, d.to ? "To: " + d.to : "(no recipient yet)"),
    h("div", { class: "date" }, fmtDate(d.updated), h("span", { class: "marks" }, d.files ? icon("clip") : null),
      h("button", { class: "icon-btn draft-del", title: "Delete this draft", onclick: (e) => { e.stopPropagation(); if (confirm("Delete this draft?")) api("DELETE", `/api/drafts/${d.id}`).then(loadList).catch(fail); } }, icon("trash"))),
    h("div", { class: "subj" }, d.subject || "(no subject)"),
    h("div", { class: "snip" + (d.error ? " bad" : "") }, d.error ? `Not sent: ${d.error}` : d.snippet))) : [h("div", { class: "list-empty" }, "No drafts")]));
}

function folderOf(fid) {
  for (const a of S.accounts) for (const f of a.folders) if (f.id === fid) return f;
  return null;
}
function accountOf(aid) { return S.accounts.find((a) => a.id === aid); }

let lastClicked = null;
function clickMessage(e, m, keepSel) {
  if (e.shiftKey && lastClicked != null) {
    const ids = S.list.map((x) => x.id);
    const [a, b] = [ids.indexOf(lastClicked), ids.indexOf(m.id)].sort((x, y) => x - y);
    ids.slice(a, b + 1).forEach((id) => S.sel.add(id));
    renderList(); return;
  }
  if (e.ctrlKey || e.metaKey) {
    S.sel.has(m.id) ? S.sel.delete(m.id) : S.sel.add(m.id);
    lastClicked = m.id; renderList(); return;
  }
  if (keepSel && S.sel.has(m.id)) return;
  S.sel = new Set([m.id]); lastClicked = m.id;
  renderList();
  openMessage(m.id, !keepSel);
}

function selectedIds() { return S.sel.size ? [...S.sel] : S.current ? [S.current.id] : []; }

// ------------------------------------------------------------------ reader
let readTimer, convSeq = 0;

// what an action on a row covers: a conversation's mails in this view, or just the newest one for flag and unread
function covered(action, ids) {
  if (["unread", "flag"].includes(action)) return ids;
  return [...new Set(ids.flatMap((id) => S.list.find((m) => m.id === id)?.thread?.ids || [id]))];
}

// After a refresh a conversation's row may stand for a newer mail: the selection and the open mail follow it
function followRow() {
  const rowOf = (id) => S.list.some((m) => m.id === id) ? id : S.list.find((m) => m.thread?.ids.includes(id))?.id ?? id;
  S.sel = new Set([...S.sel].map(rowOf));
  const now = S.openRow == null ? null : rowOf(S.openRow);
  if (now !== S.openRow) { S.openRow = now; refreshConv(); }
}

async function refreshConv() {
  if (!S.current || !S.threads) return;
  const id = S.current.id, my = ++convSeq;
  let r;
  try { r = await api("GET", `/api/messages/${id}/thread`); } catch { return; }
  if (my !== convSeq || S.current?.id !== id) return;
  S.conv = r.messages; drawConv();
}

// The other mails of the conversation, folded, above and below the open one
function drawConv() {
  const oldBox = $reader.querySelector(".conv.old"), newBox = $reader.querySelector(".conv.new");
  if (!oldBox || !newBox) return;
  const at = S.conv.findIndex((x) => x.id === S.current?.id);
  const row = (x) => h("div", { class: "conv-row" + (x.seen ? "" : " unread"), onclick: () => openInConv(x.id) }, avatar(x.from_name, x.from, "av sm"),
    h("b", {}, x.folder_special === "sent" ? "Me" : x.from_name || x.from), h("span", { class: "snip" }, x.snippet || x.subject), x.has_att ? icon("clip") : null, h("span", { class: "date" }, fmtDate(x.date)));
  const older = at < 0 ? [] : S.conv.slice(0, at), newer = at < 0 ? [] : S.conv.slice(at + 1);
  const some = older.length > 4 && !S.convAll;
  oldBox.replaceChildren(...(some ? [h("div", { class: "conv-row more", onclick: () => { S.convAll = true; drawConv(); } }, `${older.length - 2} earlier messages`)] : []), ...(some ? older.slice(-2) : older).map(row));
  newBox.replaceChildren(...newer.map(row));
}

async function openInConv(id) {
  const row = S.openRow;
  let m;
  try { m = await api("GET", `/api/messages/${id}`); } catch (e) { return fail(e); }
  if (S.openRow !== row) return;
  S.current = m;
  renderReader(m);
  if (!m.seen) { S.conv.forEach((x) => { if (x.id === id) x.seen = true; }); act("read", [id], { quiet: true, single: true }); }
}
// clicked: read at once, however soon the next one is opened. Otherwise (arrow keys, the next mail after an archive,
// a right-click) only after a moment, so passing over a mail doesn't mark it.
async function openMessage(id, clicked) {
  clearTimeout(readTimer);
  const markNow = clicked && S.list.some((x) => x.id === id && !x.seen);
  S.openRow = id; S.convAll = false;
  // asked before the mails are marked read, so the ones that were new still show it
  const talk = S.threads ? api("GET", `/api/messages/${id}/thread`).catch(() => null) : null;
  if (markNow) act("read", [id], { quiet: true });
  setMobile("m-read");
  $reader.replaceChildren(h("div", { class: "reader-empty" }, "Loading…"));
  let m, conv;
  try { [m, conv] = await Promise.all([api("GET", `/api/messages/${id}`), talk]); } catch (e) { if (S.openRow === id) $reader.replaceChildren(h("div", { class: "reader-empty" }, e.message)); return; }
  if (clicked && !m.seen && !markNow) act("read", [id], { quiet: true });
  if (clicked) m.seen = true;
  if (S.openRow !== id && !S.list.find((x) => x.id === S.openRow)?.thread?.ids.includes(id) || !S.sel.has(S.openRow)) return;
  S.conv = conv?.messages || [];
  S.current = m;
  renderReader(m);
  if (!m.seen || !clicked && S.list.some((x) => x.id === S.openRow && !x.seen)) readTimer = setTimeout(() => act("read", [S.openRow], { quiet: true }), 800);
}

function renderReader(m) {
  const isJunk = m.folder_special === "junk";
  const bar = h("div", { class: "reader-bar" },
    h("button", { class: "icon-btn mobile-only", onclick: () => setMobile(null) }, icon("back")),
    h("button", { class: "icon-btn", title: "Reply (R)", onclick: () => compose({ mode: "reply", msg: m }) }, icon("reply"), h("span", { class: "desktop-only" }, "Reply")),
    h("button", { class: "icon-btn", title: "Reply all", onclick: () => compose({ mode: "replyall", msg: m }) }, icon("replyall")),
    h("button", { class: "icon-btn", title: "Forward", onclick: () => compose({ mode: "forward", msg: m }) }, icon("forward")),
    h("button", { class: "icon-btn", title: "Archive (E)", onclick: () => act("archive") }, icon("archive")),
    h("button", { class: "icon-btn", title: "Delete (Del)", onclick: () => act("delete") }, icon("trash")),
    isJunk ? h("button", { class: "icon-btn", title: "Not spam", onclick: () => act("notspam") }, icon("shield"), "Not spam")
      : h("button", { class: "icon-btn", title: "Spam", onclick: () => act("spam") }, icon("junk")),
    h("button", { class: "icon-btn", title: "Move", onclick: (e) => moveMenu(e.currentTarget, m) }, icon("move")),
    h("button", { class: "icon-btn", title: "Add an event to your calendar", onclick: () => eventDialog({ title: m.subject || "", notes: `From the mail "${m.subject || ""}" (${m.from_name || m.from || ""})` }) }, icon("calendar")),
    h("button", { class: "icon-btn", title: "Add to calendar", onclick: (e) => addToCalendar(e.currentTarget, m) }, icon("calendar")),
    h("button", { class: "icon-btn", title: "More", onclick: (e) => messageMenu(e.currentTarget, m) }, icon("more")));
  const to = (m.to || []).map((a) => a.name ? `${a.name} <${a.email}>` : a.email).join(", ");
  const cc = (m.cc || []).map((a) => a.name ? `${a.name} <${a.email}>` : a.email).join(", ");
  const head = h("div", { class: "reader-head" },
    h("div", { class: "reader-from" }, avatar(m.from_name, m.from),
      h("div", { class: "who" }, h("b", {}, m.from_name || m.from), m.from_name ? h("span", { class: "addr" }, m.from) : null,
        h("div", { class: "meta" }, "To: ", to || "—", cc ? ` · Cc: ${cc}` : ""),
        h("div", { class: "meta" }, `${m.folder_name} · ${m.account_email}`, m.unsubscribe ? [" · ", unsubscribeLink(m)] : null)),
      h("div", { class: "when" }, fmtDate(m.date, true))));
  const parts = [bar, h("div", { class: "reader-subj" }, h("h1", {}, m.subject || "(no subject)")), h("div", { class: "conv old" }), head];
  for (const c of m.event_changes || []) parts.push(changeNote(c));
  if (m.has_invite) { const box = h("div", {}); parts.push(box); inviteCard(m, box); }
  if (m.spam_note && !m.spam_note.startsWith("suggest")) parts.push(h("div", { class: "spam-note" }, "MailHub spam filter: ", m.spam_note.replace(/^\w+: /, (s) => s.startsWith("rescue") ? "rescued from junk because " : s.startsWith("returned") ? "" : "moved to junk because ")));
  const frame = mailFrame(m.id);
  if (m.suspicious) {
    const btn = h("button", { class: "btn", onclick: () => {
      if (!confirm("Enable the links in this message? Only do this if you're sure it's genuine.")) return;
      frame.src = `/api/messages/${m.id}/body?links=1`; btn.remove(); } }, "Enable links");
    parts.push(h("div", { class: "risk-note" }, h("b", {}, "Careful: this message looks like phishing or a scam."),
      h("ul", {}, (m.risk_reasons || []).map((r) => h("li", {}, r))),
      h("div", {}, "Its links are disabled and MailHub's assistant won't read it. Don't open attachments or reply with personal details unless you're sure. "),
      h("div", { style: { display: "flex", gap: "8px", marginTop: "6px" } }, btn,
        h("button", { class: "btn", onclick: () => act("spam") }, icon("junk"), " Move to junk"))));
  }
  if (m.attachments.length) {
    parts.push(h("div", { class: "atts" }, m.attachments.map((a) => h("a", { class: "att", href: `/api/messages/${m.id}/att/${a.index}?download=1`, download: a.name, title: a.name,
      onclick: (e) => { if (m.suspicious && !confirm(`${a.name} comes from a suspicious message. Download it anyway?`)) e.preventDefault(); } },
      icon("clip"), h("span", { class: "n" }, a.name), h("span", { class: "s" }, fmtSize(a.size))))));
  }
  parts.push(h("div", { class: "frame-wrap" }, frame), h("div", { class: "conv new" }));
  $reader.replaceChildren(...parts);
  drawConv();
  $reader.scrollTop = 0;
}

// Leaving a mailing list, the way its mail says to
function unsubscribeLink(m) {
  const u = m.unsubscribe;
  if (u.done) return h("span", {}, `Unsubscribed ${new Date(u.done * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" })}`);
  const a = h("a", { href: "#", class: "unsub", onclick: async (e) => {
    e.preventDefault();
    const who = m.from_name || m.from;
    if (u.how === "link") {
      if (confirm(`Unsubscribe from ${who}? This list only has a web page for it: ${new URL(u.url).hostname}`)) native.available ? native.open(u.url) : window.open(u.url, "_blank", "noopener");
      return;
    }
    if (!confirm(`Unsubscribe from ${who}? MailHub asks the list to take ${m.account_email} off.`)) return;
    a.replaceWith(wait);
    try { await api("POST", `/api/messages/${m.id}/unsubscribe`); wait.textContent = "Unsubscribed"; toast(`Unsubscribed from ${who}. It can take the list a few days.`); }
    catch (err) { wait.replaceWith(a); fail(err); }
  } }, "Unsubscribe"), wait = h("span", {}, "Unsubscribing…");
  return a;
}

// A later mail moved or cancelled an event: what changed, with Undo
function changeNote(c) {
  const box = h("div", { class: "event-note" }, icon("calendar"), h("div", { class: "grow" }, h("b", {}, c.title), h("div", {}, (c.cancelled ? "Cancelled, taken out of your calendar. It was " : "Changed in your calendar: ") + c.change)),
    h("button", { class: "btn", onclick: async () => { try { await api("POST", `/api/calendar/events/${c.id}/revert`); box.remove(); toast("The event is as it was before"); } catch (e) { fail(e); } } }, "Undo"));
  return box;
}

// An invitation: when, what else is on then, and an answer to the organizer
async function inviteCard(m, box) {
  let v;
  try { v = (await api("GET", `/api/messages/${m.id}/invite`)).invite; } catch { return; }
  if (!v || !box.isConnected) return;
  const draw = (busy) => {
    const t = (x) => new Date(x * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
    const answer = async (a) => {
      draw(a);
      try {
        const r = await api("POST", `/api/messages/${m.id}/invite`, { answer: a });
        v.answer = a;
        toast(r.note || (r.as_file ? `Told ${v.organizer_name || v.organizer} by mail. This account can't answer automatically, so they may have to note it themselves.`
          : { accepted: "Accepted", tentative: "Answered: maybe", declined: "Declined, taken out of your calendar" }[a]), { ms: r.note || r.as_file ? 8000 : 0, error: !!r.note });
      } catch (e) { fail(e); }
      draw();
    };
    const clash = v.clashes == null ? null : v.clashes.length
      ? h("div", { class: "clash" }, "You already have ", v.clashes.map((c, i) => [i ? ", " : "", h("b", {}, c.title), ` ${t(c.start)}–${t(c.end)}`]))
      : v.past || v.all_day ? null : h("div", { class: "free" }, v.repeats ? "You're free at the first one" : "You're free then");
    box.replaceChildren(h("div", { class: "invite" }, icon("calendar"), h("div", { class: "grow" }, h("b", {}, v.title),
      h("div", {}, fmtWhen(v) + (v.all_day ? "" : `–${t(v.end)}`) + (v.repeats ? " · repeats" : "") + (v.location ? ` · ${v.location}` : "")),
      h("div", { class: "sub" }, `From ${v.organizer_name || v.organizer}`), clash,
      v.past ? h("div", { class: "sub" }, "This meeting is over.") : h("div", { class: "answers" }, [["accepted", "Accept"], ["tentative", "Maybe"], ["declined", "Decline"]].map(([a, l]) =>
        h("button", { class: "btn" + (v.answer === a ? " on" : ""), disabled: !!busy, onclick: () => answer(a) }, busy === a ? "Sending…" : v.answer === a ? "✓ " + l : l))))));
  };
  draw();
}

function mailFrame(id) {
  const frame = h("iframe", { class: "mail-frame", sandbox: "allow-same-origin allow-popups allow-popups-to-escape-sandbox",
    referrerpolicy: "no-referrer", src: `/api/messages/${id}/body`, title: "Message" });
  frame.addEventListener("load", () => fitFrame(frame));
  return frame;
}

function fitFrame(frame) {
  try {
    const doc = frame.contentDocument;
    if (!doc) return;
    if (!doc.querySelector("meta[name=color-scheme]")) doc.documentElement.style.colorScheme = "light";
    doc.documentElement.style.overflowY = "hidden";
    // Measure with the frame collapsed: mail whose height follows the frame's (height:100%, 100vh) would otherwise
    // grow with every fit, and the ResizeObserver would keep growing it forever.
    let busy = false;
    const fit = () => {
      if (busy) return;
      busy = true;
      const box = frame.closest(".modal-body") || $reader, keep = box.scrollTop;
      frame.style.height = "200px";
      const want = Math.max(200, doc.documentElement.scrollHeight, doc.body?.scrollHeight || 0);
      frame.style.height = want + "px";
      box.scrollTop = keep;
      requestAnimationFrame(() => { busy = false; });
    };
    fit();
    doc.querySelectorAll("img").forEach((img) => img.addEventListener("load", fit));
    new ResizeObserver(fit).observe(doc.body || doc.documentElement);
    // links open outside (base target=_blank is in the document; also intercept for the desktop app)
    doc.addEventListener("click", (e) => {
      const a = e.target.closest && e.target.closest("a[href]");
      if (!a) return;
      const url = a.href;
      if (/^mailto:/i.test(url)) { e.preventDefault(); compose({ to: decodeURIComponent(url.slice(7).split("?")[0]) }); }
      else if (native.available && /^https?:/i.test(url)) { e.preventDefault(); native.open(url); }
    });
  } catch { /* cross-origin: shouldn't happen */ }
}

function moveMenu(anchor, m) {
  const a = accountOf(m.account_id);
  if (!a) return;
  popup(anchor, a.folders.filter((f) => f.special !== "noselect" && f.id !== m.folder_id)
    .map((f) => ({ label: f.path, run: () => act("move", null, { folder_id: f.id, label: `Moved to ${f.name}` }) })));
}

function messageMenu(anchor, m) {
  popup(anchor, [
    { label: m.seen ? "Mark as unread" : "Mark as read", run: () => act(m.seen ? "unread" : "read") },
    { label: m.flagged ? "Remove flag" : "Flag", run: () => act(m.flagged ? "unflag" : "flag") },
    "-",
    { label: "Move to…", run: () => moveMenu(anchor, m) },
    ...(S.conv.length > 1 && S.current?.id === m.id ? [{ label: "Delete only this message", run: () => act("delete", [m.id], { single: true }) }] : []),
    { label: "Delete permanently", run: () => { if (confirm("Delete permanently? This can't be undone.")) act("delete", null, { permanently: true }); } },
    "-",
    { label: "Download original (.eml)", run: () => { location.href = `/api/messages/${m.id}/raw`; } },
  ]);
}

// ------------------------------------------------------------------ actions
const ACT_LABEL = { archive: "Archived", delete: "Deleted", spam: "Moved to junk", notspam: "Moved to inbox", move: "Moved" };

async function act(action, ids, opts = {}) {
  const rows = ids || selectedIds();
  if (!rows.length) return;
  const { single, ...sent } = opts;
  ids = single ? rows : covered(action, rows);
  if (action === "unread") clearTimeout(readTimer);
  const removes = ["archive", "delete", "spam", "notspam", "move"].includes(action);
  const prev = S.list.slice();
  if (removes) {
    const idx = S.list.findIndex((m) => ids.includes(m.id));
    if (single) { // one mail of a conversation: the row stays, for the others
      try {
        const r = await api("POST", "/api/actions", { action, ids, ...sent });
        toast(ACT_LABEL[action], r.undo ? { undo: async () => { await api("POST", "/api/undo", { token: r.undo }); loadList(); refreshConv(); } } : {});
        const next = S.conv.filter((x) => !ids.includes(x.id)).pop();
        S.conv = S.conv.filter((x) => !ids.includes(x.id));
        if (next) await openInConv(next.id);
        loadFolders(); loadList();
      } catch (e) { fail(e); }
      return;
    }
    S.list = S.list.filter((m) => !ids.includes(m.id));
    S.sel.clear();
    renderList();
    const next = S.list[Math.min(idx, S.list.length - 1)];
    if (next && !isMobile() && S.current && (ids.includes(S.current.id) || rows.includes(S.openRow))) { S.sel.add(next.id); renderList(); openMessage(next.id); }
    else { S.current = null; S.openRow = null; S.conv = []; $reader.replaceChildren(h("div", { class: "reader-empty" }, "Select a message")); setMobile(null); }
  } else {
    for (const m of S.list) if (ids.includes(m.id) && !(single && m.thread?.count > 1)) {
      if (action === "read") m.seen = true; if (action === "unread") m.seen = false;
      if (action === "flag") m.flagged = true; if (action === "unflag") m.flagged = false;
    }
    if (S.current && ids.includes(S.current.id)) {
      if (action === "read" || action === "unread") S.current.seen = action === "read";
      if (action === "flag" || action === "unflag") S.current.flagged = action === "flag";
    }
    renderList();
  }
  try {
    const r = await api("POST", "/api/actions", { action, ids, ...sent });
    if (r.undo) toast(opts.label || `${ACT_LABEL[action] || "Done"}${rows.length > 1 ? ` (${rows.length})` : ""}`,
      { undo: async () => { await api("POST", "/api/undo", { token: r.undo }); loadList(); loadFolders(); } });
    else if (!opts.quiet && removes) toast(ACT_LABEL[action] || "Done");
    loadFolders();
  } catch (e) { S.list = prev; renderList(); fail(e); if (!removes) refreshSoon(); }
}

async function markAllRead() {
  const ids = S.list.filter((m) => !m.seen).map((m) => m.id);
  if (ids.length) act("read", ids);
}

// ------------------------------------------------------------------ compose
// HTML from mail or a signature -> nodes that can't run or restyle the app (the template never runs scripts)
function inertNodes(html) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html || "";
  tpl.content.querySelectorAll("script, style, link, base, meta, title, iframe, frame, object, embed, form, input, button, textarea, select").forEach((n) => n.remove());
  tpl.content.querySelectorAll("*").forEach((n) => [...n.attributes].forEach((at) => { if (/^on/i.test(at.name) || /^\s*javascript:/i.test(at.value)) n.removeAttribute(at.name); }));
  return tpl.content;
}

const hasFiles = (e) => !!e.dataTransfer?.types.includes("Files");
// a file dropped outside a message being written must not replace the app with the file
for (const t of ["dragover", "drop"]) window.addEventListener(t, (e) => { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "none"; } });

async function compose({ mode, msg, to, draft }) {
  if (!S.accounts.length) { toast("Add a mail account first"); settings("accounts"); return; }
  let q = null, d = null;
  if (draft) {
    try { d = await api("GET", `/api/drafts/${draft}`); } catch (e) { loadDrafts(); return fail(e); }
    mode = d.mode === "new" ? undefined : d.mode;
    msg = d.source_id ? { id: d.source_id } : null;
    // the original may be gone since: the draft has its text, only a forward's attachments come from it
    if (mode === "forward" && msg) q = await api("GET", `/api/messages/${msg.id}/quote`).catch(() => null);
    if (mode === "forward" && !q && d.include_attachments) toast("The forwarded mail is gone, so its attachments can't be sent", { error: true });
  } else if (msg) { try { q = await api("GET", `/api/messages/${msg.id}/quote`); } catch (e) { return fail(e); } }
  const fromSel = h("select", {}, S.accounts.map((a) => h("option", { value: a.id }, `${a.name} <${a.email}>`)));
  if (d) { if (S.accounts.some((a) => a.id === d.account_id)) fromSel.value = d.account_id; }
  else if (q) fromSel.value = q.account_id;
  else if (S.current) fromSel.value = S.current.account_id;
  const fmt = (lst) => lst.map((a) => a.name ? `${a.name} <${a.email}>` : a.email).join(", ");
  const toIn = h("input", { type: "text", value: d ? d.to : to || (q && mode !== "forward" ? fmt(q.reply_to) : "") });
  const ccIn = h("input", { type: "text", value: d ? d.cc : q && mode === "replyall" ? fmt(q.reply_all_cc) : "" });
  const bccIn = h("input", { type: "text", value: d ? d.bcc : "" });
  [toIn, ccIn, bccIn].forEach(addressSuggest);
  const pre = { reply: "Re: ", replyall: "Re: ", forward: "Fwd: " }[mode] || "";
  const subj = d ? d.subject : q ? (new RegExp("^" + pre.trim().replace(":", "\\s*:"), "i").test(q.subject) ? q.subject : pre + q.subject) : "";
  const subjIn = h("input", { type: "text", value: subj });
  const editor = h("div", { class: "editor", contenteditable: "true" });
  // the From account's signature, below a blank line; it follows the From choice until the user edits it
  let sigBox = h("div", { class: "mh-signature" });
  let sigShown = "";
  const setSig = () => {
    if (sigBox.innerHTML !== sigShown && (sigShown || sigBox.innerHTML)) return; // the user changed it: leave it alone
    const sig = S.accounts.find((a) => a.id === +fromSel.value)?.signature || "";
    sigBox.replaceChildren(...(sig ? [h("br"), inertNodes(sig)] : []));
    sigShown = sigBox.innerHTML;
  };
  setSig();
  fromSel.addEventListener("change", setSig);
  if (d) {
    editor.append(inertNodes(d.html));
    const kept = editor.querySelector(".mh-signature");
    if (kept) { if (kept.innerHTML !== sigShown) sigShown = "edited"; sigBox = kept; }
    else sigShown = "edited"; // the signature was taken out: From doesn't bring it back
  } else editor.append(h("br"), sigBox);
  let quoted = null;
  if (d) {
    if (d.quote) { quoted = h("div", { class: "quoted", contenteditable: "true" }); quoted.append(inertNodes(d.quote)); }
  } else if (q) {
    // quoted original: rendered in a sandboxed frame-less container with scripts already stripped server side.
    quoted = h("div", { class: "quoted", contenteditable: "true" });
    // <style>/<link>/<base> would restyle or redirect the whole app page, so the quote keeps inline styles only
    quoted.append(inertNodes(mode === "forward" ? q.forward_html : q.reply_html));
  }
  const chainBox = msg && mode !== "forward" ? emailChain(msg.id) : null;
  const files = d ? d.files.map((f) => ({ ...f, fid: f.id })) : []; // File objects, or a draft's files still on the server
  const chips = h("div", { class: "chips" });
  const fwdAtts = mode === "forward" && q?.attachments?.length;
  let includeFwd = !!fwdAtts && (!d || d.include_attachments);
  // more than the From account's provider takes: say so now, not after Send (the server checks it too)
  const tooBig = h("div", { class: "too-big", style: { display: "none" } });
  const overLimit = () => {
    const a = S.accounts.find((x) => x.id === +fromSel.value);
    const size = files.reduce((n, f) => n + f.size, 0) + (fwdAtts && includeFwd ? q.attachments.reduce((n, x) => n + (x.size || 0), 0) : 0);
    return a?.attach_limit && size > a.attach_limit ? { size, limit: a.attach_limit, who: a.attach_limit_of || "MailHub" } : null;
  };
  let busy = false; // being sent
  const checkSize = () => {
    const o = overLimit();
    tooBig.style.display = o ? "" : "none";
    tooBig.textContent = o ? `Too big for ${o.who}: ${(o.size / 1e6).toFixed(1)} MB attached, and the limit is ${o.limit / 1e6} MB. Remove something${S.accounts.some((x) => x.attach_limit >= o.size) ? " or send from another account" : ""}.` : "";
    sendBtn.disabled = laterBtn.disabled = busy || !!o;
    return !o;
  };
  fromSel.addEventListener("change", checkSize);
  const renderChips = () => {
    chips.replaceChildren(
      ...(fwdAtts && includeFwd ? q.attachments.map((a) => h("span", { class: "chip" }, a.name, h("button", { onclick: () => { includeFwd = false; renderChips(); changed(); } }, "×"))) : []),
      ...files.map((f, i) => h("span", { class: "chip" }, `${f.name} (${fmtSize(f.size)})`, h("button", { onclick: () => { files.splice(i, 1); renderChips(); changed(); } }, "×"))));
    checkSize();
  };
  // from the Attach button, a drop or a paste; the server takes about 40 MB in one message
  const addFiles = (list) => {
    for (const f of list) {
      if (files.reduce((n, x) => n + x.size, f.size) > 40e6) { toast(`${f.name} is too big: attachments can be 40 MB in all`, { error: true }); continue; }
      files.push(f);
    }
    renderChips(); changed();
    if (list.length) chips.scrollIntoView({ block: "nearest" });
  };
  const fileIn = h("input", { type: "file", multiple: true, style: { display: "none" }, onchange: () => { addFiles([...fileIn.files]); fileIn.value = ""; } });
  const err = h("div", { class: "error" });
  const saved = h("span", { class: "help saved" });
  const showCc = ccIn.value;
  const ccRow = h("div", { class: "crow", style: { display: showCc ? "" : "none" } }, h("span", {}, "Cc"), ccIn);
  const bccRow = h("div", { class: "crow", style: { display: bccIn.value ? "" : "none" } }, h("span", {}, "Bcc"), bccIn);
  const cmd = (c, v) => () => { editor.focus(); document.execCommand(c, false, v); };
  const availBox = h("div", { class: "avail-box", style: { display: "none" } });
  const showAvail = () => {
    const people = [toIn.value, ccIn.value].join(",");
    availBox.replaceChildren(availability({ emails: people, start: new Date(), days: 5 }));
  };
  const toggleAvail = () => {
    const on = availBox.style.display === "none";
    availBox.style.display = on ? "" : "none";
    if (on) showAvail();
  };
  [toIn, ccIn].forEach((el) => el.addEventListener("change", () => { if (availBox.style.display !== "none") showAvail(); }));
  const sendBtn = h("button", { class: "btn primary", onclick: () => send() }, "Send");
  const laterBtn = h("button", { class: "btn", onclick: () => sendLaterMenu() }, "Send later…");
  renderChips();
  const overlay = h("div", { class: "overlay" }, h("div", { class: "modal" },
    h("div", { class: "modal-head" }, h("h3", {}, { reply: "Reply", replyall: "Reply all", forward: "Forward" }[mode] || "New message"),
      h("button", { class: "icon-btn", onclick: () => keep(), title: "Close (kept in Drafts)" }, icon("close"))),
    h("div", { class: "modal-body" },
      h("div", { class: "crow" }, h("span", {}, "From"), fromSel),
      h("div", { class: "crow" }, h("span", {}, "To"), toIn,
        h("button", { class: "icon-btn", title: "When are they free? (from Outlook on your PC)", onclick: () => toggleAvail() }, icon("calendar"), "Availability"),
        h("button", { class: "icon-btn", onclick: () => { ccRow.style.display = ""; bccRow.style.display = ""; } }, "Cc/Bcc")),
      ccRow, bccRow, availBox,
      h("div", { class: "crow" }, h("span", {}, "Subject"), subjIn),
      h("div", { class: "toolbar" },
        h("button", { class: "icon-btn", onclick: cmd("bold"), title: "Bold" }, h("b", {}, "B")),
        h("button", { class: "icon-btn", onclick: cmd("italic"), title: "Italic" }, h("i", {}, "I")),
        h("button", { class: "icon-btn", onclick: cmd("underline"), title: "Underline" }, h("u", {}, "U")),
        h("button", { class: "icon-btn", onclick: cmd("insertUnorderedList"), title: "List" }, "• List"),
        h("button", { class: "icon-btn", onclick: () => { const u = prompt("Link address"); if (u) cmd("createLink", u)(); }, title: "Link" }, "Link"),
        h("button", { class: "icon-btn", onclick: () => fileIn.click(), title: "Attach" }, icon("clip"), "Attach"), fileIn),
      chips, tooBig, editor, chainBox, quoted),
    h("div", { class: "modal-foot" }, err, saved, h("div", { class: "spacer" }),
      h("button", { class: "btn", onclick: () => discard() }, "Discard"), laterBtn, sendBtn)));
  if (d?.error) err.textContent = `Not sent: ${d.error}`;
  document.body.append(overlay);
  (toIn.value ? editor : toIn).focus();
  // files dropped anywhere on the window attach to this message (capture: before the editor inserts them itself)
  const dropping = (on) => overlay.classList.toggle("dropping", on);
  overlay.addEventListener("dragover", (e) => { if (hasFiles(e)) { e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = "copy"; dropping(true); } }, true);
  overlay.addEventListener("dragleave", (e) => { if (!overlay.contains(e.relatedTarget)) dropping(false); });
  overlay.addEventListener("drop", (e) => {
    dropping(false);
    if (!hasFiles(e)) return;
    e.preventDefault(); e.stopPropagation();
    const items = [...e.dataTransfer.items].filter((i) => i.kind === "file");
    const dropped = items.filter((i) => !i.webkitGetAsEntry?.()?.isDirectory).map((i) => i.getAsFile()).filter(Boolean);
    if (dropped.length < items.length) toast("Folders can't be attached; zip them first", { error: true });
    addFiles(dropped);
  }, true);
  // pasted files attach too; copied text from Office also carries a picture of itself, so text wins
  overlay.addEventListener("paste", (e) => {
    const cb = e.clipboardData;
    if (!cb?.files.length || cb.types.includes("text/plain")) return;
    e.preventDefault(); e.stopPropagation(); addFiles([...cb.files]);
  }, true);
  overlay.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) send(); if (e.key === "Escape") keep(); });

  // ---- the draft: saved a moment after each change, one save at a time
  const content = () => ({ account_id: +fromSel.value, to: toIn.value, cc: ccIn.value, bcc: bccIn.value, subject: subjIn.value, html: editor.innerHTML,
    quote: quoted ? quoted.innerHTML : "", mode: mode || "new", source_id: msg?.id || null, include_attachments: includeFwd });
  const mark = () => JSON.stringify([content(), files.map((f) => [f.name, f.size])]);
  let draftId = d?.id || null, rev = d?.rev || null, last = mark(), chain = Promise.resolve(), timer, over = false;
  const onServer = new Set(files.map((f) => f.fid));
  function changed() { clearTimeout(timer); if (!over) timer = setTimeout(save, 1200); }
  function save() {
    clearTimeout(timer);
    chain = chain.then(async () => {
      const now = mark();
      if (over || now === last) return;
      try {
        const r = await api("POST", "/api/drafts", { ...content(), id: draftId, rev }).catch(async (e) => {
          if (!draftId || !/another device|not found/.test(e.message)) throw e;
          // changed (or deleted) somewhere else meanwhile: nothing is overwritten, this copy becomes a draft of its own
          for (const f of files) { if (f.fid && !(f instanceof File)) f.data = await fileData(f); f.fid = null; }
          onServer.clear();
          toast("This draft was also changed on another device, so both are kept");
          return api("POST", "/api/drafts", { ...content(), id: null });
        });
        draftId = r.id; rev = r.rev;
        for (const fid of [...onServer]) if (!files.some((f) => f.fid === fid)) { await api("DELETE", `/api/drafts/${draftId}/files/${fid}`); onServer.delete(fid); }
        for (const f of files) if (!f.fid) { f.fid = (await api("POST", `/api/drafts/${draftId}/files`, { name: f.name, type: f.type, data: await fileData(f) })).id; onServer.add(f.fid); }
        last = now; saved.textContent = "Saved in Drafts";
      } catch (e) { saved.textContent = "Not saved yet"; if (!over) timer = setTimeout(save, 10000); }
    });
    return chain;
  }
  // base64 of an attachment: a file picked here, or one kept with the draft
  async function fileData(f) {
    if (f.data) return f.data;
    let blob = f;
    if (!(f instanceof File)) {
      const r = await fetch(`/api/drafts/${draftId}/files/${f.fid}`, { credentials: "same-origin" });
      if (!r.ok) throw new Error(`Couldn't read ${f.name} from the draft`);
      blob = await r.blob();
    }
    return new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result.split(",")[1] || ""); r.onerror = rej; r.readAsDataURL(blob); });
  }
  overlay.addEventListener("input", changed);
  overlay.addEventListener("change", changed);
  const onHide = () => { if (document.visibilityState === "hidden") save(); };
  document.addEventListener("visibilitychange", onHide);
  function close() { over = true; clearTimeout(timer); document.removeEventListener("visibilitychange", onHide); overlay.remove(); }
  async function keep() { // the X and Escape: nothing typed is ever lost
    if (busy) return;
    const now = mark();
    await save();
    if (now !== last) { err.textContent = "Couldn't save this draft. Check the connection, or press Discard."; return; }
    const had = draftId;
    close();
    if (had) { toast("Saved in Drafts"); if (S.view === "drafts") loadList(); else loadDrafts(); }
  }
  async function discard() {
    if (busy || (draftId || mark() !== last) && !confirm("Discard this message?")) return;
    close();
    await chain;
    if (draftId) api("DELETE", `/api/drafts/${draftId}`).then(() => { if (S.view === "drafts") loadList(); }).catch(() => {});
  }
  // Send later: 8:00 on the first recipient's next business day in their time zone, or a time of your own
  async function sendLaterMenu() {
    document.querySelector(".later-menu")?.remove();
    const rcpt = toIn.value || ccIn.value;
    if (!rcpt.trim()) { err.textContent = "Add a recipient first"; return; }
    let sug = null;
    try { sug = await api("GET", `/api/send/suggest?to=${encodeURIComponent(rcpt)}&tz=${-new Date().getTimezoneOffset()}`); } catch (e) { return fail(e); }
    const at = new Date(sug.send_at * 1000);
    const theirs = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZone: offsetZone(sug.offset_min) }).format(at);
    const mine = at.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" });
    const basis = sug.basis === "theirs"
      ? `${sug.who}'s time zone (UTC${fmtOffset(sug.offset_min)}, from their mail of ${new Date(sug.seen * 1000).toLocaleDateString()})`
      : `your time zone (no recent mail from ${sug.who || "them"} to tell theirs)`;
    const pick = h("input", { type: "datetime-local" });
    const menu = h("div", { class: "later-menu" },
      h("button", { class: "later-opt", onclick: () => { menu.remove(); send(sug.send_at); } },
        h("b", {}, `Next business day, 8:00 AM their time`),
        h("div", { class: "sub" }, `${theirs} there · ${mine} here`), h("div", { class: "sub" }, `Based on ${basis}`)),
      h("div", { class: "later-pick" }, h("span", {}, "Or at"), pick,
        h("button", { class: "btn", onclick: () => {
          const t = pick.value ? new Date(pick.value).getTime() / 1000 : 0;
          if (!t || t < Date.now() / 1000 + 60) { toast("Pick a time at least a minute from now", { error: true }); return; }
          menu.remove(); send(t);
        } }, "Schedule")));
    laterBtn.after(menu);
  }
  async function send(sendAt) {
    err.textContent = "";
    if (busy || !checkSize()) return; // Ctrl+Enter gets here too
    busy = true;
    sendBtn.disabled = true; laterBtn.disabled = true; sendBtn.textContent = sendAt ? "Scheduling…" : "Sending…";
    try {
      clearTimeout(timer);
      await chain;
      const atts = await Promise.all(files.map(async (f) => ({ name: f.name, type: f.type || "application/octet-stream", data: await fileData(f) })));
      const html = editor.innerHTML + (quoted ? "<br>" + quoted.innerHTML : "");
      const r = await api("POST", "/api/send", {
        account_id: +fromSel.value, to: toIn.value, cc: ccIn.value, bcc: bccIn.value, subject: subjIn.value, html,
        reply_to_id: msg && (mode === "reply" || mode === "replyall") ? msg.id : null,
        forward_of: mode === "forward" && q ? msg.id : null, include_attachments: includeFwd, attachments: atts,
        send_at: sendAt || null, undo_s: sendAt ? null : 10, draft: { ...content(), id: draftId },
      });
      close();
      if (sendAt) { toast(`Scheduled for ${new Date(sendAt * 1000).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}`); loadScheduled(); }
      else if (r.undo) {
        S.sending.add(r.undo);
        toast("Sending…", { ms: r.wait * 1000, quietUndo: true, undo: async () => {
          const u = await api("POST", `/api/send/${r.undo}/undo`); S.sending.delete(r.undo); compose({ draft: u.draft });
        } });
      } else toast("Sent");
    } catch (e) { err.textContent = e.message; sendBtn.textContent = "Send"; busy = false; checkSize(); }
  }
}

// The conversation's other mails, newest first, to read while answering (the answered one is quoted below the text).
// Never part of what is sent.
function emailChain(id) {
  const list = h("div", { class: "conv" });
  const row = (x) => {
    let frame = null;
    const el = h("div", { class: "conv-row", onclick: () => { if (frame) { frame.remove(); frame = null; } else el.after(frame = mailFrame(x.id)); } }, avatar(x.from_name, x.from, "av sm"),
      h("b", {}, x.folder_special === "sent" ? "Me" : x.from_name || x.from), h("span", { class: "snip" }, x.snippet || x.subject), h("span", { class: "date" }, fmtDate(x.date)));
    return el;
  };
  const show = async () => {
    localStorage.composeChain = tick.checked ? "1" : "0";
    list.replaceChildren();
    if (!tick.checked) return;
    let rows;
    try { rows = (await api("GET", `/api/messages/${id}/thread`)).messages.filter((x) => x.id !== id).reverse().map(row); }
    catch (e) { rows = [h("div", { class: "help" }, `Couldn't load the email chain: ${e.message}`)]; }
    if (!tick.checked) return;
    list.replaceChildren(...(rows.length ? rows : [h("div", { class: "help" }, "No other emails in this chain.")]));
  };
  const tick = h("input", { type: "checkbox", checked: localStorage.composeChain === "1", onchange: show });
  show();
  return h("div", {}, h("label", { class: "quoted-toggle" }, tick, " Show the whole email chain (only you see it)"), list);
}

// To/Cc/Bcc: suggestions from your own mail for the name or address being typed (after the last comma)
function addressSuggest(input) {
  input.setAttribute("autocomplete", "off");
  let box = null, items = [], pick = 0, seq = 0;
  const close = () => { box?.remove(); box = null; items = []; };
  const token = () => { const v = input.value.slice(0, input.selectionStart ?? input.value.length); const i = v.lastIndexOf(","); return v.slice(i + 1).trim(); };
  const choose = (p) => {
    const caret = input.selectionStart ?? input.value.length;
    const before = input.value.slice(0, caret), after = input.value.slice(caret);
    const i = before.lastIndexOf(",");
    const text = p.name ? `${p.name.replace(/[",<>]/g, "")} <${p.email}>` : p.email;
    const head = i < 0 ? "" : before.slice(0, i + 1) + " ";
    input.value = head + text + ", " + after.replace(/^[^,]*,?\s*/, "");
    const at = (head + text + ", ").length; input.setSelectionRange(at, at);
    close(); input.focus();
    input.dispatchEvent(new Event("change")); // e.g. the availability grid follows the recipients
  };
  const draw = () => {
    if (!items.length) return close();
    if (!box) { box = h("div", { class: "addr-suggest" }); input.parentElement.append(box); }
    box.style.left = input.offsetLeft + "px"; box.style.top = input.offsetTop + input.offsetHeight + 2 + "px"; box.style.width = input.offsetWidth + "px";
    box.replaceChildren(...items.map((p, i) => h("div", { class: "addr-opt" + (i === pick ? " on" : ""), onmousedown: (e) => { e.preventDefault(); choose(p); } },
      avatar(p.name, p.email, "av sm"), h("div", { class: "grow" }, h("div", {}, p.name || p.email, p.dir ? h("span", { class: "dir-tag", title: "From the directory in Outlook on your PC" }, "directory") : null),
        h("div", { class: "sub" }, [p.name ? p.email : null, p.info].filter(Boolean).join(" · "))))));
  };
  input.addEventListener("input", debounce(async () => {
    const t = token();
    if (t.length < 2 || t.includes("<")) return close();
    const my = ++seq;
    let mine = [], dir = [];
    const merge = () => {
      if (my !== seq) return;
      const seen = new Set(mine.map((p) => p.email));
      items = [...mine, ...dir.filter((p) => !seen.has(p.email)).map((p) => ({ ...p, dir: true }))].slice(0, 10);
      pick = Math.min(pick, Math.max(0, items.length - 1)); draw();
    };
    // your own mail answers at once; the directory (Outlook on your PC, through DeskWidget) a moment later
    api("GET", `/api/contacts?q=${encodeURIComponent(t)}`).then((r) => { mine = r.people; merge(); }).catch(() => {});
    if (t.length >= 3) api("GET", `/api/directory?q=${encodeURIComponent(t)}`).then((r) => { dir = r.people || []; merge(); }).catch(() => {});
  }, 150));
  input.addEventListener("keydown", (e) => {
    if (!box) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); pick = (pick + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length; draw(); }
    else if (e.key === "Enter" || e.key === "Tab") { if (items[pick]) { e.preventDefault(); e.stopPropagation(); choose(items[pick]); } }
    else if (e.key === "Escape") { e.stopPropagation(); close(); }
  });
  input.addEventListener("blur", () => setTimeout(close, 150));
}

// ------------------------------------------------------------------ availability (Exchange free/busy, from Outlook on your PC)
const AVAIL_HOURS = [8, 18];
const FB_CLASS = { 0: "free", 1: "tent", 2: "busy", 3: "away", 4: "else" };
function availability({ emails, start, days = 5, mark = null, onPick = null }) {
  const box = h("div", { class: "avail" }, h("div", { class: "help" }, "Asking Outlook…"));
  const own = S.accounts.map((a) => a.email.toLowerCase());
  const people = [...new Set(String(emails).split(",").map((x) => (x.match(/<([^>]+)>/) || [, x])[1].trim().toLowerCase()).filter((x) => x.includes("@")))];
  if (!people.length) { box.replaceChildren(h("div", { class: "help" }, "Add people to see when they're free.")); return box; }
  const ask = [...new Set([...people, ...own])];
  // business days from `start`
  const dayList = [];
  for (let d = new Date(start); dayList.length < days; d = addDays(d, 1)) if (d.getDay() % 6) dayList.push(startOfDay(d));
  const span = Math.ceil((dayList[dayList.length - 1] - dayList[0]) / 864e5) + 1;
  api("GET", `/api/freebusy?emails=${encodeURIComponent(ask.join(","))}&start=${Math.floor(+dayList[0] / 1000)}&days=${span}`).then((r) => {
    const rows = [];
    const slotAt = (p, t) => p.slots ? p.slots[Math.floor((t - r.start) / (r.minutes * 60))] : undefined;
    const cell = (p, t) => h("div", { class: "fb " + (FB_CLASS[slotAt(p, t)] || "none"),
      title: new Date(t * 1000).toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" }),
      onclick: onPick ? () => onPick(t) : null });
    const dayCells = (p) => dayList.map((d) => {
      const cells = [];
      for (let hr = AVAIL_HOURS[0]; hr < AVAIL_HOURS[1]; hr += 0.5) {
        const t = +d / 1000 + hr * 3600;
        const c = cell(p, t);
        if (mark && t < mark[1] && t + 1800 > mark[0]) c.classList.add("mark");
        cells.push(c);
      }
      return h("div", { class: "fb-day" }, cells);
    });
    rows.push(h("div", { class: "fb-row head" }, h("div", { class: "fb-name" }),
      dayList.map((d) => h("div", { class: "fb-day label" }, d.toLocaleDateString(undefined, { weekday: "short", day: "numeric" }),
        h("span", { class: "help" }, ` ${AVAIL_HOURS[0]}–${AVAIL_HOURS[1] > 12 ? AVAIL_HOURS[1] - 12 : AVAIL_HOURS[1]}`)))));
    for (const email of [...people, ...own.filter((o) => !people.includes(o))]) {
      const p = r.people[email] || { error: "no answer" };
      const mine = own.includes(email) && !people.includes(email);
      if (mine && p.error) continue; // your accounts Outlook can't see (Gmail and such): leave them out
      rows.push(h("div", { class: "fb-row" + (mine ? " me" : "") }, h("div", { class: "fb-name", title: email }, mine ? `You (${email})` : email),
        p.error ? h("div", { class: "help fb-err" }, p.error) : dayCells(p)));
    }
    box.replaceChildren(...rows, h("div", { class: "fb-legend help" },
      h("span", { class: "fb busy" }), "busy ", h("span", { class: "fb tent" }), "tentative ", h("span", { class: "fb away" }), "away",
      onPick ? " · click a time to move the event there" : ""));
  }).catch((e) => box.replaceChildren(h("div", { class: "help" }, e.message)));
  return box;
}

const fmtOffset = (m) => `${m < 0 ? "-" : "+"}${String(Math.floor(Math.abs(m) / 60)).padStart(2, "0")}:${String(Math.abs(m) % 60).padStart(2, "0")}`;
// Intl accepts whole-hour "Etc/GMT±h" zones (sign reversed); other offsets fall back to the browser's zone
const offsetZone = (m) => (m % 60 === 0 && Math.abs(m) <= 14 * 60) ? (m === 0 ? "Etc/GMT" : `Etc/GMT${m > 0 ? "-" : "+"}${Math.abs(m) / 60}`) : undefined;

// ------------------------------------------------------------------ send later: the list
async function loadScheduled() {
  try { S.scheduled = (await api("GET", "/api/scheduled")).scheduled; } catch { S.scheduled = []; }
  renderNav();
}

async function showScheduled() {
  const body = h("div", { class: "modal-body" });
  const overlay = h("div", { class: "overlay", onclick: (e) => { if (e.target === overlay) overlay.remove(); } }, h("div", { class: "modal" },
    h("div", { class: "modal-head" }, h("h3", {}, "Scheduled mail"), h("button", { class: "icon-btn", onclick: () => overlay.remove() }, icon("close"))), body));
  const draw = async () => {
    await loadScheduled();
    const list = S.scheduled || [];
    const label = { waiting: "Sends", sending: "Sending now", sent: "Sent", failed: "Failed" };
    body.replaceChildren(list.length ? h("div", { class: "rows" }, list.map((x) => h("div", {},
      h("div", { class: "grow" }, h("div", {}, x.subject || "(no subject)"),
        h("div", { class: "sub" }, `To ${x.rcpt} · ${label[x.status] || x.status} ${x.status === "sent" ? new Date(x.sent * 1000).toLocaleString() : new Date(x.send_at * 1000).toLocaleString()}${x.error ? ` · ${x.error}` : ""}`)),
      ["waiting", "failed"].includes(x.status) ? h("button", { class: "btn", onclick: () => api("POST", `/api/scheduled/${x.id}/send`).then(draw).catch(fail) }, "Send now") : null,
      ["waiting", "failed"].includes(x.status) ? h("button", { class: "btn danger", onclick: () => api("POST", `/api/scheduled/${x.id}/cancel`).then(() => { toast("Cancelled"); draw(); }).catch(fail) }, "Cancel") : null,
    ))) : h("p", { class: "help" }, "Nothing scheduled."));
  };
  document.body.append(overlay);
  draw();
}

// ------------------------------------------------------------------ settings
async function settings(tab = "accounts") {
  const body = h("div", { class: "modal-body" });
  const tabs = [["accounts", "Mail accounts"], ["spam", "Spam filter"], ["calendar", "Calendar"], ["profile", "Profile"]];
  if (S.me.is_admin) tabs.push(["household", "Household"], ["server", "Server"]);
  const tabBar = h("div", { class: "tabs" });
  const overlay = h("div", { class: "overlay", onclick: (e) => { if (e.target === overlay) close(); } }, h("div", { class: "modal" },
    h("div", { class: "modal-head" }, h("h3", {}, "Settings"), h("button", { class: "icon-btn", onclick: () => close() }, icon("close"))),
    tabBar, body,
    h("div", { class: "modal-foot" }, h("span", { class: "help" }, `Signed in as ${S.me.display} (${S.me.username})`), h("div", { class: "spacer" }),
      native.available ? h("button", { class: "btn", onclick: () => native.changeServer() }, "Change server") : null,
      h("button", { class: "btn", onclick: async () => { await api("POST", "/api/logout"); location.reload(); } }, icon("logout"), " Sign out"))));
  document.body.append(overlay);
  const close = () => { overlay.remove(); loadFolders(); };
  const show = (t) => {
    tabBar.replaceChildren(...tabs.map(([id, name]) => h("div", { class: "tab" + (id === t ? " active" : ""), onclick: () => show(id) }, name)));
    body.replaceChildren(h("div", { class: "help" }, "Loading…"));
    ({ accounts: tabAccounts, spam: tabSpam, calendar: tabCalendar, profile: tabProfile, household: tabHousehold, server: tabServer })[t](body, () => show(t));
  };
  show(tab);
}

async function tabAccounts(body, reload) {
  const list = await api("GET", "/api/accounts");
  const rows = h("div", { class: "rows" }, list.map((a) => h("div", {},
    h("span", { class: "dot status-" + a.status, style: { width: "10px", height: "10px", borderRadius: "50%", display: "inline-block" } }),
    h("div", { class: "grow" }, h("div", {}, a.email), h("div", { class: "sub" }, `${a.label} · ${a.status}${a.error ? " · " + a.error : ""}`)),
    a.kind === "microsoft" ? h("button", { class: "btn", onclick: () => addMicrosoft(body, a.preset, reload) }, "Sign in again")
      : a.kind === "thunderbird" ? null
      : h("button", { class: "btn", onclick: () => changeSecret(a, reload) }, "Password"),
    h("button", { class: "btn", onclick: () => editSignature(body, a, reload) }, a.signature ? "Signature ✓" : "Signature"),
    h("button", { class: "btn danger", onclick: async () => {
      if (!confirm(`Remove ${a.email} from MailHub? Mail stays on the provider's server.`)) return;
      try { await api("DELETE", `/api/accounts/${a.id}`); reload(); } catch (e) { fail(e); }
    } }, "Remove"))));
  const presets = h("div", { class: "presets" }, Object.entries(S.info.presets).map(([id, p]) =>
    h("button", { class: "preset", onclick: () => p.kind === "microsoft" ? addMicrosoft(body, id, reload)
      : p.kind === "thunderbird" ? addThunderbird(body, p, reload) : addImap(body, id, p, reload) },
      h("b", {}, p.label), h("div", { class: "sub help" }, p.kind === "microsoft" ? "Microsoft sign-in"
        : p.kind === "thunderbird" ? "Illinois and other accounts that block MailHub" : p.secret_label))));
  body.replaceChildren(list.length ? rows : h("p", { class: "help" }, "No accounts yet."), h("h4", {}, "Add an account"), presets);
}

function addImap(body, id, p, reload) {
  const f = {};
  const err = h("div", { class: "error" });
  const custom = id === "custom";
  const btn = h("button", { class: "btn primary", type: "submit" }, "Add account");
  const form = h("form", { onsubmit: async (e) => {
    e.preventDefault(); err.textContent = ""; btn.disabled = true; btn.textContent = "Checking sign-in…";
    try {
      const v = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.value]));
      await api("POST", "/api/accounts", { preset: id, ...v });
      toast("Account added. Mail is syncing."); reload(); loadFolders();
    } catch (ex) { err.textContent = ex.message; btn.disabled = false; btn.textContent = "Add account"; }
  } }, h("h4", {}, `Add ${p.label}`),
  p.help ? h("p", { class: "help" }, p.help, " ", p.help_url ? h("a", { href: p.help_url, target: "_blank", rel: "noopener" }, "Open") : null) : null,
  h("label", { class: "field" }, h("span", {}, "Email address"), f.email = h("input", { type: "email", required: true })),
  h("label", { class: "field" }, h("span", {}, "Your name (shown to recipients)"), f.name = h("input", { type: "text", value: S.me.display })),
  h("label", { class: "field" }, h("span", {}, p.secret_label || "Password"), f.secret = h("input", { type: "password", required: true, autocomplete: "off" })),
  custom ? [
    h("label", { class: "field" }, h("span", {}, "IMAP server"), f.imap_host = h("input", { type: "text", required: true })),
    h("label", { class: "field" }, h("span", {}, "IMAP port (SSL)"), f.imap_port = h("input", { type: "text", value: "993" })),
    h("label", { class: "field" }, h("span", {}, "SMTP server"), f.smtp_host = h("input", { type: "text", required: true })),
    h("label", { class: "field" }, h("span", {}, "SMTP port"), f.smtp_port = h("input", { type: "text", value: "465" })),
    h("label", { class: "field" }, h("span", {}, "SMTP security"), f.smtp_tls = h("select", {}, h("option", { value: "ssl" }, "SSL/TLS (465)"), h("option", { value: "starttls" }, "STARTTLS (587)"))),
    h("label", { class: "field" }, h("span", {}, "User name (if not the address)"), f.username = h("input", { type: "text" })),
  ] : null,
  err, h("div", { style: { display: "flex", gap: "8px" } }, btn, h("button", { class: "btn", type: "button", onclick: reload }, "Cancel")));
  body.replaceChildren(form);
  f.email.focus();
}

async function addMicrosoft(body, preset, reload) {
  body.replaceChildren(h("p", { class: "help" }, "Contacting Microsoft…"));
  let r;
  try { r = await api("POST", "/api/accounts/microsoft", { preset }); }
  catch (e) { body.replaceChildren(h("p", { class: "error" }, e.message), h("button", { class: "btn", onclick: reload }, "Back")); return; }
  const status = h("p", { class: "help" }, "Waiting for you to finish signing in…");
  body.replaceChildren(h("h4", {}, `Sign in with Microsoft (${S.info.presets[preset].label})`),
    h("p", {}, "1. Open ", h("a", { href: r.verification_uri, target: "_blank", rel: "noopener" }, r.verification_uri), " (on any device)."),
    h("p", {}, "2. Enter this code, then sign in to the mail account:"), h("div", { class: "code-box" }, r.user_code),
    status, h("button", { class: "btn", onclick: () => { stop = true; reload(); } }, "Cancel"));
  if (native.available) native.open(r.verification_uri);
  let stop = false;
  while (!stop) {
    await new Promise((res) => setTimeout(res, 3000));
    if (!document.body.contains(status)) return;
    let s;
    try { s = await api("GET", `/api/accounts/microsoft/${r.flow}`); } catch (e) { status.textContent = e.message; return; }
    if (s.state === "done") { toast("Account added. Mail is syncing."); reload(); loadFolders(); return; }
    if (s.state === "error") { status.className = "error"; status.textContent = s.error; return; }
  }
}

async function addThunderbird(body, p, reload) {
  body.replaceChildren(h("p", { class: "help" }, "Asking Thunderbird…"));
  let list;
  try { list = await api("GET", "/api/thunderbird/accounts"); }
  catch (e) { body.replaceChildren(h("p", { class: "error" }, e.message), h("button", { class: "btn", onclick: reload }, "Back")); return; }
  const rows = list.map((t) => h("div", {},
    h("div", { class: "grow" }, h("div", {}, t.email), h("div", { class: "sub" }, t.used_by ? `Already in MailHub (${t.used_by})` : t.name)),
    t.used_by ? null : h("button", { class: "btn primary", onclick: async (e) => {
      e.target.disabled = true; e.target.textContent = "Adding…";
      try { await api("POST", "/api/accounts/thunderbird", { tb_account: t.id }); toast("Account added. Mail is syncing."); reload(); loadFolders(); }
      catch (ex) { fail(ex); e.target.disabled = false; e.target.textContent = "Add"; }
    } }, "Add")));
  body.replaceChildren(h("h4", {}, `Add ${p.label}`),
    h("p", { class: "help" }, p.help, " ", h("a", { href: p.help_url, target: "_blank", rel: "noopener" }, "Open Thunderbird")),
    list.length ? h("div", { class: "rows" }, rows) : h("p", { class: "help" }, "Thunderbird has no mail accounts yet."),
    h("div", { style: { display: "flex", gap: "8px", marginTop: "12px" } },
      h("button", { class: "btn", onclick: () => addThunderbird(body, p, reload) }, "Refresh"),
      h("button", { class: "btn", onclick: reload }, "Back")));
}

function editSignature(body, a, reload) {
  const box = h("div", { class: "editor sig-editor", contenteditable: "true" });
  box.append(inertNodes(a.signature));
  const err = h("div", { class: "error" });
  const save = async (html) => {
    try {
      await api("PATCH", `/api/accounts/${a.id}`, { signature: html });
      const acc = S.accounts.find((x) => x.id === a.id);
      if (acc) acc.signature = html;
      toast(html ? "Signature saved" : "Signature removed"); reload();
    } catch (e) { err.textContent = e.message; }
  };
  body.replaceChildren(h("h4", {}, `Signature for ${a.email}`),
    h("p", { class: "help" }, "Added below new mail, replies and forwards from this account, on the PC and the iPhone. ",
      "Type it or paste it (links, formatting and pictures from the web are kept)."),
    box, err,
    h("div", { style: { display: "flex", gap: "8px", marginTop: "12px" } },
      h("button", { class: "btn primary", onclick: () => save(box.innerText.trim() || box.querySelector("img") ? box.innerHTML : "") }, "Save"),
      a.signature ? h("button", { class: "btn danger", onclick: () => save("") }, "Remove") : null,
      h("button", { class: "btn", onclick: reload }, "Cancel")));
  box.focus();
}

function changeSecret(a, reload) {
  const v = prompt(`New ${S.info.presets[a.preset]?.secret_label || "password"} for ${a.email}`);
  if (!v) return;
  api("PATCH", `/api/accounts/${a.id}`, { secret: v }).then(() => { toast("Updated"); reload(); }).catch(fail);
}

async function addToCalendar(btn, m) {
  btn.disabled = true;
  toast("Reading the message for dates…");
  try {
    const r = await api("POST", `/api/messages/${m.id}/calendar`);
    if (!r.done.length) toast("No meeting or reservation found in this message (or it's already in your calendar).");
    else toast(r.done.map((d) => `${d.action === "added" ? "Added" : d.action === "updated" ? "Updated" : "Removed"}: ${d.title}`).join(" · "));
  } catch (e) { fail(e); }
  btn.disabled = false;
}

function fmtWhen(e) {
  const s = new Date(e.start * 1000);
  if (e.all_day) {
    const end = new Date((e.end - 1) * 1000);
    const d = (x) => x.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
    return end.toDateString() === s.toDateString() ? d(s) : `${d(s)} – ${d(end)}`;
  }
  return s.toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

async function tabCalendar(body, reload) {
  const r = await api("GET", "/api/calendar");
  const SRC = { invite: "invitation", reservation: "reservation", read: "read by the assistant" };
  const model = r.model && r.model.model ? `Assistant: ${r.model.model.split("/").pop()} (${r.model.state})` : "Assistant: not reachable";
  const intro = h("p", { class: "help" }, "MailHub adds meetings and reservations from your mail to your calendar: invitations and ",
    "booking confirmations directly, other mails that look like bookings are read by the household assistant model on the ",
    "home server's GPU. Nothing is ever sent to anyone. ", model, ".");
  if (!r.connected) {
    const f = {};
    const err = h("div", { class: "error" });
    const pick = h("div");
    const btn = h("button", { class: "btn primary", type: "submit" }, "Sign in");
    const form = h("form", { onsubmit: async (e) => {
      e.preventDefault(); err.textContent = ""; btn.disabled = true; btn.textContent = "Signing in…";
      const creds = { server: f.server.value, username: f.username.value, password: f.password.value };
      try {
        const c = await api("POST", "/api/calendar/calendars", creds);
        const sel = h("select", {}, c.calendars.map((x) => h("option", { value: x.url }, x.name)),
          h("option", { value: "" }, "A new calendar named “From Mail”"));
        pick.replaceChildren(h("label", { class: "field" }, h("span", {}, "Add events to"), sel),
          h("button", { class: "btn primary", type: "button", onclick: async () => {
            try {
              const res = await api("POST", "/api/calendar", sel.value ? { ...creds, cal_url: sel.value } : { ...creds, create_name: "From Mail" });
              toast(`Connected to ${res.calendar}. Looking at the last week's mail…`); reload();
            } catch (ex) { err.textContent = ex.message; }
          } }, "Use this calendar"));
        btn.textContent = "Signed in";
      } catch (ex) { err.textContent = ex.message; btn.disabled = false; btn.textContent = "Sign in"; }
    } }, h("h4", {}, "Connect your iCloud calendar"),
      h("p", { class: "help" }, "Use your Apple ID and an app-specific password (account.apple.com → Sign-In and Security → App-Specific Passwords). ",
        h("a", { href: "https://account.apple.com/", target: "_blank", rel: "noopener" }, "Open")),
      h("label", { class: "field" }, h("span", {}, "Apple ID"), f.username = h("input", { type: "email", required: true, value: r.username || "" })),
      h("label", { class: "field" }, h("span", {}, "App-specific password"), f.password = h("input", { type: "password", required: true, autocomplete: "off" })),
      h("details", {}, h("summary", { class: "help" }, "Another CalDAV server"),
        h("label", { class: "field" }, h("span", {}, "Server address"), f.server = h("input", { type: "url", value: r.server }))),
      err, btn, pick);
    body.replaceChildren(intro, form);
    f.username.focus();
    return;
  }
  const auto = h("input", { type: "checkbox", checked: r.auto, onchange: async () => { await api("PATCH", "/api/calendar", { auto: auto.checked }); toast("Saved"); } });
  const rows = h("div", { class: "rows" }, r.events.length ? r.events.map((e) => h("div", {},
    h("div", { class: "grow" }, h("div", {}, `${e.title}`),
      h("div", { class: "sub" }, `${fmtWhen(e)}${e.location ? " · " + e.location : ""} · ${SRC[e.source] || e.source}`
        + (e.alert ? " · 🔔 alert" : "")
        + (e.status === "added" ? "" : e.status === "failed" ? ` · couldn't save: ${e.error}`
          : e.status === "irrelevant" ? " · not relevant (similar events won't be added)" : ` · ${e.status}`))),
    e.message_id ? h("button", { class: "btn", onclick: () => { document.querySelector(".overlay")?.remove(); location.hash = `#m=${e.message_id}`; } }, "Mail") : null,
    e.status === "added" ? h("button", { class: "btn", title: "Take it out and don't add events like it again", onclick: async () => {
      try { await api("POST", `/api/calendar/events/${e.id}/irrelevant`); toast("Not relevant: similar events won't be added"); reload(); } catch (ex) { fail(ex); }
    } }, "Not relevant") : null,
    e.status === "irrelevant" ? h("button", { class: "btn", onclick: async () => {
      try { await api("POST", `/api/calendar/events/${e.id}/relevant`); toast("Back in your calendar"); reload(); } catch (ex) { fail(ex); }
    } }, "Undo") : null,
    e.status === "added" ? h("button", { class: "btn", onclick: async () => {
      try { await api("POST", `/api/calendar/events/${e.id}/remove`); toast("Removed from your calendar"); reload(); } catch (ex) { fail(ex); }
    } }, "Remove") : null)) : h("p", { class: "help" }, "Nothing added yet."));
  body.replaceChildren(intro,
    h("p", {}, `Connected: ${r.username} → `, h("b", {}, r.calendar)),
    h("label", { class: "check" }, auto, " Add meetings and reservations automatically (otherwise only with the calendar button on a message)"),
    h("h4", {}, "Added from your mail"), rows,
    h("div", { style: { display: "flex", gap: "8px", marginTop: "12px" } },
      h("button", { class: "btn danger", onclick: async () => {
        if (!confirm("Disconnect the calendar? Events already added stay in it.")) return;
        await api("DELETE", "/api/calendar"); reload();
      } }, "Disconnect")));
}

async function tabSpam(body, reload) {
  const show = tabSpam.show || "disagree";
  const r = await api("GET", "/api/spam?show=" + show);
  const st = r.status;
  const mode = h("select", { onchange: async () => { await api("PATCH", "/api/me", { spam_mode: mode.value }); S.me.spam_mode = mode.value; toast("Saved"); reload(); } },
    h("option", { value: "auto" }, "Act automatically (rescue real mail from junk)"),
    h("option", { value: "trial" }, "Trial: MailHub judges every mail but moves nothing"),
    h("option", { value: "off" }, "Off (only show suggestions)"));
  mode.value = r.mode;
  const rows = h("div", { class: "rows" }, r.log.map((l) => h("div", {},
    h("div", { class: "grow" }, h("div", {}, `${l.action === "rescue" ? "Rescued" : "Moved to junk"}: ${l.subject || "(no subject)"}`),
      h("div", { class: "sub" }, `${l.from_addr} · ${l.reason} · ${new Date(l.ts * 1000).toLocaleString()}`)),
    l.undone ? h("span", { class: "help" }, "Undone") : h("button", { class: "btn", onclick: async () => {
      try { await api("POST", "/api/spam/undo", { log_id: l.id }); toast("Undone. The filter will learn from this."); reload(); loadList(); } catch (e) { fail(e); }
    } }, "Undo"))));
  const help = r.mode === "trial"
    ? "Trial: Gmail and Outlook still decide where mail goes, and MailHub moves nothing. For every new mail in your Inbox or Junk, MailHub writes down where it would have put it: at once when you know the sender, otherwise after the household assistant has read it. Below are the mails where MailHub and your provider disagree. Tell MailHub who was right; after the trial week that decides whether MailHub takes over."
    : "Gmail, Outlook and QQ decide what is spam. MailHub rescues real mail they put in Junk: at once when you know the sender (you've written to them, read their mail, or clicked Not spam), and every 15 minutes the household assistant on the home server reads the rest of your recent Junk and rescues what it's sure is real mail. Mail from a sender you marked as Spam goes to Junk. If your provider or another mail app puts a mail back, MailHub leaves it there.";
  const parts = [h("p", { class: "help" }, help), h("label", { class: "field" }, h("span", {}, "Mode"), mode)];
  if (r.mode === "trial" || (r.trial && r.trial.since)) parts.push(...trialSection(r.trial, show, reload));
  if (r.mode !== "trial") parts.push(h("div", { class: "kv" },
    h("span", {}, "Junk review"), h("span", {}, st.review ? (st.review.assistant !== "loaded" ? "assistant not reachable (sender rules still work)"
      : st.review.last ? `last run ${new Date(st.review.last * 1000).toLocaleTimeString()}${st.review.error ? ` (${st.review.error})` : ""}` : "first run within a few minutes") : "—")));
  parts.push(h("h4", {}, "Recent actions"), r.log.length ? rows : h("p", { class: "help" }, "Nothing yet."));
  body.replaceChildren(...parts);
}

const PLACE = { inbox: "Inbox", junk: "Junk", none: "no opinion" };
function trialSection(t, show, reload) {
  const c = t.counts || {}, fb = t.feedback || {};
  const judged = (c.agree || 0) + (c.disagree || 0) + (c.none || 0);
  const pick = h("select", { onchange: () => { tabSpam.show = pick.value; reload(); } },
    h("option", { value: "disagree" }, "Where MailHub and your provider disagree"),
    h("option", { value: "unsure" }, "Where MailHub has no opinion"),
    h("option", { value: "all" }, "Every mail in the trial"));
  pick.value = show;
  // answers change only the row clicked and the count above (no reload: the list keeps its scroll position)
  const answersText = () => { const g = (fb.mailhub || 0) + (fb.provider || 0); return g ? `MailHub right ${fb.mailhub || 0} · provider right ${fb.provider || 0}` : "none yet"; };
  const answers = h("span", {}, answersText());
  const say = async (v, who, rowEl) => {
    const next = v.feedback === who ? null : who;
    try { await api("POST", "/api/spam/trial/feedback", { account_id: v.account_id, msgid: v.msgid, who: next }); } catch (e) { fail(e); return; }
    if (v.feedback) fb[v.feedback] = (fb[v.feedback] || 1) - 1;
    if (next) fb[next] = (fb[next] || 0) + 1;
    v.feedback = next;
    answers.textContent = answersText();
    rowEl.replaceWith(row(v));
  };
  const row = (v) => {
    const differ = v.verdict && v.verdict !== "none" && v.verdict !== v.provider;
    const line = v.verdict == null ? `${v.provider_name} put it in ${PLACE[v.provider]} · MailHub: waiting for the assistant`
      : `${v.provider_name} put it in ${PLACE[v.provider]} · MailHub: ${PLACE[v.verdict]}${differ ? "" : v.verdict === "none" ? "" : " (agrees)"}`;
    const el = h("div", {},
      h("div", { class: "grow" },
        h("div", {}, v.message_id ? h("a", { href: `#m=${v.message_id}` }, v.subject || "(no subject)") : (v.subject || "(no subject)")),
        h("div", { class: "sub" }, `${v.from} · ${fmtDate(v.date)} · ${v.account}`),
        h("div", { class: "sub" }, h("b", {}, line), v.reason ? ` — ${v.reason}` : "")),
      differ ? h("div", { class: "trial-fb" },
        h("button", { class: "btn" + (v.feedback === "mailhub" ? " primary" : ""), title: `MailHub was right: this belongs in ${PLACE[v.verdict]}`, onclick: () => say(v, "mailhub", el) }, "MailHub is right"),
        h("button", { class: "btn" + (v.feedback === "provider" ? " primary" : ""), title: `${v.provider_name} was right: this belongs in ${PLACE[v.provider]}`, onclick: () => say(v, "provider", el) }, `${v.provider_name} is right`)) : null);
    return el;
  };
  const items = h("div", { class: "rows" }, t.items.map(row));
  return [
    h("h4", {}, "Trial"),
    h("div", { class: "kv" },
      h("span", {}, "Since"), h("span", {}, t.since ? new Date(t.since * 1000).toLocaleString() : "—"),
      h("span", {}, "Mails judged"), h("span", {}, `${judged}${c.pending ? ` (${c.pending} waiting for the assistant)` : ""}${t.backfilling ? " · reading the last two weeks…" : ""}`),
      h("span", {}, "Agrees with your provider"), h("span", {}, String(c.agree || 0)),
      h("span", {}, "Disagrees"), h("span", {}, String(c.disagree || 0)),
      h("span", {}, "No opinion"), h("span", {}, String(c.none || 0)),
      h("span", {}, "Your answers"), answers),
    h("label", { class: "field" }, h("span", {}, "Show"), pick),
    t.items.length ? items : h("p", { class: "help" }, show === "disagree" ? "No disagreements yet." : "Nothing yet."),
  ];
}

async function tabProfile(body) {
  const old = h("input", { type: "password", autocomplete: "current-password" });
  const nw = h("input", { type: "password", autocomplete: "new-password" });
  const name = h("input", { type: "text", value: S.me.display });
  const talks = h("input", { type: "checkbox", checked: S.threads, onchange: () => { S.threads = talks.checked; localStorage.threads = S.threads ? "1" : "0"; S.conv = []; loadList(); } });
  body.replaceChildren(
    h("label", { style: { display: "flex", gap: "8px", alignItems: "center", margin: "4px 0 14px" } }, talks, "Group mail into conversations (on this device)"),
    h("label", { class: "field" }, h("span", {}, "Display name"), name),
    h("button", { class: "btn", onclick: () => api("PATCH", "/api/me", { display: name.value }).then(() => { S.me.display = name.value; toast("Saved"); }).catch(fail) }, "Save name"),
    h("h4", {}, "Change password"),
    h("label", { class: "field" }, h("span", {}, "Current password"), old),
    h("label", { class: "field" }, h("span", {}, "New password (8+ characters)"), nw),
    h("button", { class: "btn", onclick: () => api("POST", "/api/me/password", { old: old.value, new: nw.value }).then(() => { old.value = nw.value = ""; toast("Password changed. Other devices were signed out."); }).catch(fail) }, "Change password"));
}

async function tabHousehold(body, reload) {
  const users = await api("GET", "/api/users");
  const f = { display: h("input", { type: "text" }), username: h("input", { type: "text" }), password: h("input", { type: "password", autocomplete: "new-password" }) };
  const admin = h("input", { type: "checkbox" });
  body.replaceChildren(
    h("p", { class: "help" }, "Everyone in the household gets their own MailHub login and adds their own mail accounts. Nobody can see another person's mail."),
    h("div", { class: "rows" }, users.map((u) => h("div", {},
      h("div", { class: "grow" }, h("div", {}, `${u.display} (${u.username})`), h("div", { class: "sub" }, `${u.accounts} mail account(s)${u.is_admin ? " · admin" : ""}`)),
      h("button", { class: "btn", onclick: () => { const p = prompt(`New password for ${u.username} (8+ characters)`); if (p) api("POST", `/api/users/${u.id}/password`, { password: p }).then(() => toast("Password set")).catch(fail); } }, "Set password"),
      u.id === S.me.id ? null : h("button", { class: "btn danger", onclick: () => { if (confirm(`Delete ${u.username} and their MailHub data? Their mail stays with their providers.`)) api("DELETE", `/api/users/${u.id}`).then(reload).catch(fail); } }, "Delete")))),
    h("h4", {}, "Add a person"),
    h("label", { class: "field" }, h("span", {}, "Name"), f.display),
    h("label", { class: "field" }, h("span", {}, "Username"), f.username),
    h("label", { class: "field" }, h("span", {}, "Password (8+ characters)"), f.password),
    h("label", { style: { display: "flex", gap: "8px", alignItems: "center", margin: "8px 0" } }, admin, "Household admin"),
    h("button", { class: "btn primary", onclick: () => api("POST", "/api/users", { display: f.display.value, username: f.username.value, password: f.password.value, is_admin: admin.checked }).then(() => { toast("Added"); reload(); }).catch(fail) }, "Add person"));
}

async function tabServer(body) {
  const s = await api("GET", "/api/admin/settings");
  const cid = h("input", { type: "text", value: s.ms_client_id || "", placeholder: "00000000-0000-0000-0000-000000000000" });
  body.replaceChildren(
    h("h4", {}, "Microsoft sign-in (Outlook.com, Hotmail, Illinois)"),
    h("p", { class: "help" }, "Paste the Application (client) ID of MailHub's app registration in Azure. See SETUP-MICROSOFT.md in the MailHub folder."),
    h("label", { class: "field" }, h("span", {}, "Application (client) ID"), cid),
    h("button", { class: "btn primary", onclick: () => api("POST", "/api/admin/settings", { ms_client_id: cid.value }).then(() => { S.info.ms_configured = !!cid.value; toast("Saved"); }).catch(fail) }, "Save"));
}

// ------------------------------------------------------------------ live updates and notifications
let ws, wsRetry = 1000;
const refreshSoon = debounce(() => { loadFolders(); if (!searching() && S.view !== "drafts") loadList(); }, 700);

function connectEvents() {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/api/events`);
  ws.onopen = () => { if (wsRetry > 1000) checkBuild(); wsRetry = 1000; }; // a reconnect: maybe the server was updated
  ws.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    if (ev.type === "new") notify(ev);
    if (ev.type === "drafts") { S.view === "drafts" && !searching() ? loadList() : loadDrafts(); return; }
    if (ev.type === "sent") {
      if (ev.status === "failed") toast(`Not sent: ${ev.subject || "(no subject)"} (${ev.error})`, { error: true, ms: 15000, action: ev.draft ? { label: "Open", run: () => compose({ draft: ev.draft }) } : null });
      else if (S.sending.delete(ev.id)) toast("Sent");
    }
    if (ev.type === "calendar" && CAL.mode === "trips" && S.app === "calendar") loadTrips();
    if (ev.type === "calendar" && ["declined", "reverted"].includes(ev.action)) { /* the user did that just now */ }
    else if (ev.type === "calendar" && ev.change) toast(`${ev.action === "cancelled" ? "Cancelled" : "Changed"}: ${ev.title}. ${ev.change}`,
      { ms: 15000, undo: () => api("POST", `/api/calendar/events/${ev.id}/revert`) });
    else if (ev.type === "calendar") toast(`${{ added: "Added to calendar", updated: "Calendar updated", cancelled: "Cancelled, removed from calendar" }[ev.action] || "Calendar"}: ${ev.title}`);
    if (ev.type === "scheduled") { toast(ev.status === "sent" ? `Sent as scheduled: ${ev.subject || "(no subject)"}` : `Scheduled mail failed: ${ev.subject || ""} (${ev.error})`, { error: ev.status !== "sent" }); loadScheduled(); }
    if (ev.type === "spam") toast(`${ev.action === "rescue" ? "Rescued from junk" : "Moved to junk"}: ${ev.subject || ev.from}`);
    refreshSoon();
  };
  const mine = ws;
  ws.onclose = () => { if (S.me && ws === mine) setTimeout(() => { if (ws === mine) connectEvents(); }, wsRetry = Math.min(wsRetry * 2, 30000)); };
}

function askNotifications() { native.askNotifications(); }

function notify(ev) {
  const first = ev.items[0] || {};
  const title = ev.count > 1 ? `${ev.count} new messages` : (first.from || "New message");
  const bodyText = ev.count > 1 ? ev.items.map((i) => `${i.from}: ${i.subject}`).join("\n") : (first.subject || "");
  if (document.hasFocus() && document.visibilityState === "visible") return;
  native.notify(title, bodyText, ev.count === 1 ? first.id : null);
}

// Back from sleep or from the background (laptop lid, phone app switch): the socket may be dead without
// having noticed, so reconnect and refresh.
function resume() {
  if (!S.me || !$shell) return;
  if (!ws || ws.readyState !== WebSocket.OPEN) { try { ws?.close(); } catch { /* already closed */ } connectEvents(); }
  refreshSoon();
  checkBuild();
}

// The Windows app keeps its page open for days (closing it hides it to the tray), so after a deploy it would
// go on running the old GUI: compare with what the server serves now and reload, or offer to while you write.
const LOADED_BUILD = document.querySelector('meta[name="mailhub-build"]')?.content || "";
let buildToast = null;
async function checkBuild() {
  if (!LOADED_BUILD) return;
  let now;
  try { now = (await (await fetch("/api/state", { credentials: "same-origin" })).json()).build; } catch { return; }
  if (!now || now === LOADED_BUILD) return;
  if (!document.querySelector(".overlay")) { location.reload(); return; }
  if (buildToast?.isConnected) return;
  buildToast = h("div", { class: "toast" }, h("span", {}, "MailHub was updated"),
    h("button", { onclick: () => location.reload() }, "Reload"));
  document.getElementById("toasts").append(buildToast);
}
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") resume(); });
window.addEventListener("mailhub-resume", resume);
window.addEventListener("online", resume);

// ------------------------------------------------------------------ keyboard
document.addEventListener("keydown", (e) => {
  if (!S.me || e.target.closest("input, textarea, select, [contenteditable]") || document.querySelector(".overlay")) return;
  const idx = S.list.findIndex((m) => S.current && m.id === S.openRow);
  const go = (i) => { const m = S.list[i]; if (m) { S.sel = new Set([m.id]); renderList(); openMessage(m.id); document.querySelector(`.msg[data-id="${m.id}"]`)?.scrollIntoView({ block: "nearest" }); } };
  switch (e.key) {
    case "j": case "ArrowDown": go(idx + 1); break;
    case "k": case "ArrowUp": go(Math.max(0, idx - 1)); break;
    case "e": act("archive"); break;
    case "Delete": case "#": act("delete"); break;
    case "r": if (S.current) compose({ mode: "reply", msg: S.current }); break;
    case "a": if (S.current) compose({ mode: "replyall", msg: S.current }); break;
    case "f": if (S.current) compose({ mode: "forward", msg: S.current }); break;
    case "c": compose({}); break;
    case "u": act(S.current?.seen ? "unread" : "read"); break;
    case "s": act(S.current?.flagged ? "unflag" : "flag"); break;
    case "/": e.preventDefault(); $searchInput.focus(); break;
    default: return;
  }
  e.preventDefault();
});

boot();

// ------------------------------------------------------------------ calendar view (left rail: Mail, Calendar, Settings)
const CAL = { mode: "days", trips: null, day0: null, days: 7, data: null, hidden: new Set(JSON.parse(localStorage.calHidden || "[]")) };
const HOUR_PX = 44;
const startOfDay = (d) => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; };
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const isoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const hhmm = (d) => `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;

function setApp(which) {
  S.app = which;
  $shell.classList.toggle("cal-mode", which === "calendar");
  $shell.classList.toggle("scr-mode", which === "screening");
  if (which === "screening") { renderScreening(); loadScreening(); }
  $rail.querySelectorAll(".rail-btn").forEach((b) => b.classList.toggle("active", b.dataset.app === which));
  if (which === "calendar") {
    if (CAL.mode === "trips") loadTrips();
    else if (!CAL.day0) calToday();
    else loadCal();
  }
}

function calToday() {
  CAL.mode = "days";
  const narrow = window.innerWidth < 760;
  CAL.days = narrow ? 1 : 7;
  const t = startOfDay(new Date());
  CAL.day0 = narrow ? t : addDays(t, -((t.getDay() + 6) % 7)); // weeks start on Monday
  loadCal();
}

async function loadCal() {
  const start = CAL.day0, end = addDays(CAL.day0, CAL.days);
  drawCal(true);
  try { CAL.data = await api("GET", `/api/calendar/view?start=${start / 1000}&end=${end / 1000}`); }
  catch (e) { CAL.data = { calendars: [], events: [], error: e.message }; }
  if (+start === +CAL.day0 && CAL.mode === "days") drawCal(false);
}

function drawCal(loading) {
  const start = CAL.day0, end = addDays(start, CAL.days);
  const d = CAL.data || { calendars: [], events: [] };
  const title = CAL.days === 1 ? start.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })
    : `${start.toLocaleDateString(undefined, { month: "short", day: "numeric" })} – ${addDays(end, -1).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}`;
  const head = h("div", { class: "cal-head" },
    h("button", { class: "btn primary", onclick: () => eventDialog({}) }, "New event"),
    h("button", { class: "btn", onclick: calToday }, "Today"),
    h("button", { class: "icon-btn", title: "Previous", onclick: () => { CAL.day0 = addDays(CAL.day0, -CAL.days); loadCal(); } }, icon("back")),
    h("button", { class: "icon-btn flip", title: "Next", onclick: () => { CAL.day0 = addDays(CAL.day0, CAL.days); loadCal(); } }, icon("back")),
    h("h2", {}, title), loading ? h("span", { class: "help" }, "Loading…") : null, h("div", { class: "spacer" }),
    calModes());
  if (d.connected === false) {
    $cal.replaceChildren(head, h("div", { class: "cal-empty" }, h("p", {}, "No calendar is connected yet."),
      h("button", { class: "btn primary", onclick: () => settings("calendar") }, "Connect a calendar")));
    return;
  }
  const legend = h("div", { class: "cal-legend" }, d.calendars.map((c) => h("label", { class: "cal-chip", title: c.error || c.name },
    h("input", { type: "checkbox", checked: !CAL.hidden.has(c.url), onchange: (e) => {
      e.target.checked ? CAL.hidden.delete(c.url) : CAL.hidden.add(c.url);
      localStorage.calHidden = JSON.stringify([...CAL.hidden]); drawCal(false);
    } }), h("span", { class: "sw", style: { background: c.color || "var(--accent)" } }), c.name, c.error ? " ⚠" : "")),
    d.error ? h("span", { class: "error" }, d.error) : null);
  const color = Object.fromEntries(d.calendars.map((c) => [c.url, c.color || "var(--accent)"]));
  const evs = d.events.filter((e) => !CAL.hidden.has(e.calendar));
  const days = [...Array(CAL.days)].map((_, i) => addDays(start, i));
  const today = isoDate(new Date());
  const cols = `56px repeat(${CAL.days}, minmax(0, 1fr))`;
  const dayHead = h("div", { class: "cal-days", style: { gridTemplateColumns: cols } }, h("div", {}),
    days.map((x) => h("div", { class: "cal-dayname" + (isoDate(x) === today ? " today" : "") },
      x.toLocaleDateString(undefined, { weekday: "short" }), h("b", {}, x.getDate()))));
  // all-day row
  const allDay = h("div", { class: "cal-allday", style: { gridTemplateColumns: cols } }, h("div", { class: "help" }, "all day"),
    days.map((x) => {
      const iso = isoDate(x);
      return h("div", { class: "cal-allday-cell" }, evs.filter((e) => e.all_day ? e.start_date <= iso && iso < e.end_date
        : (e.end - e.start >= 86400 && e.start < +addDays(x, 1) / 1000 && e.end > +x / 1000)).map((e) => evChip(e, color)));
    }));
  // time grid
  const grid = h("div", { class: "cal-grid", style: { gridTemplateColumns: cols } });
  grid.append(h("div", { class: "cal-hours" }, [...Array(24)].map((_, i) => h("div", { style: { height: HOUR_PX + "px" } },
    i ? new Date(2000, 0, 1, i).toLocaleTimeString(undefined, { hour: "numeric" }) : ""))));
  for (const x of days) {
    const t0 = +x / 1000, t1 = +addDays(x, 1) / 1000;
    const col = h("div", { class: "cal-col" + (isoDate(x) === today ? " today" : ""), style: { height: 24 * HOUR_PX + "px" },
      onclick: (ev) => {
        if (ev.target !== col) return;
        const hr = Math.floor(ev.offsetY / HOUR_PX * 2) / 2;
        const s = new Date(+x + hr * 3600e3);
        eventDialog({ start: s, end: new Date(+s + 3600e3) });
      } });
    const timed = evs.filter((e) => !e.all_day && e.end - e.start < 86400 && e.start < t1 && (e.end > t0 || (e.end === e.start && e.start >= t0)))
      .sort((a, b) => a.start - b.start || b.end - a.end);
    // side by side when they overlap: lanes within each run of overlapping events
    let run = [], runEnd = 0;
    const flush = () => {
      const lanes = [];
      for (const e of run) {
        let i = lanes.findIndex((end) => end <= e.start);
        if (i < 0) { i = lanes.length; lanes.push(0); }
        lanes[i] = Math.max(e.end, e.start + 900); e._lane = i;
      }
      for (const e of run) e._lanes = lanes.length;
      run = [];
    };
    for (const e of timed) { if (run.length && e.start >= runEnd) flush(); run.push(e); runEnd = Math.max(runEnd, e.end, e.start + 900); }
    flush();
    for (const e of timed) {
      const top = Math.max(0, (e.start - t0) / 3600) * HOUR_PX;
      const bottom = Math.min(24, (e.end - t0) / 3600) * HOUR_PX;
      const el = evChip(e, color, true);
      Object.assign(el.style, { top: top + "px", height: Math.max(18, bottom - top - 2) + "px",
        left: `calc(${(e._lane / e._lanes) * 100}% + 2px)`, width: `calc(${100 / e._lanes}% - 4px)` });
      col.append(el);
    }
    if (isoDate(x) === today) {
      const now = new Date();
      col.append(h("div", { class: "cal-now", style: { top: (now.getHours() + now.getMinutes() / 60) * HOUR_PX + "px" } }));
    }
    grid.append(col);
  }
  const scroller = h("div", { class: "cal-scroll" }, grid);
  $cal.replaceChildren(head, legend, dayHead, allDay, scroller);
  requestAnimationFrame(() => { scroller.scrollTop = 7 * HOUR_PX - 10; });
}

function calModes() {
  const trips = CAL.mode === "trips";
  return h("div", { class: "seg" }, [[1, "Day"], [7, "Week"]].map(([n, l]) => h("button", { class: "btn" + (n === 7 ? " desktop-only" : "") + (!trips && CAL.days === n ? " primary" : ""),
    onclick: () => { CAL.mode = "days"; CAL.days = n; CAL.day0 = CAL.day0 || startOfDay(new Date()); if (n === 7) CAL.day0 = addDays(CAL.day0, -((CAL.day0.getDay() + 6) % 7)); loadCal(); } }, l)),
    h("button", { class: "btn" + (trips ? " primary" : ""), onclick: () => { CAL.mode = "trips"; loadTrips(); } }, "Trips"));
}

// ---- trips: flights, hotels and bookings from mail, each time on the clock of the place it happens in
const wallTime = (w) => new Date(`${w.date}T${w.time}`).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
const wallDay = (iso, o = { weekday: "long", month: "long", day: "numeric" }) => new Date(iso + "T00:00").toLocaleDateString(undefined, o);
const dayGap = (a, b) => Math.round((new Date(b.date + "T00:00Z") - new Date(a.date + "T00:00Z")) / 864e5);
const plusDays = (a, b) => { const n = dayGap(a, b); return n ? h("sup", { title: wallDay(b.date) }, n > 0 ? `+${n}` : `−${-n}`) : null; };
const howLong = (min) => `${Math.floor(min / 60) ? Math.floor(min / 60) + " h " : ""}${min % 60 ? min % 60 + " min" : ""}`.trim();

async function loadTrips() {
  drawTrips();
  try { CAL.trips = (await api("GET", "/api/trips")).trips; CAL.tripError = ""; } catch (e) { CAL.trips = CAL.trips || []; CAL.tripError = e.message; }
  if (CAL.mode === "trips") drawTrips();
}

function drawTrips() {
  const head = h("div", { class: "cal-head" }, h("h2", {}, "Trips"), CAL.trips ? null : h("span", { class: "help" }, "Loading…"), h("div", { class: "spacer" }), calModes());
  const list = CAL.trips || [], now = list.filter((t) => !t.past), past = list.filter((t) => t.past);
  $cal.replaceChildren(head, h("div", { class: "trips" }, CAL.tripError ? h("p", { class: "error" }, CAL.tripError) : null,
    CAL.trips && !list.length ? h("div", { class: "cal-empty" }, "No trips yet. Flights, trains and hotels from your mail show up here.") : null,
    now.map(tripCard), past.length ? h("h3", {}, "Past") : null, past.map(tripCard)));
}

function tripCard(t) {
  const short = { month: "short", day: "numeric" };
  const out = h("div", { class: "trip" + (t.past ? " past" : "") }, h("div", { class: "trip-head" }, h("h3", {}, t.title),
    h("span", { class: "help" }, `${wallDay(t.first_day, short)}${t.last_day !== t.first_day ? ` – ${wallDay(t.last_day, short)}` : ""}`)));
  let day = "";
  for (const i of t.items) {
    if (i.starts.date !== day) { day = i.starts.date; out.append(h("div", { class: "trip-day" }, wallDay(day))); }
    const bits = [i.code, i.terminal ? `Terminal ${i.terminal}` : null, i.gate ? `Gate ${i.gate}` : null, i.seat ? `Seat ${i.seat}` : null,
      i.kind === "flight" && i.end_known ? howLong(Math.round((i.end - i.start) / 60)) : null, i.kind !== "flight" ? i.location : null];
    const place = (city, code, w, term) => h("div", { class: "leg" }, h("div", { class: "t" }, w ? wallTime(w) : "–", w ? plusDays(i.starts, w) : null),
      h("div", {}, city || code, city ? h("span", { class: "code" }, code) : null), term ? h("div", { class: "help" }, `Terminal ${term}`) : null);
    if (i.layover) out.append(h("div", { class: "layover" }, `${howLong(i.layover)} in ${i.from_city || i.from}`));
    const main = i.kind === "flight" && i.from ? h("div", { class: "legs" }, place(i.from_city, i.from, i.starts), h("div", { class: "arrow" }, "→"), place(i.to_city, i.to, i.end_known ? i.ends : null, i.arrival_terminal))
      : h("div", {}, h("b", {}, i.title), h("div", {}, i.kind === "hotel" ? `${i.all_day ? "" : `Check-in ${wallTime(i.starts)}, `}${i.all_day ? "Until" : "check-out"} ${wallDay(i.ends.date, short)}${i.all_day ? "" : `, ${wallTime(i.ends)}`}`
        : i.all_day ? "All day" : wallTime(i.starts) + (i.ends ? `–${wallTime(i.ends)}` : "")));
    out.append(h("div", { class: "trip-item", title: "Open the mail", onclick: () => { setApp("mail"); S.sel = new Set([i.message_id]); openMessage(i.message_id, true); } },
      h("div", { class: "ic" }, icon({ flight: "plane", hotel: "bed", train: "train", bus: "train" }[i.kind] || "calendar")),
      h("div", { class: "grow" }, main, h("div", { class: "help" }, bits.filter(Boolean).join(" · "), i.changed ? h("span", { class: "badge" }, "Changed") : null)),
      i.confirmation ? h("button", { class: "btn conf", title: "Copy the confirmation code", onclick: (e) => { e.stopPropagation(); navigator.clipboard?.writeText(i.confirmation).then(() => toast("Copied")).catch(() => {}); } }, i.confirmation) : null));
  }
  return out;
}

function evChip(e, color, timed = false) {
  const f = e.flight && e.flight.departs && e.flight.arrives ? e.flight : null;
  const t = (s) => new Date(s * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return h("div", { class: "cal-ev" + (timed ? " timed" : "") + (e.free ? " free" : ""), style: { "--c": color[e.calendar] },
    title: `${e.title}${e.all_day ? "" : ` · ${t(e.start)}–${t(e.end)}`}${e.location ? ` · ${e.location}` : ""}`,
    onclick: (ev) => { ev.stopPropagation(); eventDetails(e, color); } },
    h("b", {}, e.title), timed ? h("span", {}, ` ${t(e.start)}`) : null,
    timed && f ? h("div", { class: "loc" }, `${wallTime(f.departs)} ${f.from} → ${wallTime(f.arrives)}`, plusDays(f.departs, f.arrives), ` ${f.to}`) : null, timed && !f && e.location ? h("div", { class: "loc" }, e.location) : null);
}

function eventDetails(e, color) {
  const cal = (CAL.data?.calendars || []).find((c) => c.url === e.calendar);
  const when = e.all_day
    ? (e.end_date > isoDate(addDays(new Date(e.start_date + "T00:00"), 1))
      ? `${new Date(e.start_date + "T00:00").toLocaleDateString()} – ${addDays(new Date(e.end_date + "T00:00"), -1).toLocaleDateString()}, all day`
      : `${new Date(e.start_date + "T00:00").toLocaleDateString(undefined, { dateStyle: "full" })}, all day`)
    : `${new Date(e.start * 1000).toLocaleString(undefined, { dateStyle: "full", timeStyle: "short" })} – ${new Date(e.end * 1000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}`;
  const overlay = h("div", { class: "overlay", onclick: (ev) => { if (ev.target === overlay) overlay.remove(); } });
  const del = async () => {
    if (!confirm(e.recurring ? `Delete every occurrence of "${e.title}" from ${cal?.name || "the calendar"}?` : `Delete "${e.title}" from ${cal?.name || "the calendar"}?`)) return;
    try { await api("POST", "/api/calendar/view/delete", { href: e.href }); overlay.remove(); toast("Deleted"); loadCal(); } catch (err) { fail(err); }
  };
  overlay.append(h("div", { class: "modal small" },
    h("div", { class: "modal-head" }, h("h3", {}, h("span", { class: "sw", style: { background: color[e.calendar] } }), e.title),
      h("button", { class: "icon-btn", onclick: () => overlay.remove() }, icon("close"))),
    h("div", { class: "modal-body" },
      h("p", {}, when, e.recurring ? " · repeats" : ""),
      e.flight?.departs ? h("div", { class: "local-times" }, [["Departs", e.flight.departs, e.flight.from, e.flight.terminal], ["Arrives", e.flight.arrives, e.flight.to, e.flight.arrival_terminal]].filter((x) => x[1]).map(([l, w, code, term]) =>
        h("div", {}, h("span", { class: "help" }, l), h("b", {}, wallTime(w)), ` ${wallDay(w.date, { weekday: "short", month: "short", day: "numeric" })}, ${code} time${term ? ` · Terminal ${term}` : ""}`))) : null,
      e.location ? h("p", {}, e.location) : null,
      e.notes ? h("p", { class: "cal-notes" }, e.notes) : null,
      h("p", { class: "help" }, cal ? cal.name : "")),
    h("div", { class: "modal-foot" }, h("button", { class: "btn danger", onclick: del }, e.recurring ? "Delete series" : "Delete"),
      h("div", { class: "spacer" }), h("button", { class: "btn", onclick: () => overlay.remove() }, "Close"))));
  document.body.append(overlay);
}

// New event: from the Calendar view, or from a mail (title from its subject, a link back to it in the notes)
async function eventDialog({ start, end, title = "", notes = "", location = "" }) {
  if (!CAL.data?.calendars?.length) {
    try { CAL.data = await api("GET", `/api/calendar/view?start=${Date.now() / 1000}&end=${Date.now() / 1000 + 60}`); } catch (e) { return fail(e); }
    if (CAL.data.connected === false) { toast("Connect a calendar first"); settings("calendar"); return; }
  }
  if (!start) { start = new Date(); start.setMinutes(start.getMinutes() < 30 ? 30 : 60, 0, 0); }
  if (!end) end = new Date(+start + 3600e3);
  const titleIn = h("input", { type: "text", value: title, placeholder: "Title" });
  const calSel = h("select", {}, CAL.data.calendars.filter((c) => !c.error).map((c) => h("option", { value: c.url, selected: c.default }, c.name)));
  const allDay = h("input", { type: "checkbox" });
  const sDate = h("input", { type: "date", value: isoDate(start) }), sTime = h("input", { type: "time", value: hhmm(start), step: 300 });
  const eDate = h("input", { type: "date", value: isoDate(end) }), eTime = h("input", { type: "time", value: hhmm(end), step: 300 });
  const locIn = h("input", { type: "text", value: location, placeholder: "Location" });
  const peopleIn = h("input", { type: "text", placeholder: "People (to see when they're free; they aren't invited)" });
  addressSuggest(peopleIn);
  const availBox = h("div", { class: "avail-box" });
  const showAvail = () => {
    if (!peopleIn.value.trim()) { availBox.replaceChildren(); return; }
    const s = at(sDate, sTime), e = at(eDate, eTime);
    const day = new Date(s); day.setHours(0, 0, 0, 0);
    availBox.replaceChildren(availability({ emails: peopleIn.value, start: day, days: 3, mark: allDay.checked ? null : [s / 1000, e / 1000],
      onPick: (t) => { const d = new Date(t * 1000); sDate.value = isoDate(d); sTime.value = hhmm(d); sDate.onchange(); showAvail(); } }));
  };
  peopleIn.addEventListener("change", showAvail);
  const notesIn = h("textarea", { rows: 4, placeholder: "Notes" }); notesIn.value = notes;
  const alertSel = h("select", {}, [["0", "No alert"], ["10", "10 minutes before"], ["30", "30 minutes before"], ["60", "1 hour before"], ["1440", "1 day before"]]
    .map(([v, l]) => h("option", { value: v, selected: v === "30" }, l)));
  const err = h("div", { class: "error" });
  allDay.onchange = () => { sTime.style.display = eTime.style.display = allDay.checked ? "none" : ""; };
  // moving the start keeps the length
  let len = +end - +start;
  const at = (d, t) => new Date(`${d.value}T${t.value || "00:00"}`);
  sDate.onchange = sTime.onchange = () => { const s = at(sDate, sTime), e = new Date(+s + len); eDate.value = isoDate(e); eTime.value = hhmm(e); if (peopleIn.value.trim()) showAvail(); };
  eDate.onchange = eTime.onchange = () => { len = Math.max(0, at(eDate, eTime) - at(sDate, sTime)); };
  const saveBtn = h("button", { class: "btn primary", onclick: save }, "Save");
  const overlay = h("div", { class: "overlay", onclick: (ev) => { if (ev.target === overlay) overlay.remove(); } }, h("div", { class: "modal small" },
    h("div", { class: "modal-head" }, h("h3", {}, "New event"), h("button", { class: "icon-btn", onclick: () => overlay.remove() }, icon("close"))),
    h("div", { class: "modal-body ev-form" }, titleIn,
      h("div", { class: "crow" }, h("span", {}, "Starts"), sDate, sTime),
      h("div", { class: "crow" }, h("span", {}, "Ends"), eDate, eTime),
      h("label", { class: "check" }, allDay, "All day"),
      h("div", { class: "crow" }, h("span", {}, "Calendar"), calSel),
      locIn, peopleIn, availBox, notesIn,
      h("div", { class: "crow" }, h("span", {}, "Alert"), alertSel)),
    h("div", { class: "modal-foot" }, err, h("div", { class: "spacer" }), h("button", { class: "btn", onclick: () => overlay.remove() }, "Cancel"), saveBtn)));
  document.body.append(overlay);
  titleIn.focus();
  overlay.addEventListener("keydown", (e) => { if (e.key === "Escape") overlay.remove(); if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) save(); });
  async function save() {
    err.textContent = "";
    const b = { title: titleIn.value, calendar: calSel.value, all_day: allDay.checked, location: locIn.value, notes: notesIn.value, alert: alertSel.value };
    if (allDay.checked) Object.assign(b, { start_date: sDate.value, end_date: eDate.value });
    else Object.assign(b, { start: at(sDate, sTime) / 1000, end: at(eDate, eTime) / 1000 });
    saveBtn.disabled = true;
    try {
      await api("POST", "/api/calendar/view/events", b);
      overlay.remove(); toast(`Added to ${calSel.selectedOptions[0]?.textContent || "your calendar"}`);
      if (S.app === "calendar") loadCal();
    } catch (e) { err.textContent = e.message; saveBtn.disabled = false; }
  }
}

// ------------------------------------------------------------------ screening
// The review panel (/api/screening): mail to score, blue (real mail, Inbox) or purple (junk), and events the
// calendar agent added. A mail card is coloured by where the mail is now and says nothing about who moved it; the
// user's score is the ground truth (the mail goes there, MailHub learns). As on the iPhone: drag a mail card right
// for real mail, left for junk; a calendar card right to keep it, left to undo it; drag all the way to do it at
// once, several at the same time on touch screens. With a mouse, the buttons do the same, and ticked cards can be
// done together.
const SCR = { items: [], filter: localStorage.scrFilter || "open", sel: new Set(), loaded: false, error: "", rows: new Map() };
let $scr, $scrList, $scrBar;

function scrShown() { return SCR.filter === "open" ? SCR.items.filter((i) => i.state === "open") : SCR.items; }

function setScrBadge() {
  const n = SCR.items.filter((i) => i.state === "open").length;
  const b = $rail?.querySelector('[data-app="screening"] .rail-badge');
  if (b) { b.textContent = n > 99 ? "99+" : n; b.style.display = n ? "" : "none"; }
}

async function loadScreening() {
  try {
    const r = await api("GET", "/api/screening");
    SCR.items = r.items; SCR.loaded = true; SCR.error = "";
    const keys = new Set(SCR.items.map((i) => i.key));
    SCR.sel = new Set([...SCR.sel].filter((k) => keys.has(k)));
  } catch (e) { SCR.error = e.message; SCR.loaded = true; }
  setScrBadge();
  if (S.app === "screening") renderScreening();
}

function buildScreening() {
  const seg = h("div", { class: "seg" }, [["open", "To review"], ["all", "All"]].map(([v, label]) =>
    h("button", { class: "btn" + (SCR.filter === v ? " on" : ""), onclick: () => { SCR.filter = v; localStorage.scrFilter = v; renderScreening(); } }, label)));
  $scrBar = h("div", { class: "scr-bulk" });
  $scrList = h("div", { class: "scr-list" });
  $scr = h("div", { class: "scr" },
    h("div", { class: "cal-head" }, h("h2", {}, "Screening"), seg, h("div", { class: "spacer" }),
      h("button", { class: "icon-btn", title: "Refresh", onclick: () => loadScreening() }, icon("refresh"))),
    h("div", { class: "scr-scroll" }, h("div", { class: "scr-inner" }, $scrBar, $scrList,
      h("p", { class: "help scr-foot" }, "Mail: drag right for real mail (blue, Inbox), left for junk (purple). Calendar: drag right to keep, left to undo. ",
        "Drag all the way to do it at once; on a touch screen you can drag several at the same time. With a mouse, use the buttons, or tick cards to do them together. MailHub learns from every choice."))));
  return $scr;
}

function renderScreening() {
  if (!$scr) return;
  $scr.querySelectorAll(".cal-head .seg .btn").forEach((b, i) => b.classList.toggle("on", ["open", "all"][i] === SCR.filter));
  const shown = scrShown();
  SCR.rows.clear();
  if (!SCR.loaded) $scrList.replaceChildren(h("div", { class: "cal-empty" }, "Loading…"));
  else if (SCR.error && !SCR.items.length) $scrList.replaceChildren(h("div", { class: "cal-empty" }, "Can't load: " + SCR.error));
  else if (!shown.length) $scrList.replaceChildren(h("div", { class: "cal-empty" },
    h("div", { class: "scr-done" }, icon("shield")), h("b", {}, SCR.filter === "open" ? "All reviewed" : "Nothing yet"),
    h("div", { class: "help" }, "Mail to score and calendar additions from the last two weeks show here.")));
  else $scrList.replaceChildren(...shown.map((it) => { const r = scrRow(it); SCR.rows.set(it.key, r); return r; }));
  renderScrBulk();
}

function renderScrBulk() {
  const picked = SCR.items.filter((i) => SCR.sel.has(i.key) && i.state === "open");
  const mail = picked.filter((i) => i.kind === "mail"), cal = picked.filter((i) => i.kind !== "mail");
  $scrBar.classList.toggle("on", picked.length > 0);
  $scrBar.replaceChildren(...(picked.length ? [
    h("span", {}, `${picked.length} selected`), h("div", { class: "spacer" }),
    ...(mail.length ? [
      h("button", { class: "btn real", onclick: () => mail.forEach((i) => scrAct("real", i)) }, icon("inbox"), " Real mail"),
      h("button", { class: "btn junk", onclick: () => mail.forEach((i) => scrAct("junk", i)) }, icon("junk"), " Junk")] : []),
    ...(cal.length ? [
      h("button", { class: "btn keep", onclick: () => cal.forEach((i) => scrAct("keep", i)) }, icon("check"), " Keep"),
      h("button", { class: "btn undo", onclick: () => cal.forEach((i) => scrAct("revert", i)) }, icon("undo"), " Not relevant")] : []),
    h("button", { class: "btn", onclick: () => { SCR.sel.clear(); renderScreening(); } }, "Clear")] : []));
}

const SCR_BLUE = "#4c8dff", SCR_PURPLE = "#a46cf5";   // real mail (Inbox) and junk
const SCR_KIND = (it) => it.kind === "calendar" ? ["calendar", "#46a758"]
  : it.place === "junk" ? ["junk", SCR_PURPLE] : ["inbox", SCR_BLUE];

function relTime(ts) {
  const s = ts - Date.now() / 1000, a = Math.abs(s);
  const rt = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  if (a < 3600) return rt.format(Math.round(s / 60), "minute");
  if (a < 86400) return rt.format(Math.round(s / 3600), "hour");
  return rt.format(Math.round(s / 86400), "day");
}

// a mail to score: coloured by where it is now; the two choices are always there (a choice can be changed)
function scrMailCard(it) {
  const [ic, tint] = SCR_KIND(it);
  const open = it.state === "open";
  const title = h("div", { class: "scr-title" + (it.message_id ? " link" : "") }, it.title);
  if (it.message_id) title.addEventListener("click", () => { setApp("mail"); S.sel = new Set([it.message_id]); openMessage(it.message_id, true); });
  const tick = open ? h("input", { type: "checkbox", class: "scr-tick", title: "Select", checked: SCR.sel.has(it.key) || null,
    onchange: (e) => { e.target.checked ? SCR.sel.add(it.key) : SCR.sel.delete(it.key); renderScrBulk(); } }) : h("span", { class: "scr-tick" });
  return h("div", { class: "scr-card mail " + (it.place === "junk" ? "junk" : "real") + (open ? "" : " done") },
    tick,
    h("div", { class: "scr-ic", style: { color: tint, background: `color-mix(in srgb, ${tint} 18%, transparent)` } }, icon(ic)),
    h("div", { class: "scr-body" },
      h("div", { class: "scr-top" }, h("span", { class: "scr-sum", style: { color: tint } }, it.place === "junk" ? "Junk" : "Inbox"),
        h("div", { class: "spacer" }), it.when ? h("span", { class: "scr-when" }, relTime(it.when)) : null),
      title,
      it.from ? h("div", { class: "scr-from" }, it.from) : null),
    h("div", { class: "scr-acts" + (open ? "" : " shown") },
      h("button", { class: "btn real" + (it.choice === "real" ? " on" : ""), onclick: () => scrAct("real", it) }, icon("inbox"), " Real mail"),
      h("button", { class: "btn junk" + (it.choice === "junk" ? " on" : ""), onclick: () => scrAct("junk", it) }, icon("junk"), " Junk")));
}

function scrCard(it) {
  if (it.kind === "mail") return scrMailCard(it);
  const [ic, tint] = SCR_KIND(it);
  const open = it.state === "open";
  const title = h("div", { class: "scr-title" + (it.message_id ? " link" : "") }, it.title);
  if (it.message_id) title.addEventListener("click", () => { setApp("mail"); S.sel = new Set([it.message_id]); openMessage(it.message_id, true); });
  const tick = open ? h("input", { type: "checkbox", class: "scr-tick", title: "Select", checked: SCR.sel.has(it.key) || null,
    onchange: (e) => { e.target.checked ? SCR.sel.add(it.key) : SCR.sel.delete(it.key); renderScrBulk(); } }) : h("span", { class: "scr-tick" });
  return h("div", { class: "scr-card" + (open ? "" : " done") },
    tick,
    h("div", { class: "scr-ic", style: { color: tint, background: `color-mix(in srgb, ${tint} 16%, transparent)` } }, icon(ic)),
    h("div", { class: "scr-body" },
      h("div", { class: "scr-top" }, h("span", { class: "scr-sum", style: { color: tint } }, it.summary), h("div", { class: "spacer" }),
        it.when ? h("span", { class: "scr-when" }, relTime(it.when)) : null),
      title,
      it.from ? h("div", { class: "scr-from" }, it.from) : null,
      it.start ? h("div", { class: "scr-from" }, icon("calendar"), " ", new Date(it.start * 1000).toLocaleString(undefined, { dateStyle: "medium", ...(it.all_day ? {} : { timeStyle: "short" }) })) : null,
      it.reason ? h("div", { class: "scr-reason" }, it.reason) : null,
      open ? null : h("div", { class: "scr-state " + it.state }, icon(it.state === "kept" ? "check" : "undo"), it.state === "kept" ? " Kept" : " Reverted")),
    h("div", { class: "scr-acts" }, open
      ? [h("button", { class: "btn keep", onclick: () => scrAct("keep", it) }, icon("check"), " ", it.keep_label),
         h("button", { class: "btn undo", onclick: () => scrAct("revert", it) }, icon("undo"), " ", it.revert_label)]
      : it.can_reopen !== false ? [h("button", { class: "btn", onclick: () => scrAct("reopen", it) }, icon("undo"), " Undo")] : []));
}

// one card with its drag-to-act layer; every row tracks its own pointer, so several can be dragged at once
function scrRow(it) {
  const open = it.state === "open";
  let left, right;
  if (it.kind === "mail") {
    left = { label: "Real mail", ic: "inbox", cls: "real", run: () => scrAct("real", it) };
    right = { label: "Junk", ic: "junk", cls: "junk", run: () => scrAct("junk", it) };
  } else {
    left = open ? { label: it.keep_label, ic: "check", cls: "keep", run: () => scrAct("keep", it) }
      : it.can_reopen !== false ? { label: "Undo", ic: "undo", cls: "plain", run: () => scrAct("reopen", it) } : null;
    right = open ? { label: it.revert_label, ic: "undo", cls: "undo", run: () => scrAct("revert", it) } : left;
  }
  const under = h("div", { class: "scr-under" },
    h("div", { class: "side l " + (left?.cls || "") }, left ? [icon(left.ic), h("span", {}, left.label)] : null),
    h("div", { class: "side r " + (right?.cls || "") }, right ? [h("span", {}, right.label), icon(right.ic)] : null));
  const card = scrCard(it);
  const row = h("div", { class: "scr-row" }, under, card);
  const BTN = 110, FULL = 0.42;
  let id = null, x0 = 0, y0 = 0, base = 0, off = 0, dragging = false, armed = false;
  const place = (x, animate) => { off = x; card.style.transition = animate ? "transform .26s cubic-bezier(.2,.8,.2,1)" : "none"; card.style.transform = `translateX(${x}px)`;
    under.classList.toggle("show-l", x > 0); under.classList.toggle("show-r", x < 0); };
  const setArmed = (a) => { if (a !== armed) { armed = a; under.classList.toggle("armed", a); if (a && navigator.vibrate) navigator.vibrate(8); } };
  card.addEventListener("pointerdown", (e) => {
    if (id !== null || e.button > 0 || e.target.closest("button, input, a, .scr-title.link")) return;
    id = e.pointerId; x0 = e.clientX; y0 = e.clientY; base = off; dragging = false;
  });
  card.addEventListener("pointermove", (e) => {
    if (e.pointerId !== id) return;
    const dx = e.clientX - x0, dy = e.clientY - y0;
    if (!dragging) {
      if (Math.abs(dx) < 8) return;
      if (Math.abs(dx) < Math.abs(dy) * 1.2) { id = null; return; } // a vertical move: let the page scroll
      dragging = true; card.setPointerCapture(id); row.classList.add("dragging");
    }
    let x = base + dx;
    if ((x > 0 && !left) || (x < 0 && !right)) x = x / 6; // nothing that way: rubber band
    const w = row.clientWidth;
    place(x, false);
    setArmed(Math.abs(x) > w * FULL && !!(x > 0 ? left : right));
  });
  const end = (e) => {
    if (e.pointerId !== id) return;
    id = null; row.classList.remove("dragging");
    if (!dragging) return;
    dragging = false;
    const act = off > 0 ? left : right;
    if (armed && act) { setArmed(false); place(Math.sign(off) * row.clientWidth, true); setTimeout(() => act.run(), 200); return; }
    setArmed(false);
    place(Math.abs(off) > 60 && act ? Math.sign(off) * BTN : 0, true);
  };
  card.addEventListener("pointerup", end);
  card.addEventListener("pointercancel", end);
  // a drag that stopped half way shows the action as a button
  under.addEventListener("click", (e) => { const side = e.target.closest(".side"); if (!side || !off) return;
    (side.classList.contains("l") ? left : right)?.run(); });
  card.addEventListener("click", () => { if (off && !dragging) place(0, true); });
  return row;
}

async function scrAct(action, it) {
  const old = { state: it.state, choice: it.choice, place: it.place };
  if (it.kind === "mail") { it.state = "done"; it.choice = action; it.place = action === "real" ? "inbox" : "junk"; }
  else it.state = action === "keep" ? "kept" : action === "revert" ? "reverted" : "open";
  SCR.sel.delete(it.key);
  scrUpdateRow(it);
  setScrBadge();
  try {
    await api("POST", `/api/screening/${action}`, { key: it.key });
    if (it.kind === "mail") { loadFolders(); if (S.app === "mail") loadList(); }
  } catch (e) {
    Object.assign(it, old); scrUpdateRow(it); setScrBadge(); fail(e);
  }
}

// only this row changes: other rows may be mid-drag
function scrUpdateRow(it) {
  const row = SCR.rows.get(it.key);
  if (!row) return;
  if (SCR.filter === "open" && it.state !== "open") {
    row.style.height = row.offsetHeight + "px";
    requestAnimationFrame(() => { row.classList.add("leaving"); row.style.height = "0px"; });
    setTimeout(() => { row.remove(); SCR.rows.delete(it.key); if (!scrShown().length) renderScreening(); }, 300);
  } else {
    const fresh = scrRow(it);
    row.replaceWith(fresh); SCR.rows.set(it.key, fresh);
  }
  renderScrBulk();
}
