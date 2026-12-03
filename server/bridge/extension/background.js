/* MailHub Bridge (Thunderbird add-on).
 *
 * Connects out to the MailHub bridge over a WebSocket (MAILHUB.url, from config.js, which the
 * bridge writes with a shared secret when it builds this add-on) and answers its calls:
 *   bridge -> add-on   {id, method, params}
 *   add-on -> bridge   {id, result} | {id, error}
 *   add-on -> bridge   {event, data}        (new mail, read/flag changes, moves, deletes)
 * Only the methods in METHODS can be called. Message ids are Thunderbird's own: they don't
 * survive a Thunderbird restart, so the bridge tells clients when the add-on reconnects.
 */
"use strict";

const RECONNECT_MS = 3000;
let socket = null;

function folderOut(f) {
  if (!f) return null;
  const out = {
    id: f.id, accountId: f.accountId, name: f.name, path: f.path,
    specialUse: f.specialUse || [], isVirtual: !!f.isVirtual,
  };
  if (f.subFolders) out.subFolders = f.subFolders.map(folderOut);
  return out;
}

function headerOut(m) {
  return {
    id: m.id, headerMessageId: m.headerMessageId, date: m.date, author: m.author,
    recipients: m.recipients, ccList: m.ccList, bccList: m.bccList, subject: m.subject,
    read: !!m.read, flagged: !!m.flagged, junk: !!m.junk, tags: m.tags || [], size: m.size,
    new: !!m.new, folderId: m.folder ? m.folder.id : null, accountId: m.folder ? m.folder.accountId : null,
  };
}

function compactOut(m) {
  return {
    id: m.id, mid: m.headerMessageId, date: m.date ? new Date(m.date).getTime() : 0, author: m.author,
    to: m.recipients, cc: m.ccList, subject: m.subject, read: !!m.read, flagged: !!m.flagged, size: m.size,
  };
}

// a MessageList can be paged (100 per page): follow it to the end
async function allMessages(list) {
  const out = list.messages.slice();
  let id = list.id;
  while (id) {
    const page = await messenger.messages.continueList(id);
    out.push(...page.messages);
    id = page.id;
  }
  return out;
}

const moveWaiters = [];

function listOut(list) {
  return { listId: list.id || null, messages: list.messages.map(headerOut) };
}

async function fileToBase64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) {
    text += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(text);
}

function base64ToBytes(b64) {
  const text = atob(b64);
  const bytes = new Uint8Array(text.length);
  for (let i = 0; i < text.length; i++) bytes[i] = text.charCodeAt(i);
  return bytes;
}

const METHODS = {
  async ping() {
    const info = await browser.runtime.getBrowserInfo();
    return { addon: browser.runtime.getManifest().version, thunderbird: info.version };
  },

  async accounts() {
    const accounts = await messenger.accounts.list(true);
    return accounts.map(a => ({
      id: a.id, name: a.name, type: a.type, rootFolderId: a.rootFolder ? a.rootFolder.id : null,
      identities: (a.identities || []).map(i => ({ id: i.id, name: i.name, email: i.email, label: i.label })),
      folders: ((a.rootFolder && a.rootFolder.subFolders) || []).map(folderOut),
    }));
  },

  async folderInfo({ folderId }) {
    return await messenger.folders.getFolderInfo(folderId);
  },

  // first page of a folder, newest first; then more({listId}) until listId is null
  async list({ folderId, sortOrder }) {
    return listOut(await messenger.messages.list(folderId, { sortType: "date", sortOrder: sortOrder || "descending" }));
  },
  async more({ listId }) {
    return listOut(await messenger.messages.continueList(listId));
  },
  async abort({ listId }) {
    await messenger.messages.abortList(listId);
    return true;
  },
  // every message of a folder in one reply, compact: what MailHub needs to keep its copy in step
  async listAll({ folderId }) {
    const out = [];
    for (const m of await allMessages(await messenger.messages.list(folderId))) out.push(compactOut(m));
    return out;
  },
  // move and report the moved messages' new ids ({old id: new id}); Thunderbird gives them only in onMoved
  async moveIds({ ids, folderId }) {
    const want = new Set(ids);
    const map = {};
    let finish;
    const done = new Promise(resolve => { finish = resolve; });
    const waiter = (from, to) => {
      from.forEach((m, i) => {
        if (want.has(m.id) && to[i]) { map[m.id] = to[i].id; want.delete(m.id); }
      });
      if (!want.size) finish();
    };
    moveWaiters.push(waiter);
    try {
      await messenger.messages.move(ids, folderId);
      await Promise.race([done, new Promise(r => setTimeout(r, 15000))]);
    } finally {
      moveWaiters.splice(moveWaiters.indexOf(waiter), 1);
    }
    return map;
  },
  async createFolder({ parentId, name }) {
    return folderOut(await messenger.folders.create(parentId, name));
  },

  // queryInfo as in messenger.messages.query; dates as ISO strings
  async query({ query }) {
    const q = Object.assign({}, query || {});
    for (const k of ["fromDate", "toDate"]) if (q[k]) q[k] = new Date(q[k]);
    delete q.returnMessageListId;
    return listOut(await messenger.messages.query(q));
  },

  async header({ id }) {
    return headerOut(await messenger.messages.get(id));
  },
  async raw({ id }) {
    const file = await messenger.messages.getRaw(id, { data_format: "File" });
    return { base64: await fileToBase64(file) };
  },
  async full({ id }) {
    return await messenger.messages.getFull(id);
  },
  async attachments({ id }) {
    return (await messenger.messages.listAttachments(id)).map(a => ({
      partName: a.partName, name: a.name, contentType: a.contentType, size: a.size, contentId: a.contentId || null,
    }));
  },
  async attachment({ id, partName }) {
    const file = await messenger.messages.getAttachmentFile(id, partName);
    return { name: file.name, type: file.type, base64: await fileToBase64(file) };
  },

  async update({ ids, props }) {
    const allowed = {};
    for (const k of ["read", "flagged", "junk", "tags"]) if (k in (props || {})) allowed[k] = props[k];
    for (const id of ids) await messenger.messages.update(id, allowed);
    return true;
  },
  async move({ ids, folderId }) {
    await messenger.messages.move(ids, folderId, { isUserAction: true });
    return true;
  },
  async copy({ ids, folderId }) {
    await messenger.messages.copy(ids, folderId, { isUserAction: true });
    return true;
  },
  async archive({ ids }) {
    await messenger.messages.archive(ids);
    return true;
  },
  async delete({ ids, permanently }) {
    await messenger.messages.delete(ids, { deletePermanently: !!permanently, isUserAction: true });
    return true;
  },

  // mode: "new" | "reply" | "forward"; details: ComposeDetails (identityId, to, cc, bcc, subject,
  // body or plainTextBody, isPlainText); prepend: text/HTML put above the quoted message.
  async send({ mode, messageId, type, details, prepend, attachments }) {
    const d = Object.assign({}, details || {});
    if (attachments && attachments.length) {
      d.attachments = attachments.map(a => ({
        file: new File([base64ToBytes(a.base64)], a.name, { type: a.type || "application/octet-stream" }),
      }));
    }
    let tab;
    if (mode === "reply") tab = await messenger.compose.beginReply(messageId, type || "replyToSender", d);
    else if (mode === "forward") tab = await messenger.compose.beginForward(messageId, type || "forwardInline", d);
    else tab = await messenger.compose.beginNew(d);
    try {
      if (prepend) {
        const cur = await messenger.compose.getComposeDetails(tab.id);
        if (cur.isPlainText) {
          await messenger.compose.setComposeDetails(tab.id, { plainTextBody: prepend + "\n\n" + (cur.plainTextBody || "") });
        } else {
          const body = cur.body || "<html><body></body></html>";
          const merged = /<body[^>]*>/i.test(body) ? body.replace(/<body[^>]*>/i, m => m + prepend) : prepend + body;
          await messenger.compose.setComposeDetails(tab.id, { body: merged });
        }
      }
      const sent = await messenger.compose.sendMessage(tab.id, { mode: "sendNow" });
      return { mode: sent.mode, headerMessageId: sent.headerMessageId || null };
    } catch (e) {
      try { await messenger.tabs.remove(tab.id); } catch (_) { /* already closed */ }
      throw e;
    }
  },
};

function emit(event, data) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ event, data }));
}

messenger.messages.onNewMailReceived.addListener(
  (folder, list) => emit("newMail", { folder: folderOut(folder), messages: list.messages.map(headerOut) }), true);
messenger.messages.onUpdated.addListener(
  (message, changed) => emit("updated", { message: headerOut(message), changed }));
messenger.messages.onMoved.addListener(async (fromList, toList) => {
  const from = await allMessages(fromList);
  const to = await allMessages(toList);
  for (const w of moveWaiters.slice()) w(from, to);
  emit("moved", { from: from.map(headerOut), to: to.map(headerOut) });
});
messenger.messages.onDeleted.addListener(
  list => emit("deleted", { messages: list.messages.map(headerOut) }));
messenger.folders.onFolderInfoChanged.addListener(
  (folder, info) => emit("folderInfo", { folder: folderOut(folder), info }));

function connect() {
  let ws;
  try {
    ws = new WebSocket(MAILHUB.url);
  } catch (e) {
    setTimeout(connect, RECONNECT_MS);
    return;
  }
  ws.onopen = () => {
    socket = ws;
    ws.send(JSON.stringify({ hello: MAILHUB.secret, addon: browser.runtime.getManifest().version }));
  };
  ws.onmessage = async ev => {
    let req;
    try { req = JSON.parse(ev.data); } catch (_) { return; }
    let reply;
    try {
      const fn = Object.prototype.hasOwnProperty.call(METHODS, req.method) ? METHODS[req.method] : null;
      if (!fn) throw new Error("unknown method: " + req.method);
      reply = { id: req.id, result: await fn(req.params || {}) };
    } catch (e) {
      reply = { id: req.id, error: String((e && e.message) || e) };
    }
    if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(reply));
  };
  ws.onclose = () => {
    if (socket === ws) socket = null;
    setTimeout(connect, RECONNECT_MS);
  };
  ws.onerror = () => { /* onclose follows */ };
}

connect();
