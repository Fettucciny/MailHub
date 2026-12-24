# MailHub: handoff for the next session

Updated 2026-12-16. Read this, `PLAN.md` and `README.md` first. **Working on the iPhone app? Start at §7.**
The repo is public: personal details (the real domain, written `<your-domain>` here) are in the untracked
`PRIVATE.md` next to this file. Keep them out of commits.

## 1. What the user wants

- Their own household mail system. Accounts: **Gmail, Outlook.com/Hotmail, Illinois (Microsoft
  365), QQ Mail** (+ iCloud possible). They dislike the Outlook app and won't pay for a client.
- **Several household members**, each with their own MailHub login and their own mail accounts;
  nobody sees anyone else's mail.
- A **spam filter better than Gmail/Outlook's** (they misfile real mail), running on the server's
  GPU, acting **automatically** (user's choice) with Undo.
- **Web GUI + apps for Windows, macOS and iOS**. No Mac: mac/iOS builds run on GitHub Actions.
  iOS goes through **TestFlight** on the user's paid developer team (since 2026-12-15; see §7).
- Standing preferences: mail must look **exactly as designed** (don't strip elements); ask before
  anything irreversible or that restarts things they use; never send test mail from real accounts.
- The user follows progress from another device: never block on a UI tool that may wait for a
  permission prompt (a browser-pane call hung for 6 hours once). Use time-limited headless Edge
  (`tools/shot.sh`) to look at the GUI.

## 2. Architecture (decided 2026-12-02: own server, not Thunderbird)

| Piece | Where | Notes |
|---|---|---|
| `MailHub-Server` | `server/core` → image `local/mailhub-server`, port **8793**→8080, data `/mnt/user/appdata/mailhub/server` | aiohttp + imapclient + SQLite (WAL, FTS5 trigram). Web GUI is static files in `server/core/web` |
| `MailHub-Spam` | `server/spam` → `local/mailhub-spam` (1.8 GB, CPU torch), `172.17.0.1:8794`, **no GPU since 2026-12-06** | `intfloat/multilingual-e5-small` on 2 CPU threads (`EMBED_THREADS`), ~44 ms a call. `POST /embed {texts}` |
| `Assistant` | `local/llama-server:b13024` (llama.cpp `server-cuda`, re-tagged so Unraid's auto-update can't swap it), `172.17.0.1:8796`, GPU, models `/mnt/cache/appdata/assistant/models`, CUDA kernel cache `…/assistant/cache` | The household model, **always loaded** (user's plan 2026-12-06: one resident model for MailHub, Home Assistant and future uses). **Qwen3.5-4B Q4_K_M** (Apache-2.0), 2 slots × 8192 tokens, q8 KV, thinking off, ~3.2 GB VRAM, ~85 tok/s. OpenAI API `/v1/chat/completions` (model name `assistant`). Restart ~2.4 s to first answer (kernels cached; a new image compiles them once, ~75 s). Deploy target `assistant` (full notes: `Unraid/ASSISTANT.md` in the Tools folder) |
| Thunderbird + bridge | `MailHub-Thunderbird` (**https**://…:5800, web login `mailhub`, password set by the user with `webauth-user`), `MailHub-Bridge` (API `172.17.0.1:8790`, add-on link `172.17.0.1:8791`) | **Illinois blocks MailHub's own app (admin approval), allows Thunderbird.** MailHub reads such accounts through the bridge: account kind `thunderbird` (`tb_sync.py`). Deploy targets `thunderbird` (recreates the container) and `bridge` (add-on; restarts Thunderbird when it changed: don't while the user is signing in there) |
| Desktop apps | `apps/desktop` (Tauri 2) | Loads the server's web GUI; tray, notifications, badge; capability `remote.urls` lists the allowed server URLs |
| iOS app | `apps/ios` (SwiftUI + WKWebView + notification extension, XcodeGen) | Signed in CI → TestFlight (`ios.yml`). Pushes from the server (`push.py`, §7) |
| Builds | `.github/workflows/apps.yml` (Windows, macOS), `ios.yml` (TestFlight) | Public repo github.com/Fettucciny/MailHub; run on pushes under `apps/desktop` / `apps/ios` or by hand |

Ollama on the server has `OLLAMA_MAX_LOADED_MODELS=1` and serves CortEX's Sakura translator (one slot since
2026-12-06), so MailHub doesn't use it (it would evict their model). GPU budget (8 GB): Assistant 3.2 GB +
manga-ocr 1.0 GB (on demand) + Sakura 3.4 GB (22 of 29 layers on the GPU, ~29 tok/s), the rest for Plex/Tdarr.

### Server code (`server/core/mailhub`)

- `main.py`: routes, auth middleware (cookie `mh_session` or `Authorization: Bearer <same token>`;
  every non-GET needs header `X-MailHub: 1` unless Bearer = CSRF guard), households, accounts,
  lists, message view, actions + Undo, send, spam log, WebSocket `/api/events`.
- Added 2026-12-15 (the user's list of six):
  - `schedule.py`: Send later. `/api/send` with `send_at` stores the built mail in `scheduled`; a thread sends it
    when due through the account's worker (Date set then; a failed send is not retried by itself, the
    Scheduled dialog has Send now / Cancel). `GET /api/send/suggest?to=&tz=` = 8:00 on the first recipient's
    next business day in *their* zone, taken from the Date header of the newest cached mail they sent (an
    offset, so a DST change in between can make it an hour off); else the browser's zone.
  - `contacts.py`: To/Cc/Bcc suggestions (`GET /api/contacts?q=`) from the user's own mail (Sent recipients
    weigh most). Illinois' directory isn't reachable from the server: `ldap.illinois.edu` (base
    `DC=ad,DC=uillinois,DC=edu`) didn't answer off campus, directory.illinois.edu is behind a reCAPTCHA,
    Graph waits on admin approval (office365@illinois.edu, answers.illinois.edu/138586). Classic Outlook on
    the PC can, and does since later that day: `relay.py` (below).
  - `relay.py`: questions for Outlook on the user's PC, answered by DeskWidget (`services/mailhub_relay.py`,
    long-polls `GET /api/relay/next` with the user's Bearer token, posts `POST /api/relay/answer`; only that
    user's PC gets that user's questions). `GET /api/directory?q=` (Illinois directory from Outlook's offline
    address book, ~435k entries; under a second; cached 10 min) and `GET /api/freebusy?emails=&start=&days=`
    (Exchange free/busy, 30-min slots from local midnight: 0 free, 1 tentative, 2 busy, 3 away, 4 elsewhere;
    cached 5 min). No PC polling → `online: false` / 503 and the GUI says so. GUI: directory people in the
    To/Cc/Bcc suggestions ("directory" tag), an Availability grid in a new mail (recipients + your own accounts
    Outlook can see) and in a new event (People field: shown, not invited; click a time to move the event).
  - `calview.py` + the web GUI's left rail (Mail / Calendar / Settings): week/day view of all the user's
    CalDAV calendars (`GET /api/calendar/view?start=&end=`; iCloud ignores `expand`, so RRULE/EXDATE/
    RECURRENCE-ID are expanded here with dateutil), new events (`POST /api/calendar/view/events`, also
    from a mail's calendar button) and delete (`POST /api/calendar/view/delete`). URLs must be one of the
    user's own calendars, so the CalDAV password never goes to another host.
  - Fixed then (older bug): `AccountWorker.send` re-raised a dropped IMAP connection while saving the Sent
    copy, and `_run_calls` reruns a call once on a fresh connection, so the SMTP send ran twice and the mail
    went out twice (features_test caught it: a scheduled send after the connection idled). Now only the
    Sent copy is retried. IMAP accounts only; Thunderbird accounts send through the bridge.
  - Web: each account's inbox with its unread count under All inboxes; trial feedback buttons update the
    row in place (no reload, no jump to the top).
  - **Pages pick up a deploy by themselves.** `/` links `app.js`/`style.css` as `?v=<file mtime>` and carries
    `<meta name="mailhub-build">`; `/api/state` returns `build`; `/static/*` is `no-cache` (unchanged → 304).
    `checkBuild()` in app.js runs on a WebSocket *re*connect (a deploy restarts the server) and on
    `resume()` (visibility, `mailhub-resume`, `online`): a new build reloads the page, or shows a Reload toast
    while a dialog (a mail being written) is open. Why: the Windows app hides to the tray when closed and its
    WebView had no cache rules, so the user saw the old GUI hours after the deploy. A page from before this
    change (2026-12-15 evening) needs one manual reload (Ctrl+R / pull to refresh).
  - Phone layout (≤ 760 px): the rail is a bottom bar (Mail / Calendar / Settings). Its rules must stay
    *after* the base `.rail` rules in style.css; until 2026-12-15 they were before them and the bar was missing.
- `imap_sync.py`: one `AccountWorker` thread per account (all IMAP for that account on that thread;
  web handlers queue calls with `worker.call(fn, ...)`), plus an `Idler` thread doing IMAP IDLE on
  the Inbox. Polls: Inbox 2 min (fallback), Junk 3 min, others 10 min, folder list 30 min.
  Bodies of the last 30 days are cached to `/data/cache/<account>/<msg id>.eml` (search + spam).
  Moves keep the DB row id (new UID found by Message-ID), so the UI's ids are stable.
- `spam.py`: **the providers decide what is spam** (user's choice 2026-12-06). `_decide` only rescues Junk mail by
  sender history (own address, written to, read 2+ authenticated, marked not spam) and junks a sender the user
  marked as spam. The per-user score (logistic regression on [embedding, sender features], trained hourly or after
  50 labels) is still computed for the calendar agent and the phishing check but moves nothing. **Junk review**
  (`_reviewer`, 120 s after start, then every 15 min, 40 a round): the Assistant reads authenticated,
  not-suspicious Junk from the last 14 days (`messages.llm_review` = done) and rescues `wanted` at ≥ 0.8.
  `review_gate` skips free-mail senders and domains the user has never read mail from: in a dry run on real Junk
  the model called a fake Robinhood alert (.ru), fake Geek Squad invoices (gmail.com) and a free ALDI meat box
  wanted at 0.95. With the gate, 161 candidates → 3 rescues (first live run: an Instagram login code).
  `spam_log` + Undo (Undo adds a label).
  **Loop guard (2026-12-15):** Outlook classic on the user's PC put a rescued parking receipt back in Junk every
  few minutes and MailHub rescued it 13 times (a phone notification each). A mail a provider moves gets a new
  `messages` row (and SQLite reuses row ids), so `spam_log` now also stores `account_id` + `msgid`; MailHub never
  moves the same Message-ID the same way twice (`_came_back`: note `returned: …`, mail stays). Undo finds the mail
  by Message-ID.
  **Trial (spam_mode `trial`, user's choice 2026-12-15):** the user wants MailHub, not the providers, to decide
  what is spam (Outlook.com/Gmail can't be switched off, so MailHub must be authoritative over its own view).
  First a trial week: for every Inbox/Junk mail (and the last 14 days when switched on) MailHub records where *it*
  would put it in `verdicts` (keyed by account + Message-ID; `place()` = policy: sender rules, phishing, then the
  Assistant with `TRIAL_SYSTEM`, which isn't told the provider's folder), moves nothing, and Settings → Spam filter
  lists disagreements with "MailHub is right / Outlook is right" buttons (`verdicts.feedback`). `facts` are stored
  so a changed `place()` can be replayed. Next step after the trial: a mode where MailHub moves both ways.
- `llm.py`: the client for the Assistant (`MAILHUB_LLM_URL`): `chat()`, `json_answer()`, `health()`;
  `Unavailable` (not reachable → retry later), `TooLong` (context overflow → skip that mail).
- `mime.py`: header parsing, display HTML (scripts removed, CSP `script-src 'none'`, cid: → API,
  1-3 px pixels removed), reply/forward quotes.
- `msoauth.py`: Microsoft device-code flow, public client (no secret), refresh tokens encrypted.
  Client id is the `ms_client_id` setting (admin, Settings → Server). See `SETUP-MICROSOFT.md`.
- `security.py`: Fernet vault (`/data/master.key`), scrypt passwords, login throttle, LAN check
  (first admin only from LAN), `tls_context` (test hosts may skip verification via
  `MAILHUB_TEST_INSECURE_HOSTS`, set only on the test container).
- `docker kill -s USR1 MailHub-Server` dumps all threads into the log (faulthandler).
- `events.py` + `caldav.py`: the **calendar agent** (user asked 2026-12-02: meetings and reservations into their
  **iCloud** calendar; the text model is the Assistant since 2026-12-06). Per user `user_calendar` (CalDAV server, Apple ID,
  app-specific password sealed in the vault, chosen calendar). `SpamFilter.after_bodies` → `calendar.consider`
  → one background thread: `.ics` parts (clean VEVENT copy, original UID, **no ORGANIZER/ATTENDEE** so iCloud
  never sends invites; METHOD:CANCEL removes) → schema.org JSON-LD reservations → else, if booking words AND
  e5 similarity to `_PROTOTYPES` ≥ `SIM_MIN` (0.815, calibrated on real mail: ~4 mails/day), the text model
  (the Assistant via `llm.py`; body cut to 5000 chars). Results in `cal_events` (Undo = status `removed`, never
  re-added), processed ids in `cal_seen`. Assistant unreachable → retry in 10 min. Max 120 model reads/hour.
  Prompt rules added for Qwen3.5 (2026-12-06): a notice to the recipient's own group (组会, 例会, class, team) is
  their event; the time zone after "Email received" is the recipient's, not the event's.
  **Replies (2026-12-16):** a reply announcing a labmate's defense quoted the group's older meeting mail; the model
  reported only the quoted meeting (which the new text cancelled) and missed the defense. `split_quoted` now cuts
  the new text from the quoted mails (Outlook "From:…Sent:" with or without a blank line, "Original Message",
  "On … wrote:", 发件人, `>`; forwards and replies with < 40 characters of new text stay whole), and the prompt gets
  the quote separately as context ("their events were handled already"). The prompt also counts an invitation to
  a group member's own occasion (a defense, a talk, a farewell) as the recipient's event even when coming is
  optional. Checked on the real mail (dry run, live model) and in `cal_test.py` (36/36).
  **Dates and lost answers (2026-12-24, the user asked why the model makes so many mistakes):**
  - The model can't work out weekdays (it mostly uses 2025's calendar). `date_list` puts three weeks of dates before
    the mail, the answer starts with the mail's own words (`when_in_mail`), and `days_off` moves the event to the
    weekday those words name. Made-up mails with dates like "next Tuesday": 33 of 60 right before, 118 of 120 after.
  - Every answer has a JSON schema (`llm.chat(schema=…)`, llama.cpp enforces it). Left free, the model dropped the
    last bracket whenever a list had two entries, and the whole answer was lost (20 of 20 mails with two meetings).
    Give any new question a schema, with the reason before the verdict (`urgency.ANSWER` too).
  - `event_tz`: a meeting mail in Chinese is no longer read in Shanghai's time only because of its language.
  - Tried and rejected: a second pass where the model checks its own answer (38 of 60, 5 times slower, sometimes
    removes right events) and thinking switched on (~30 s a mail, often no answer). Narrow questions (`WHICH`,
    `FLIGHTS`, `MOVES`) and checks in code work.
  - The junk review (`spam.py`) still answers without a schema, verdict first: the variants didn't improve it. Most
    of its wrong calls come from `place()` sending promotions from never-read senders to Junk.
  - `tools/dates_test.py` (no model) covers the checks in code.
- `risk.py`: **phishing check** per message (`messages.risk`, `risk_note`; computed after the spam decision,
  backfilled once for cached recent mail at start). ≥ `SUSPICIOUS` (3): reader banner, links rewritten to
  `data-blocked-href` (`/body?links=1` enables), attachment download confirm, and the calendar agent **never
  reads it** (`Suspicious`, 409 on the manual button). Text aimed at AI assistants (`_INJECTION`, EN+ZH) adds 3
  even for known senders. Agent hardening: email wrapped as untrusted data in the prompt, JSON-only output,
  `clean_text` strips links (except meeting hosts) from everything that goes into the calendar. Verified: the
  model itself DOES follow an injected "add a meeting with this link" (probe 2026-12-02), so these layers matter.
- Until 2026-12-06 `MailHub-Spam` served `/generate` (Qwen3-4B nf4, loaded on demand); replaced by the Assistant.
  Its unload never freed the CUDA context (~0.5 GB stayed), one reason for the always-loaded design.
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
- `python tools/spam_test.py` (after `api_test.py`): 19 checks of the loop guard (a rescued mail moved back to Junk
  by "the provider" stays there), Undo by Message-ID, and the trial (verdicts, no moves, feedback). ~6 min (waits
  on the 3-min Junk poll); reports to DeskWidget's Computation window. All passed 2026-12-15.
- GreenMail drops a connection that idles ~60 s; a folder sync that hits the dead connection is now retried right
  after the reconnect (`sync_folder`), before it waited a whole round and the test's Junk never synced.
- `python tools/more_test.py` (after `api_test.py`): 43 checks of the 2026-12-23 features: conversations (`threads.py`),
  drafts and Undo send (`drafts.py`, `schedule.py`), invitations (`invites.py`), Unsubscribe (`unsubscribe.py`), search
  filters, events a later mail changes (`events.py` `_changed` / `revert`) and trips (`trips.py`). It connects a
  calendar, so give `features_test.py` and `cal_test.py` each a fresh `test_reset.sh` + `api_test.py` of their own.
- Conversations group by Message-ID headers only, never by subject. An Illinois (Thunderbird) message has its
  References only once its body is cached, so older mail there stays ungrouped.
- `python tools/features_test.py` (after `api_test.py`): the 2026-12-15 features (address suggestions, Send
  later incl. the recipient's zone and cancel, the Calendar view against a throwaway Radicale incl. a weekly
  event with EXDATE and a moved occurrence). ~3 min; reports to DeskWidget's Computation window.  Leaves
  `MailHub-TestCal` running for `tools/drive.sh out.png <scene>`, which screenshots a driven scene of the GUI
  (`tools/testweb/drive.html`: suggest, later, event, calendar, nextweek, trial, avail, eventavail; the last two
  and the directory part of suggest need `tools/fake_pc.py` answering as alice's PC, made-up people only).
  The relay checks in features_test use a stand-in PC too; the real Outlook path was checked 2026-12-15 by
  pointing DeskWidget's `Relay` at the TEST instance as alice (print counts, never directory names).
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
- Test containers can stay; remove with `docker rm -f MailHub-Test MailHub-TestMail MailHub-TestTB MailHub-TestBridge MailHub-TestCal`.

## 4. Server facts (Unraid)

- `tower.local` = **192.168.50.10**, Unraid 7.3.1, 12 threads, 31 GB RAM, Quadro RTX 4000 8 GB.
- SSH: `ssh -i ~/.ssh/deskwidget_unraid -o BatchMode=yes -o IdentitiesOnly=yes -o UserKnownHostsFile=~/.ssh/deskwidget_known_hosts root@192.168.50.10`
  (use the IP: the known-hosts entry is under it).
- Deploy: `..\DeskWidget\.venv\Scripts\python.exe deploy.py [server] [spam] [assistant] [bridge]` (tars `server/`
  to `/mnt/user/appdata/mailhub/src`, runs `server/deploy.sh`; templates go to
  `/boot/config/plugins/dockerMan/templates-user/` so containers show in Unraid's Docker tab).
- Ports in use elsewhere: 5900/6080, 8080, 8081, 8154, 8264-8267, 8765, 8989, 9999, 11000,
  11434/11435, 7282, 7878, 6767, 3478, 46495. MailHub: 5800, 8790, 8791 (old), **8793**, 8794,
  8796 (Assistant; docker net), 8795 (test), 3993/3465/3025 (test, docker net).
- Cloudflare tunnel container `Unraid-Cloudflared-Tunnel` is token-managed: hostnames are added in
  the dashboard (`SETUP-CLOUDFLARE.md`). Domain <your-domain>.
- Unraid starts containers at boot only from `/var/lib/docker/unraid-autostart` (the Docker tab's
  autostart switches), not from Docker's restart policy. `MailHub-Spam` and `MailHub-Server` were
  added on 2026-12-02 (backup of the old list: `appdata/mailhub/unraid-autostart.bak-20261202`).
  Order now: Assistant, Spam, Thunderbird, Bridge, Server. The test containers are not on it.
- Docker tab: all MailHub containers, the test ones too (since 2026-12-24; the folder's regex `^MailHub-` takes in
  recreated and new ones), sit in a FolderView3 folder **MailHub** (`/boot/config/plugins/folder.view3/docker.json`,
  created 2026-12-02 through the plugin's `updateFolder`; backup `docker.json.bak-mailhub`). Icons:
  `server/icons/*.png` (drawn by `tools/make_docker_icons.py`), loaded from the public repo's raw URLs
  (templates `<Icon>` + `net.unraid.docker.icon` labels in `deploy.sh`). Unraid caches icons in
  `/var/lib/docker/unraid/images/<name>-icon.png`: delete those to make it re-fetch. The test containers' icons are
  purple; their labels are in `tools/test_reset.sh`, `test_tb.sh` and the calendar tests.
- Test containers are created by `tools/test_reset.sh` / `tools/test_tb.sh` and can be removed between test
  sessions (`docker rm -f MailHub-Test MailHub-TestMail MailHub-TestTB MailHub-TestBridge MailHub-TestCal`). Remove dangling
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

## 6. State and what's left (2026-12-15)

Live and pushed (main at the last commit of this file): everything above. The user's accounts: Gmail, two
Outlook.com/Hotmail (Microsoft sign-in), Illinois through Thunderbird; all `ok`.

- **Windows app:** installed in `%LOCALAPPDATA%\MailHub` (2026-12-15). It shows the server's web GUI, so GUI
  changes need only a server deploy (pages reload themselves, above). Only changes to `apps/desktop` (tray,
  notifications, badge) need a new installer from the `apps` workflow.
- **DeskWidget** (separate repo `..\DeskWidget`, not on GitHub): its Mail card reads MailHub (`mailhub.mail`),
  and its `services/mailhub_relay.py` answers the directory/free-busy questions through classic Outlook
  (`services/outlook_directory.py`). Outlook stays running hidden for that and for DeskWidget's calendar.
- **Spam trial:** started 2026-12-15 for the user; review the disagreements around 2026-12-22, then decide on the
  mode where MailHub moves mail both ways.
- **User to do:** `mail.<your-domain>` in the Cloudflare tunnel (`SETUP-CLOUDFLARE.md`): it doesn't resolve yet
  (checked 2026-12-15), so nothing reaches MailHub from outside the home network. Suggested earlier: Outlook
  classic's junk filter to *No Automatic Filtering* (it re-junked a rescued mail), Gmail's "Show in IMAP" for Spam.
- **Not done:** drafts aren't saved to the server; no web push yet.

## 7. The iPhone app (TestFlight + server push, 2026-12-15)

Decided 2026-12-15: the user has a paid developer team (743LM73KKN, also used by DeskWidgetCompanion and HomeHub),
so the app moved off Sideloadly: **TestFlight** builds and **APNs pushes from the server**, private (the push carries
no sender or subject).

- `apps/ios` (XcodeGen, iOS 16+): app `com.fettucciny.mailhub` (Push + App Group) and the Notification Service
  Extension `com.fettucciny.mailhub.notify` (App Group), sharing `group.com.fettucciny.mailhub`
  (`Shared/SharedStore.swift`: server address + the `mh_session` token, used as Bearer).
  - `Sources/MailHubApp.swift`: the app and server choice (home `http://192.168.50.10:8793` or
    `https://mail.<your-domain>`); foreground pushes are shown as badge only (the page notifies by itself).
  - `Sources/Push.swift`: asks for notification permission, registers with Apple, and on launch / becoming active /
    every page load copies the session cookie to the App Group and `POST /api/push/register {token, environment}`
    when server, token or session changed.
  - `Sources/WebContainer.swift`: the WKWebView on the server's GUI (bridge `webkit.messageHandlers.mailhub`:
    `notify`, `badge`, `open`, `changeServer`, `askNotifications`; `window.MailHubNative = {platform: 'ios'}`;
    sends `mailhub-resume`). A notification tapped before the page exists opens `#m=<id>` directly.
  - iPhone Duo (2026-12-16, the user's phone; **design rules: `apps/ios/DESIGN-IPHONE-DUO.md`, follow them**): the Duo's inner screen has a bar reserved on the right edge below
    the camera, and with the **iOS 27.1 SDK** (the `ios` workflow's Xcode reports build 27B52, i.e. 27.1) the system
    moves a standard `TabView`'s tabs and every `NavigationStack` toolbar item into it by itself. So: one `TabView`
    on every screen (no custom bar), and every menu item is a toolbar item with an icon *and* a title
    (`Label("Archive", systemImage: …)`): text-only items stay horizontal, untitled ones have no overflow text.
    Don't hand-draw bars (they aren't moved) and don't use `.toolbarVerticalBehavior(.disabled)`. API facts so far
    are from third-party write-ups (github.com/artemnovichkov/iPhone-Duo-by-Examples, heynavid.com/duo/developers):
    `toolbarVerticalEdge`, `.axisBehavior(.verticalPreferred)`, `visibilityPriority`, `reservedRegions(kind:)`,
    `onHingeChange`; they say the inner screen shows the vertical bar in landscape. Check on the phone.
    `ScreenLayout.swift`: `ScreenKind` (window short side ≥ 560 pt on a phone = inner screen; flat iPhones ≤ 440,
    outer 466) only to notice an unfold, for `unfoldEffect`: the page opens out 0.94 → 1 and a light runs from the
    crease (`CreaseLight`); off with Reduce Motion. The Mail tab's mailbox and path live in `AppModel`. Mock-up
    preview: private Design canvas "MailHub on iPhone Duo: unfold preview". Not yet seen on the phone.
  - `Notify/NotificationService.swift`: rewrites "New mail" with sender and subject from `GET /api/push/summary?ids=`.
  - `Sources/Refresh.swift`: `BGAppRefreshTask` fallback; with pushes active it only keeps the badge.
- CI: `.github/workflows/ios.yml` (runner `xcode-27`, as in the Companion) signs with the team's distribution
  certificate and the profiles "MailHub App Store" / "MailHub Notify App Store" (repo secrets, listed in the file;
  set 2026-12-16 from `~/.homehub` and the profiles the user downloaded) and uploads to TestFlight on pushes that
  touch `apps/ios`. App Store Connect app "MailHub", SKU `mailhub`. Profiles expire 2027-12-04 with the certificate.
- Server: `push.py` `Pusher` listens to `Hub.publish`: a `new` event (inbox mail after the spam check, the same
  one the GUI notifies on) → alert push `{"aps": {"alert": {"title": "MailHub", "body": "New mail"}, "badge": n,
  "mutable-content": 1, "thread-id": "mail"}, "ids": [...], "count": n}`; `folder` events → a badge-only push
  (priority 5, at most every 20 s) when the unread inbox count changed. Devices in `push_devices`, tied to the
  session that registered them (sign-out, password change or removing the user ends the pushes). Tokens Apple
  calls gone are dropped. APNs key: the team key in `/mnt/user/appdata/deskwidget-relay/secrets/apns.p8`, mounted
  read-only at `/apns`; key id / team / topic in `/mnt/user/appdata/mailhub/apns.env` (not in the repo); without
  them pushes are off (log: "push: no APNs key configured").
- **Scams and the review panel (2026-12-16):** a fake Robinhood mail (name spelled with Armenian/Cyrillic letters
  and invisible tag characters, a .mobileconfig lure) scored 1 and was pushed. `risk.py` now flags disguised names
  (`risk.disguised`, +3, also for known senders), invisible characters in subjects (+1), configuration-profile
  attachments/types and text asking to install a profile (+2, unknown senders). Suspicious mail (risk >= 3) is never
  pushed (`_announce_new`) and, in auto mode, goes to Junk (`_decide`, risk is assessed first). Screening's spam
  cards are now `mail` cards: spam_log moves + every suspicious mail + (trial only) disagreements, keyed
  `mail:<account>:<Message-ID>`, coloured by where the mail is (blue Inbox, purple Junk), no reason or "who moved
  it". `POST /api/screening/real|junk` is ground truth: moves the mail, labels the sender, marks MailHub's opposite
  move undone (keep/revert from older apps map to real/junk). The user switched the filter from trial to auto.
- **Mail moved to Junk after its push (2026-12-16):** Outlook moved two UPS notices to Junk ~70 s after delivery
  (its own headers said SCL 1, not spam), after their push. Each new-mail push now has an `apns-collapse-id`
  (`new-<first id>`), remembered by Message-ID for an hour. A new row in Junk is mail moved by the provider or
  another app (MailHub's own moves keep their row, `_relocate`), so `imap_sync._arrived_in_junk` replaces that
  push quietly (`interruption-level: passive`, no sound; `junked`, `provider`, `message` in the payload; the
  extension names it) and, in the spam trial, sets the provider's verdict to junk within an hour of arrival
  (`spam.provider_moved_to_junk`), so a mail MailHub calls Inbox shows in Screening. Mail leaving the Inbox makes
  Junk sync at once.
- Tests: `tools/push_test.py` (after `test_reset.sh` + `api_test.py`), 35 checks (incl. a provider move to Junk); the TEST instance runs with
  `MAILHUB_APNS_MEMORY=1` (pushes recorded, `GET /api/push/test-sent`). Passed 2026-12-16. The Swift code has
  no local compiler (no Mac): the TestFlight run is its compile check. First build: 1.0 (2), uploaded 2026-12-16
  (run started by hand: the force-push of the rewritten history triggered no workflow). Server deployed with
  pushes on the same day; Apple accepted its key (a fake token got `BadDeviceToken`).

Still open:
- **Install on the phone and check there**: first TestFlight build, permission prompt, a real push (wait for real
  mail: never send test mail from real accounts), tapping a notification opens the mail, the badge.
- **Away from home** needs `mail.<your-domain>` in the Cloudflare tunnel (§6); until then the extension can't
  reach the server outside the home Wi-Fi and the phone shows just "New mail".
- **Phone GUI** checked only in headless Edge at 520 px: Calendar week view (7 columns at 375 px are tight; the
  day view may be the better default), compose Availability grid, Send later menu, safe-area insets with the
  bottom bar.
- Repo visibility: **stays public** (the user's choice 2026-12-16: Actions minutes are free only for public
  repos). Personal details were scrubbed then, history included (rewritten and force-pushed): the domain (now
  `<your-domain>` in docs; the apps get the address from the secret `MAILHUB_PUBLIC_URL` at build time:
  `apps/desktop/public-url.mjs`, `MailHubPublicURL` in the iOS Info.plist), the Thunderbird add-on id (now
  `mailhub-bridge@mailhub.local`; `deploy_bridge` removes the old file), bundle prefix `com.fettucciny`, the
  Windows user name, and details from real mail in comments and tests. Keep real names, addresses, mail
  subjects and the domain out of commits; put what a session needs in `PRIVATE.md`.
