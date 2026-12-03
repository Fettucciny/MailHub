# MailHub: handoff for the next session

Updated 2026-12-02 (second session). Read this, `PLAN.md` and `README.md` first.

## 1. What the user wants

- Their own household mail system. Accounts: **Gmail, Outlook.com/Hotmail, Illinois (Microsoft
  365), QQ Mail** (+ iCloud possible). They dislike the Outlook app and won't pay for a client.
- **Several household members**, each with their own MailHub login and their own mail accounts;
  nobody sees anyone else's mail.
- A **spam filter better than Gmail/Outlook's** (they misfile real mail), running on the server's
  GPU, acting **automatically** (user's choice) with Undo.
- **Web GUI + apps for Windows, macOS and iOS**. No Mac: mac/iOS builds run on GitHub Actions.
  iOS is sideloaded with **Sideloadly** on a free Apple ID (one slot left); a paid developer account
  only if needed later.
- Standing preferences: mail must look **exactly as designed** (don't strip elements); ask before
  anything irreversible or that restarts things they use; never send test mail from real accounts.
- The user follows progress from another device: never block on a UI tool that may wait for a
  permission prompt (a browser-pane call hung for 6 hours once). Use time-limited headless Edge
  (`tools/shot.sh`) to look at the GUI.

## 2. Architecture (decided 2026-12-02: own server, not Thunderbird)

| Piece | Where | Notes |
|---|---|---|
| `MailHub-Server` | `server/core` → image `local/mailhub-server`, port **8793**→8080, data `/mnt/user/appdata/mailhub/server` | aiohttp + imapclient + SQLite (WAL, FTS5 trigram). Web GUI is static files in `server/core/web` |
| `MailHub-Spam` | `server/spam` → `local/mailhub-spam` (7.5 GB, torch cu126), `172.17.0.1:8794`, `--runtime=nvidia`, GPU `GPU-64dee857-…` | `intfloat/multilingual-e5-small` fp16, ~360 MB VRAM. `POST /embed {texts}` |
| Thunderbird + bridge | `MailHub-Thunderbird` (**https**://…:5800, web login `mailhub`, password set by the user with `webauth-user`), `MailHub-Bridge` (API `172.17.0.1:8790`, add-on link `172.17.0.1:8791`) | **Illinois blocks MailHub's own app (admin approval), allows Thunderbird.** MailHub reads such accounts through the bridge: account kind `thunderbird` (`tb_sync.py`). Deploy targets `thunderbird` (recreates the container) and `bridge` (add-on; restarts Thunderbird when it changed: don't while the user is signing in there) |
| Desktop apps | `apps/desktop` (Tauri 2) | Loads the server's web GUI; tray, notifications, badge; capability `remote.urls` lists the allowed server URLs |
| iOS app | `apps/ios` (SwiftUI + WKWebView, XcodeGen) | Unsigned build in CI → Sideloadly. JS bridge `webkit.messageHandlers.mailhub`; background refresh with the session cookie as Bearer |
| Builds | `.github/workflows/apps.yml` | Needs the repo on GitHub (not created yet: ask the user) |

Ollama on the server has `OLLAMA_MAX_LOADED_MODELS=1` and serves another project's 7B models, so
the spam filter doesn't use it (it would evict their model).

### Server code (`server/core/mailhub`)

- `main.py`: routes, auth middleware (cookie `mh_session` or `Authorization: Bearer <same token>`;
  every non-GET needs header `X-MailHub: 1` unless Bearer = CSRF guard), households, accounts,
  lists, message view, actions + Undo, send, spam log, WebSocket `/api/events`.
- `imap_sync.py`: one `AccountWorker` thread per account (all IMAP for that account on that thread;
  web handlers queue calls with `worker.call(fn, ...)`), plus an `Idler` thread doing IMAP IDLE on
  the Inbox. Polls: Inbox 2 min (fallback), Junk 3 min, others 10 min, folder list 30 min.
  Bodies of the last 30 days are cached to `/data/cache/<account>/<msg id>.eml` (search + spam).
  Moves keep the DB row id (new UID found by Message-ID), so the UI's ids are stable.
- `spam.py`: per-user logistic regression on [embedding, sender features]; rescue/junk rules in
  `_decide`; training hourly or after 50 new labels; `spam_log` + Undo (Undo adds a label).
- `mime.py`: header parsing, display HTML (scripts removed, CSP `script-src 'none'`, cid: → API,
  1-3 px pixels removed), reply/forward quotes.
- `msoauth.py`: Microsoft device-code flow, public client (no secret), refresh tokens encrypted.
  Client id is the `ms_client_id` setting (admin, Settings → Server). See `SETUP-MICROSOFT.md`.
- `security.py`: Fernet vault (`/data/master.key`), scrypt passwords, login throttle, LAN check
  (first admin only from LAN), `tls_context` (test hosts may skip verification via
  `MAILHUB_TEST_INSECURE_HOSTS`, set only on the test container).
- `docker kill -s USR1 MailHub-Server` dumps all threads into the log (faulthandler).
- `events.py` + `caldav.py`: the **calendar agent** (user asked 2026-12-02: meetings and reservations into their
  **iCloud** calendar, text model **loaded on demand**). Per user `user_calendar` (CalDAV server, Apple ID,
  app-specific password sealed in the vault, chosen calendar). `SpamFilter.after_bodies` → `calendar.consider`
  → one background thread: `.ics` parts (clean VEVENT copy, original UID, **no ORGANIZER/ATTENDEE** so iCloud
  never sends invites; METHOD:CANCEL removes) → schema.org JSON-LD reservations → else, if booking words AND
  e5 similarity to `_PROTOTYPES` ≥ `SIM_MIN` (0.815, calibrated on real mail: ~4 mails/day), the text model
  (`MailHub-Spam` `/generate`). Results in `cal_events` (Undo = status `removed`, never re-added), processed
  ids in `cal_seen`. Model unavailable (503: GPU busy/downloading) → retry in 10 min. Max 40 model reads/hour.
- `risk.py`: **phishing check** per message (`messages.risk`, `risk_note`; computed after the spam decision,
  backfilled once for cached recent mail at start). ≥ `SUSPICIOUS` (3): reader banner, links rewritten to
  `data-blocked-href` (`/body?links=1` enables), attachment download confirm, and the calendar agent **never
  reads it** (`Suspicious`, 409 on the manual button). Text aimed at AI assistants (`_INJECTION`, EN+ZH) adds 3
  even for known senders. Agent hardening: email wrapped as untrusted data in the prompt, JSON-only output,
  `clean_text` strips links (except meeting hosts) from everything that goes into the calendar. Verified: the
  model itself DOES follow an injected "add a meeting with this link" (probe 2026-12-02), so these layers matter.
- `MailHub-Spam` also serves `/generate`: **Qwen/Qwen3-4B-Instruct-2507** (Apache-2.0), 4-bit nf4 via
  bitsandbytes, weights in `appdata/mailhub/models` (`/llm`, 7.6 GB download at first start), ~2.7 GB VRAM,
  loads in ~11 s, unloads after 5 min idle, refuses (503) when < 3.5 GB GPU memory is free. Needs `gcc` in the
  image (Triton compiles kernels) and `HOME=/tmp`.
- `tb_sync.py`: `ThunderbirdWorker(AccountWorker)` for kind `thunderbird` (`accounts.imap_host` = Thunderbird's
  account id, e.g. `account3`). Talks to the bridge (`MAILHUB_BRIDGE_URL`, token from the bridge's
  `secrets.json` mounted read-only at `/bridge`). Thunderbird message ids change on restart and on moves, so
  `uid` holds the current id and folders are reconciled by Message-ID (`_reconcile`: full `listAll` when
  counts differ, after events, on Thunderbird reconnect, every 30 min). Moves use the add-on's `moveIds`,
  which returns new ids from `onMoved`; a stale id → re-list that folder and retry once. Push: the bridge's
  `/api/events` (`EventListener`). Sending: `compose.beginNew/beginReply` + `sendMessage` in Thunderbird
  (a compose window flashes on the server's Thunderbird); a send that times out is **not** retried.
  Admin-only (`/api/thunderbird/accounts`, `/api/accounts/thunderbird`); one MailHub account per
  Thunderbird account. Thunderbird prefs (`server/thunderbird-user.js`): all folders checked, no
  subscription filter, junk filter off, single Archive folder, no default-client dialog.

## 3. Testing (never against real mail)

- Calendar agent rules added 2026-12-03 (`events.py`): events the text model reads are kept only when it says
  `"personal": true` (newsletters listed 7 open-to-all events in one scan); alerts only for the user's own
  meetings/appointments (`_alert`), everything else gets `VALARM ACTION:NONE` (else iCloud/iOS add the default
  alert); "Not relevant" feedback in `cal_feedback` (sender rule for non-personal mail, plus e5 similarity of
  "title (kind, from sender: subject)": 0.87, or 0.92 for personal mail; calibration in the code comment).
  API: `GET /api/calendar/events?message_id=`, `POST /api/calendar/events/{id}/irrelevant|relevant`.
  DeskWidget's calendar popup uses these (its `services/mailhub.py`).
- `bash tools/test_reset.sh` first builds `local/mailhub-server:test` from this folder (`deploy.py test`), so tests
  run the code you're working on; before 2026-12-03 they ran the last *deployed* image.
- `bash tools/test_reset.sh`: recreates `MailHub-Test` (:8795, data `/mnt/user/appdata/mailhub/test`,
  DEBUG log) and restarts `MailHub-TestMail` (GreenMail 2.1.2: users `alice@test.local`/`alicepw1`,
  `bob@test.local`/`bobpw123`; IMAPS 3993, SMTPS 3465, SMTP 3025, bound to 172.17.0.1), then seeds it.
- `python tools/api_test.py`: 37 end-to-end checks (setup, CSRF, sync, paging, display safety,
  Chinese search, flags, archive/undo, send, push latency < 10 s, spam rescue/undo, isolation).
  All passed 2026-12-02.
- `tools/test_seed_extra.py`: a rich HTML mail (inline image, attachment).
- `tools/shot.sh out.png [W,H] [then]`: headless-Edge screenshot of the test GUI, signed in as alice
  through `tools/testweb/testlogin.html` (mounted only into the test container at `/static/test/`).
  `then` = URL-encoded hash, e.g. `%23m%3D44` (open message 44), `%23settings%3Dspam`.
  Headless Edge won't go narrower than ~500 px; use `tools/testweb/measure.html` for phone widths.
- Thunderbird path: `bash tools/test_tb.sh` (after `test_reset.sh`) creates `MailHub-TestTB` (Thunderbird
  signed in to GreenMail as alice via prefs), `MailHub-TestBridge` (172.17.0.1:8780/8781) and points
  `MailHub-Test` at it. Thunderbird asks for alice's password once: `docker exec MailHub-TestTB apk add
  xdotool imagemagick`, then type it into the dialog with xdotool and tick "remember" (screenshots:
  `import -window root`). Then `python tools/tb_test.py`: 26 checks (sync, body, search, flags and
  moves reaching GreenMail, undo, new mail, send/reply, Thunderbird restart, admin-only). All passed
  2026-12-02. The test profile's SMTP uses no auth (`authMethod 1`) and fcc to the IMAP Sent.
- Calendar + phishing: `bash tools/test_reset.sh && python tools/cal_test.py` (starts a throwaway Radicale
  CalDAV server `MailHub-TestCal` on 172.17.0.1:5232; seeds an Exchange-style invite + cancel, a JSON-LD
  restaurant booking, a plain-text hotel, a Chinese 组会 notice, a promotion and a phishing mail with an
  injected AI instruction). Uses the real GPU service.
- Test containers can stay; remove with `docker rm -f MailHub-Test MailHub-TestMail MailHub-TestTB MailHub-TestBridge`.

## 4. Server facts (Unraid)

- `tower.local` = **192.168.50.10**, Unraid 7.3.1, 12 threads, 31 GB RAM, Quadro RTX 4000 8 GB.
- SSH: `ssh -i ~/.ssh/deskwidget_unraid -o BatchMode=yes -o IdentitiesOnly=yes -o UserKnownHostsFile=~/.ssh/deskwidget_known_hosts root@192.168.50.10`
  (use the IP: the known-hosts entry is under it).
- Deploy: `..\DeskWidget\.venv\Scripts\python.exe deploy.py [server] [spam] [bridge]` (tars `server/`
  to `/mnt/user/appdata/mailhub/src`, runs `server/deploy.sh`; templates go to
  `/boot/config/plugins/dockerMan/templates-user/` so containers show in Unraid's Docker tab).
- Ports in use elsewhere: 5900/6080, 8080, 8081, 8154, 8264-8267, 8765, 8989, 9999, 11000,
  11434/11435, 7282, 7878, 6767, 3478, 46495. MailHub: 5800, 8790, 8791 (old), **8793**, 8794
  (docker net), 8795 (test), 3993/3465/3025 (test, docker net).
- Cloudflare tunnel container `Unraid-Cloudflared-Tunnel` is token-managed: hostnames are added in
  the dashboard (`SETUP-CLOUDFLARE.md`). Domain jerry-joy.com.
- Unraid starts containers at boot only from `/var/lib/docker/unraid-autostart` (the Docker tab's
  autostart switches), not from Docker's restart policy. `MailHub-Spam` and `MailHub-Server` were
  added on 2026-12-02 (backup of the old list: `appdata/mailhub/unraid-autostart.bak-20261202`).
  Order now: Spam, Thunderbird, Bridge, Server. The test containers are not on it.
- Docker tab: the four live containers sit in a FolderView3 folder **MailHub** (`/boot/config/plugins/folder.view3/docker.json`,
  created 2026-12-02 through the plugin's `updateFolder`; backup `docker.json.bak-mailhub`). Icons:
  `server/icons/*.png` (drawn by `tools/make_docker_icons.py`), loaded from the public repo's raw URLs
  (templates `<Icon>` + `net.unraid.docker.icon` labels in `deploy.sh`). Unraid caches icons in
  `/var/lib/docker/unraid/images/<name>-icon.png`: delete those to make it re-fetch.
- Test containers are created by `tools/test_reset.sh` / `tools/test_tb.sh` and can be removed between test
  sessions (`docker rm -f MailHub-Test MailHub-TestMail MailHub-TestTB MailHub-TestBridge`). Remove dangling
  images after deploys (`docker image prune -f`; each deploy leaves the old image behind).
- Don't touch other containers (Nextcloud, Immich, Plex, Stash, *arr, Ollama, Tdarr…).

## 5. Provider facts

| Account | Method | Notes |
|---|---|---|
| Gmail | IMAP/SMTP + app password | Chinese folder names. The user's existing **Archive** label is MailHub's archive target (a folder named Archive wins over `\All`). Sync skips `\All`, `\Important`, `\Flagged` (Gmail label duplicates) |
| QQ | `imap.qq.com:993`, `smtp.qq.com:465` + 授权码 | QQ SMTP doesn't save to Sent: MailHub appends (`saves_sent=0`) |
| Outlook.com/Hotmail | OAuth (tenant `consumers`), `outlook.office365.com`, `smtp-mail.outlook.com:587` | |
| Illinois | **Through Thunderbird** (kind `thunderbird`) | MailHub's own Azure app gets "Need admin approval" (2026-12-02). Thunderbird is allowed |
| iCloud | `imap.mail.me.com`, `smtp.mail.me.com:587` + app-specific password | |

## 6. What's left

1. **User:** Azure app registration → client id into Settings → Server (`SETUP-MICROSOFT.md`).
   Done 2026-12-02: Outlook.com works; Illinois is blocked (admin approval) and goes through Thunderbird.
2. **Done 2026-12-02:** public repo https://github.com/Fettucciny/MailHub (user chose public; history
   was scanned for secrets first). The `apps` workflow built all three on its first run (~10 min;
   it runs on pushes under `apps/` or by hand). Installers downloaded to `dist/` (gitignored) with
   `gh run download <id> -R Fettucciny/MailHub`. The Windows build was started from an
   `msiexec /a` extraction and showed the server-choice page; not yet tried on an iPhone or Mac.
   Annotations warn that the v4 actions use Node 20 (still works).
3. **User:** add `mail.jerry-joy.com` → `http://192.168.50.10:8793` in Cloudflare.
4. First real accounts: watch the log during the first Gmail sync (large mailboxes: header sync of
   every folder; bodies only for 30 days).
5. Later: drafts (not saved yet), DeskWidget's mail card
   reading from MailHub (`/api/messages?folder=inbox` with a Bearer token), calendar (not covered).
