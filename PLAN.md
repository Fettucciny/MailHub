# MailHub: plan (2026-12-02, second round of requirements)

This replaces the "Thunderbird holds everything" design in `HANDOFF.md`. The Thunderbird
container and bridge stay deployed only as a possible fallback for Illinois (see below).

## Requirements (from the user)

- Accounts: **Outlook (Hotmail, Outlook.com), Gmail, Illinois (Microsoft 365), QQ Mail**.
- A **spam filter better than Gmail's/Outlook's**, which keep putting real mail in Junk:
  a small model running on the server's GPU all the time.
- **Several household users.** A web GUI where each user logs in to their own MailHub
  profile and connects their own mail accounts. The apps log in the same way and load
  that user's profile.
- Apps for **Windows, macOS and iOS**.

## Decisions (user, 2026-12-02)

| Question | Decision |
|---|---|
| Core | **Our own MailHub server** (not one Thunderbird per person). |
| iOS | **Native app, sideloaded with Sideloadly** on a free Apple ID (the user has one free app slot left). Apple Developer Program ($99/yr) only if needed later. |
| Mac | **No Mac.** macOS and iOS builds have to run on cloud macOS machines (GitHub Actions), producing an unsigned `.app`/`.ipa`; Sideloadly signs the `.ipa`. |
| Spam filter | **Act automatically** from the start: move wrongly flagged mail back to the Inbox and spam to Junk, with Undo and a log. |

## Architecture

```
household users ──► MailHub web GUI / Windows / macOS / iOS apps (one shared UI)
                         │  https://mail.<your-domain> (Cloudflare tunnel), user login
                         ▼
MailHub server (Docker on Unraid, 192.168.50.10)
  - users, sessions, per-user mail accounts (credentials encrypted at rest)
  - sync engine: IMAP (IDLE for push) + SMTP; local cache of headers/bodies for fast lists/search
  - spam service on the GPU (Quadro RTX 4000, 8 GB; ~1 GB used by others)
  - REST + WebSocket API for the UI
```

### Connecting each account

| Account | Method | Risk |
|---|---|---|
| Gmail | IMAP/SMTP with an **app password** (needs Google 2-Step Verification). Google OAuth for an unverified app expires every 7 days; verification for full Gmail access needs a paid security assessment. | Low |
| QQ Mail | IMAP/SMTP (`imap.qq.com:993`, `smtp.qq.com:465`) with the **授权码** from QQ Mail settings. | Low |
| Hotmail / Outlook.com | **Microsoft OAuth** through our own free Azure app registration (personal accounts), IMAP/SMTP with XOAUTH2. The user registers the app (their Azure/Microsoft account). | Low |
| Illinois | Same Microsoft app, but the university tenant may require admin consent for unknown apps. **Test this first.** Fallback: the existing Thunderbird container for that account only, read through the bridge. | **Medium** |

### Spam filter

- Runs on every new message in every folder MailHub syncs, **including the provider's Junk
  folder**, so it can rescue what Gmail/Outlook misfiled.
- Model: small multilingual text model on the GPU (Chinese needed for QQ), e.g. a
  multilingual embedding model plus a per-user classifier trained on that user's
  corrections; optionally Ollama (already on the server) for borderline cases.
  Budget: < 1.5 GB VRAM, shared with Plex/Tdarr/Ollama.
- Features beyond text: sender history (has the user replied to / read this sender?),
  contacts, authentication results (SPF/DKIM/DMARC), list headers.
- Acts automatically (user's choice): moving a message out of Junk on the provider also
  teaches Gmail/Outlook. Every action is logged per user with Undo.
- Learns from each user's own "spam / not spam" actions, per user.

### Apps

- One web UI, served by the server (web GUI) and wrapped by **Tauri 2** for Windows, macOS
  and iOS.
- Windows: built on this PC. macOS + iOS: GitHub Actions macOS runner (needs the repo on
  GitHub; private repos get limited free macOS minutes, public repos unlimited).
- iOS limits with a free Apple ID: Sideloadly re-signs every 7 days (it can auto-refresh
  while the PC is on); **no push notifications** (APNs needs a paid account), so the app
  refreshes when opened or in iOS background refresh.

## Phases

1. **Server core**: users and login, account storage, IMAP sync for Gmail and QQ, local
   cache, API. Minimal web GUI (login, add account, folders, list, read, archive/delete,
   compose).
2. **Microsoft**: Azure app registration (user), OAuth flow in the web GUI, Hotmail and
   Outlook.com; then test Illinois and decide on the fallback.
3. **Spam filter**: GPU container, initial model, rescue from Junk, per-user learning, log
   and Undo.
4. **Full web GUI**: search, attachments, unread counts, live updates, settings.
5. **Apps**: Tauri shell; Windows build; GitHub Actions for macOS and iOS; Sideloadly install.
6. Cloudflare hostname (and whether Access sits in front of the web GUI), then DeskWidget
   reading from MailHub.

## Needed from the user (when we get there)

- Phase 1: Gmail app password(s), QQ 授权码(s), entered by each user in the web GUI.
- Phase 2: an Azure app registration (Microsoft account), or OK to walk through it together.
- Phase 5: OK to create a GitHub repo for the builds (private or public), and Sideloadly on
  the PC with the user's Apple ID.

## Status (end of 2026-12-02)

| Phase | State |
|---|---|
| 1. Server core + web GUI | **Done**, deployed (`MailHub-Server`, :8793), 37/37 end-to-end tests on a test mail server |
| 2. Microsoft sign-in | **Code done**; waits for the Azure app registration (`SETUP-MICROSOFT.md`), then Illinois test |
| 3. Spam filter | **Done**, deployed (`MailHub-Spam` on the GPU); rescue from Junk verified on test data |
| 4. Full web GUI | **Done**: search, attachments, unread counts, live updates, settings, household admin, phone layout |
| 5. Apps | **Built** on GitHub Actions (public repo github.com/Fettucciny/MailHub), all three on the first run 2026-12-02; Windows app starts and shows the server choice. Not yet installed on a Mac or iPhone |
| 6. Cloudflare | Waits for the user (`SETUP-CLOUDFLARE.md`) |

Changed from the plan above: the iOS app is a small native Swift app instead of Tauri (Tauri's iOS
build requires Apple code signing; a plain Xcode project builds unsigned for Sideloadly).

## Status (2026-12-15)

| Phase | State |
|---|---|
| 1. Server core + web GUI | Live; since then: calendar agent, phishing check, Junk review by the Assistant, calendar view, Send later, address suggestions |
| 2. Microsoft sign-in | Done: Outlook.com/Hotmail sign in with Microsoft; Illinois needs admin approval, so it goes through Thunderbird on the server |
| 3. Spam filter | Changed (user, 2026-12-06): the providers decide, MailHub rescues; since 2026-12-15 a trial week of MailHub's own verdicts (moves nothing) |
| 4. Full web GUI | Done; plus a left rail (Mail / Calendar / Settings), per-inbox counts, Illinois directory and availability through Outlook on the PC |
| 5. Apps | Windows app installed on the PC (2026-12-15). macOS not used. **iPhone: next, in its own session** (`HANDOFF.md` §7) |
| 6. Cloudflare | Still waits for the user (`SETUP-CLOUDFLARE.md`). DeskWidget part done: its Mail card reads MailHub |
