# MailHub: handoff for the next session

Written 2026-12-02 at the end of the session that designed MailHub and built its server side.
Read this file and `README.md` first, then `server/bridge/bridge.py` and
`server/bridge/extension/background.js`.

---

## 1. What the user wants

- The user **dislikes the Outlook desktop app** (classic Outlook) and **doesn't want to pay**
  for a mail client (eM Client was suggested and rejected for cost; Thunderbird on the desktop
  was mentioned as the free option).
- They don't want to run a mail *service* (no own domain mailboxes, no SMTP server). They want
  a client for their **existing accounts**.
- Decision (2026-12-02): **Thunderbird runs in Docker on their Unraid server** and holds every
  account. A **custom Windows app** fetches only from the server, through **their domain on
  Cloudflare**, so it works **on a laptop on any network**.
- Standing preferences from the DeskWidget work that apply here too:
  - Mail should look **exactly as designed**: "Replicate the email faithfully and don't remove
    elements" (said about a Chase banner, 2026-12-02).
  - Ask before anything that restarts things they're using, or that can't be undone.

## 2. The user's accounts

| Account | Kind | Notes |
|---|---|---|
| Gmail | IMAP | Folder names are in **Chinese** (`[Gmail]/重要` etc.). The user archives Gmail into a top-level **`Archive`** label (chosen because Outlook never listed `[Gmail]/所有邮件`). |
| Hotmail | Microsoft personal | Needs Microsoft sign-in (OAuth); basic passwords are off. |
| Outlook.com | Microsoft personal | Same. |
| Illinois | Microsoft 365 (Exchange), university | Has an `Archive` folder. Illinois OIT documents Thunderbird with OAuth2: IMAP `outlook.office365.com:993`, SMTP `smtp.office365.com:587`, user `NetID@illinois.edu`, so Thunderbird's app is allowed there. A self-registered app might not be: that's a main reason Thunderbird was chosen. |
| iCloud | Calendars (and possibly mail) | In Outlook it was calendars only. Thunderbird needs an app-specific password from account.apple.com. |

## 3. Architecture

```
Gmail, Hotmail, Outlook.com, Illinois, iCloud
        │   Thunderbird does sign-in (OAuth), sync, sending
        ▼
MailHub-Thunderbird   jlesage/thunderbird:latest (Thunderbird 151.0.1, Alpine)
        │   web GUI http://192.168.50.10:5800 (LAN only, NO password: never publish it)
        │   profile: /mnt/user/appdata/mailhub/thunderbird/profile
        │
        │   "MailHub Bridge" add-on (MV2, persistent background) connects OUT over WebSocket
        ▼   ws://172.17.0.1:8791/ext   (docker0 gateway only; shared secret)
MailHub-Bridge        local/mailhub-bridge:latest (python:3.12-slim + aiohttp)
        │   API on :8790, Bearer token on every route but /api/health
        ▼
Cloudflare tunnel     https://mail.jerry-joy.com → http://192.168.50.10:8790   (NOT SET UP YET)
        │   + Cloudflare Access (service token) in front
        ▼
MailHub for Windows   (NOT BUILT YET)
        ▼ (later)
DeskWidget            could read mail from MailHub instead of hidden Outlook
```

Why this shape:
- **Thunderbird solves OAuth.** A self-written sync engine (designed earlier in the session)
  would need its own Microsoft app registration, Google OAuth (testing-mode tokens expire
  weekly; publishing needs verification), and Illinois admin consent that may be refused.
- Thunderbird has **no API**, so the add-on is the bridge. It can't listen on a port, so it
  connects out to the bridge container, which serves HTTP.
- Nothing is stored twice: mail lives in Thunderbird's profile.

Options considered and rejected:
- Running a mail server (Mailcow, Stalwart…): not wanted, and deliverability is hard.
- Self-written IMAP/Graph sync engine: OAuth and Illinois problems (above).
- Self-hosted webmail (Roundcube, SnappyMail): same OAuth problems.
- Paid clients (eM Client, Mailbird, Spark): cost.
- Building the Windows client in Tk (DeskWidget's toolkit): too limited for a mail app.
  Recommended: **pywebview** (Edge WebView2) so mail renders natively and the UI is HTML/CSS.

## 4. Server facts (Unraid)

- Host `tower.local` = **192.168.50.10**, Unraid 7.3.1, 12 threads, 31 GB RAM.
- SSH: `root@192.168.50.10` with key `%USERPROFILE%\.ssh\deskwidget_unraid` and known-hosts file
  `%USERPROFILE%\.ssh\deskwidget_known_hosts` (use the IP: `tower.local` fails host-key
  verification because the known-hosts entry is under the IP).
  ```
  ssh -i ~/.ssh/deskwidget_unraid -o BatchMode=yes -o IdentitiesOnly=yes -o UserKnownHostsFile=~/.ssh/deskwidget_known_hosts root@192.168.50.10
  ```
- Appdata: `/mnt/user/appdata` (→ cache). Containers run as `99:100` (nobody:users).
- Unraid container templates: `/boot/config/plugins/dockerMan/templates-user/` (MailHub's two
  templates are installed there by `deploy.sh`, so the containers are editable in the Docker tab).
- docker0 is `172.17.0.1/16`. Containers on the default bridge reach the bridge's add-on port
  through it (verified with wget from the Thunderbird container).
- **Cloudflare:** a tunnel already runs: container `Unraid-Cloudflared-Tunnel`
  (`figro/unraid-cloudflared-tunnel`), **token-managed**, so public hostnames are added in the
  Cloudflare dashboard, not in a config file. Domain: **jerry-joy.com** (also used by
  `caddy-lan`, `cloud.jerry-joy.com` for Nextcloud).
- Ports in use to avoid: 5900/6080 (krusader), 8080, 8081, 8154, 8264-8267, 8765, 8989, 9999,
  11000, 11434/11435, 7282, 7878, 6767, 3478, 46495. MailHub uses **5800, 8790, 8791**.
- Other containers on the box: Nextcloud AIO, Immich, Plex, Stash, *arr, Ollama, Tdarr, etc.
  Don't touch them.

## 5. What's built (repo `C:\Users\Yikan\Documents\Tools\MailHub`, git, branch `main`)

| Path | What |
|---|---|
| `README.md` | Overview, setup steps for the user, API table, deploy |
| `deploy.py` | Tars `server/`, sends it over SSH to `/mnt/user/appdata/mailhub/src`, runs `deploy.sh` |
| `server/deploy.sh` | Installs templates, `user.js`, builds `local/mailhub-bridge`, recreates `MailHub-Bridge`, restarts Thunderbird only if the add-on or prefs changed |
| `server/my-MailHub-Thunderbird.xml` | Unraid template: port 5800, `/config`, `KEEP_APP_RUNNING=1`, `ENABLE_CJK_FONT=1` (Chinese), 1600x1000, `TZ=America/Chicago`, `--shm-size=512m` |
| `server/my-MailHub-Bridge.xml` | Unraid template: 8790, `172.17.0.1:8791`, `/data`, `/xpi` |
| `server/thunderbird-user.js` | `extensions.autoDisableScopes=0`, `xpinstall.signatures.required=false`, console-to-stdout debug prefs |
| `server/bridge/bridge.py` | The bridge (aiohttp). Two listeners: API 8790, add-on 8791 |
| `server/bridge/Dockerfile` | python:3.12-slim + aiohttp, runs as 99:100 |
| `server/bridge/extension/` | The Thunderbird add-on (`manifest.json`, `background.js`); `config.js` is generated |

Deploy from the MailHub folder (DeskWidget's venv has Python):
```powershell
..\DeskWidget\.venv\Scripts\python.exe deploy.py
```

### Bridge details
- On start: creates `/data/secrets.json` (mode 600) with `api_token` and `ext_secret` if
  missing; builds the add-on XPI with `config.js` = `{url: "ws://172.17.0.1:8791/ext", secret}`
  into `/xpi/mailhub-bridge@jerry-joy.com.xpi` (= the Thunderbird profile's `extensions/`),
  only when its content hash changed (`/data/xpi.sha256`).
- Add-on handshake: first WebSocket message `{hello: secret, addon: version}`, compared with
  `hmac.compare_digest`; wrong secret → close 4001. A new add-on connection replaces the old.
- RPC: bridge → add-on `{id, method, params}`, add-on → bridge `{id, result|error}`; events
  `{event, data}` are fanned out to `/api/events` subscribers. Call timeout 90 s; max message
  80 MB (base64 attachments).
- API (all but health need `Authorization: Bearer <api_token>`):
  - `GET /api/health` → `{ok: true}`
  - `GET /api/status` → `{connected, addon, thunderbird (version), since}`
  - `POST /api/call {method, params}` → `{result}`; allowed methods: `ping, accounts,
    folderInfo, list, more, abort, query, header, full, attachments, update, move, copy,
    archive, delete, send` (`raw` and `attachment` only through the byte routes below)
  - `GET /api/messages/{id}/raw` → `message/rfc822`
  - `GET /api/messages/{id}/parts/{part}` → the attachment bytes
  - `GET /api/events` (WebSocket) → `newMail`, `updated`, `moved`, `deleted`, `folderInfo`,
    `thunderbird {connected}` (sent on connect and when the add-on (re)connects)
  - Errors: 503 Thunderbird not connected, 504 timeout, 502 add-on error `{error}`, 401 token.

### Add-on methods (`background.js`)
- `accounts()` → `[{id, name, type, identities:[{id,name,email,label}], folders:[tree]}]`;
  folder = `{id, accountId, name, path, specialUse[], isVirtual, subFolders}`.
- `list({folderId, sortOrder})` → first page newest-first `{listId, messages}`; `more({listId})`
  until `listId` is null; `abort({listId})`.
- `query({query})`: `messages.query` fields (`fullText`, `body`, `author`, `subject`, `unread`,
  `flagged`, `folderId`, `accountId`, `fromDate`/`toDate` as ISO, `headerMessageId`,
  `messagesPerPage`…).
- Header shape: `{id, headerMessageId, date, author, recipients, ccList, bccList, subject,
  read, flagged, junk, tags, size, new, folderId, accountId}`.
- `full({id})` (MIME tree), `attachments({id})`, `update({ids, props:{read,flagged,junk,tags}})`,
  `move/copy({ids, folderId})`, `archive({ids})`, `delete({ids, permanently})`.
- `send({mode: new|reply|forward, messageId, type, details, prepend, attachments})`:
  `compose.beginNew/beginReply/beginForward` then `compose.sendMessage(tab, {mode:"sendNow"})`.
  `prepend` puts the user's text/HTML above the quoted original. Attachments as
  `{name, type, base64}`. On failure the compose tab is closed and the error returned.

### Verified (2026-12-02)
- Both containers run; the add-on is **active although unsigned** (Thunderbird 151 accepted it
  with `xpinstall.signatures.required=false`; `signedState 0`, `foreignInstall true`).
- On a brand-new profile Thunderbird **registered the add-on on its first start and ran it from
  the second** (first deploy didn't connect; after one more restart it did).
- The add-on connects; `/api/status` works; requests without the token get 401.
- API token stored in Windows Credential Manager: service `MailHub`, key `api_token` (read with
  `keyring.get_password("MailHub", "api_token")`; never print it).

### NOT verified yet (no accounts in Thunderbird at handoff)
- `accounts`, `list/more`, `query`, `full`, `raw`, attachments, update/move/archive/delete,
  send, and every event. `accounts` returned an empty list. Expect bugs; test each once accounts exist.
- Whether `messages.list(folderId, {sortType, sortOrder})` accepts those options in TB 151
  (docs say TB 148+). Whether `compose.sendMessage` works right after `beginNew` resolves or
  needs a wait for the compose window. Whether persistent MV2 background survives long idle.

## 6. Known API limits (Thunderbird 151)

- **Message ids are not stable**: they reset when Thunderbird restarts and change when a
  message moves. Keep `headerMessageId` to find a message again; reload lists when
  `/api/events` sends `thunderbird {connected: true}`.
- **No windowless send** in 151: `messages.sendMessage` arrives in TB 153. Until then sending
  opens a compose window in the server's Thunderbird for a moment.
- `messages.move` doesn't return new ids: use the `moved` event.
- Thunderbird has no stable **calendar** add-on API. Calendars (merged calendar in DeskWidget,
  iCloud calendars) are not covered yet; options: Thunderbird's experimental calendar API,
  or CalDAV/Graph directly from the bridge.
- Docs for these APIs: https://webextension-api.thunderbird.net/en/mv2/ (these are TB 161 docs;
  check "[Added in TB x]" notes against 151).

## 7. What's left, in order

1. **User signs in accounts** at http://192.168.50.10:5800 (☰ → Account Settings → Account
   Actions → Add Mail Account). Only the user can do sign-ins and passwords.
2. **Test the whole API on real data** (see "NOT verified"). Rules: read-only first; only
   reversible actions (mark read → unread, move → move back) and reverse them; **never send
   test mail** without the user's explicit OK; report what was changed and reverted.
3. **Cloudflare** (user does it in the dashboard, or with the user's explicit OK):
   - Zero Trust → Networks → Tunnels → the tunnel → Public hostnames: `mail.jerry-joy.com` →
     `http://192.168.50.10:8790` (WebSockets are on by default).
   - Zero Trust → Access → Applications → self-hosted `mail.jerry-joy.com`, policy **Service
     Auth** with a **service token**. The app sends `CF-Access-Client-Id` and
     `CF-Access-Client-Secret` headers plus the bridge's Bearer token (two layers).
   - Store the service token in Credential Manager (e.g. `MailHub` / `cf_access_id`,
     `cf_access_secret`), entered by the user in a dialog, never in files or output.
   - Never publish port 5800.
4. **Windows app** ("MailHub for Windows"), suggested design:
   - Python + **pywebview** (WebView2/Edge) with an HTML/CSS UI; package later (PyInstaller)
     so the laptop doesn't need the dev setup. pywebview isn't installed anywhere yet; give the
     project its own `.venv` (DeskWidget's venv is Python 3.14 and belongs to DeskWidget).
   - Three panes: accounts/folders, message list (paged with `list`/`more`), reading pane;
     compose/reply/forward; archive, delete, flag, read/unread, move; search (`query`);
     attachments (open/save); live updates from `/api/events`; unread counts (`folderInfo`).
   - Render mail **faithfully**: show the raw HTML in a sandboxed iframe/WebView with scripts
     blocked by a Content-Security-Policy (no scripts, frames or plugins; images, styles, fonts
     allowed), `cid:` images inlined from the message's parts. Remote images load (as Outlook
     with pictures on), but skip 1-3 px tracking pixels.
   - Server URL configurable: LAN (`http://192.168.50.10:8790`) or `https://mail.jerry-joy.com`;
     maybe try LAN first.
   - Offer Undo for archive/delete/move (move back by `headerMessageId`).
   - Windows rules carried over from DeskWidget: **no console windows ever** (every subprocess
     with `creationflags=0x08000000`), secrets only in Credential Manager.
5. **DeskWidget** (separate project at `C:\Users\Yikan\Documents\Tools\DeskWidget`): later, its
   mail card could read from MailHub instead of hidden Outlook (COM), which would let Outlook
   retire. DeskWidget's calendar still needs Outlook or a replacement first. Don't change
   DeskWidget without the user asking; other sessions work on it at the same time (read its
   `AGENTS.md` first).

## 8. Context from DeskWidget that matters here

- DeskWidget (desktop widget, Tk) currently gets mail and calendars from **Outlook via COM**,
  running Outlook hidden when it's closed. It already has: mail hover popup that renders HTML
  through headless Edge (`deskwidget/services/mail_render.py`: CSP blocks scripts, cid: inlined,
  tracking pixels blanked, `--force-device-scale-factor`), HTML-to-text (`services/mail_html.py`),
  archive/delete/mark-read with Undo. Reusable ideas for the Windows app.
- Gmail via Outlook syncs the Inbox 5-25 min late (Outlook's IMAP schedule; the user set
  Send/Receive to 1 minute). Thunderbird with IMAP IDLE should be much faster: worth checking.
- iCloud's Outlook add-in shows a "Custom UI Runtime Error … TabFolder" dialog at Outlook start;
  DeskWidget auto-closes it. Irrelevant once Outlook is gone.

## 9. Working notes for the next session

- Windows 11, PowerShell scripts (`.ps1`) are blocked by policy; use `python` or `.cmd`.
- Bash heredocs with lots of quotes broke in this environment: write code files with the
  editor/Write tool.
- `git`: MailHub has its own repo (`main`, no remote). `.gitattributes` forces LF (deploy.sh
  runs on Linux). Don't commit `secrets.json` or anything with a token.
- Never print the API token, ext secret, or Cloudflare tokens (including in test output).
  Read the server's `secrets.json` only by piping it straight into `keyring.set_password`.
- The built-in browser pane needs the user's approval to open `http://192.168.50.10:5800`; it
  wasn't granted (user was away). Thunderbird's console goes to `docker logs MailHub-Thunderbird`
  (debug prefs are on in `thunderbird-user.js`).
- Restarting `MailHub-Thunderbird` interrupts the user if they're using its web GUI: ask first
  once they're using it.
