# MailHub

Your household's mail on your own server: everyone has their own MailHub login and adds their own
mail accounts (Gmail, Outlook.com / Hotmail, Illinois, QQ Mail, iCloud, any IMAP account). Read it
in the browser, or in the Windows, macOS and iPhone apps, at home or anywhere.

```
Gmail · Outlook.com · Hotmail · Illinois · QQ · iCloud
        │  IMAP (push via IDLE) + SMTP; Microsoft accounts sign in with Microsoft (OAuth)
        ▼
MailHub-Server   Docker on Unraid · http://192.168.50.10:8793 · logins, sync, search, web GUI
        │  ◄── MailHub-Spam   Docker on Unraid · spam model on the GPU (Docker network only)
        ▼
https://mail.jerry-joy.com   (Cloudflare tunnel)
        ▼
Browser · MailHub for Windows · MailHub for macOS · MailHub for iPhone/iPad
```

## Status

- [x] Server: household logins, mail accounts, sync with instant push, search (incl. Chinese),
      read / flag / archive / delete / move / spam with Undo, send / reply / forward with attachments
- [x] Spam filter on the GPU, per person, acts automatically with Undo
- [x] Web GUI (desktop and phone layouts)
- [x] Apps: Windows and macOS (Tauri), iPhone/iPad (Swift); built by GitHub Actions
- [ ] Microsoft sign-in registration (you, once: `SETUP-MICROSOFT.md`)
- [ ] `mail.jerry-joy.com` in the Cloudflare tunnel (you: `SETUP-CLOUDFLARE.md`)
- [x] App builds on GitHub: https://github.com/Fettucciny/MailHub (Actions → apps)
- [ ] DeskWidget reads mail from MailHub instead of Outlook

## First start

1. On the home network, open http://192.168.50.10:8793 and create the first login. It's the
   household admin. (The first login can only be created from the home network.)
2. **Settings → Household**: add a login for everyone else.
3. Each person signs in and adds their accounts in **Settings → Mail accounts**:
   - **Gmail**: an *app password* (Google Account → Security → 2-Step Verification → App passwords).
   - **QQ Mail**: the *授权码* (QQ Mail → 设置 → 账号 → turn on IMAP/SMTP → 生成授权码).
   - **Outlook.com / Hotmail**: Microsoft sign-in with a code (needs `SETUP-MICROSOFT.md` once).
   - **Illinois**: through the Thunderbird on the server (admin only; see `SETUP-MICROSOFT.md`).
   - **iCloud**: an app-specific password from account.apple.com.

Mail stays on Gmail/Outlook/QQ's servers; MailHub keeps a copy for speed and search
(`appdata/mailhub/server`). Removing an account in MailHub doesn't delete any mail.

## The spam filter

Gmail and Outlook keep putting real mail in Junk. MailHub checks every new message, **including
what the provider put in Junk**, and:

- **rescues** mail from senders you've written to, sent from your own addresses, or from senders
  you've read before, and anything its model is confident is normal mail for you;
- **moves to Junk** clear spam from unknown senders once it has learned enough of your mail.

It learns from each person's own mail and from every **Spam / Not spam** click (and every Undo).
The model (multilingual, so Chinese mail works) runs on the server's GPU in the `MailHub-Spam`
container, using about 360 MB of its memory. Every action is listed in **Settings → Spam filter**
with **Undo**. Set it to *Off (only show suggestions)* there if you prefer.

## Keyboard (web GUI and desktop apps)

`j`/`k` next/previous · `e` archive · `Del` delete · `r` reply · `a` reply all · `f` forward ·
`c` new message · `u` read/unread · `s` flag · `/` search · `Ctrl+Enter` send

## Deploying changes (for Claude / maintainers)

```powershell
..\DeskWidget\.venv\Scripts\python.exe deploy.py            # MailHub-Server
..\DeskWidget\.venv\Scripts\python.exe deploy.py spam       # MailHub-Spam (GPU model)
..\DeskWidget\.venv\Scripts\python.exe deploy.py bridge     # old Thunderbird bridge (fallback only)
```

Tests run against a separate test copy (`MailHub-Test`, port 8795) and a throwaway GreenMail test
mail server, never against real mail: `bash tools/test_reset.sh` then
`..\DeskWidget\.venv\Scripts\python.exe tools/api_test.py`. See `HANDOFF.md`.
