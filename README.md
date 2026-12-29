# MailHub

Your household's mail on your own server: everyone has their own MailHub login and adds their own
mail accounts (Gmail, Outlook.com / Hotmail, Illinois, QQ Mail, iCloud, any IMAP account). Read it
in the browser, or in the Windows, macOS and iPhone apps, at home or anywhere.

```
Gmail · Outlook.com · Hotmail · Illinois · QQ · iCloud
        │  IMAP (push via IDLE) + SMTP; Microsoft accounts sign in with Microsoft (OAuth)
        ▼
MailHub-Server   Docker on Unraid · http://192.168.50.10:8793 · logins, sync, search, web GUI
        │  ◄── MailHub-Spam   Docker on Unraid · embedding model on the CPU (Docker network only)
        │  ◄── Assistant      Docker on Unraid · household text model on the GPU, always loaded
        ▼
https://mail.<your-domain>   (Cloudflare tunnel)
        ▼
Browser · MailHub for Windows · MailHub for macOS · MailHub for iPhone/iPad
```

## Status

- [x] Server: household logins, mail accounts, sync with instant push, search (incl. Chinese),
      read / flag / archive / delete / move / spam with Undo, send / reply / forward with attachments
- [x] Junk rescue, per person: sender rules plus the assistant model's Junk review, with Undo
- [x] Web GUI (desktop and phone layouts)
- [x] Calendar (week/day view of your iCloud calendars, new events), Send later, address suggestions,
      each account's inbox with its unread count
- [x] Illinois directory names and colleagues' availability, through Outlook on your PC (DeskWidget)
- [x] Apps: Windows and macOS (Tauri), iPhone/iPad (Swift, through TestFlight); built by GitHub Actions
      (https://github.com/Fettucciny/MailHub → Actions → apps). Windows app installed on the PC
- [x] iPhone notifications pushed by the server (private: sender and subject are fetched by the phone)
- [ ] iPhone app installed from TestFlight and checked on the phone (`HANDOFF.md` §7)
- [x] Microsoft sign-in registration (`SETUP-MICROSOFT.md`); Illinois goes through Thunderbird on the server
- [ ] `mail.<your-domain>` in the Cloudflare tunnel (you: `SETUP-CLOUDFLARE.md`)
- [x] DeskWidget reads mail from MailHub instead of Outlook
- [ ] Spam: a trial week of MailHub's own verdicts (started 2026-12-15); then decide whether MailHub moves mail itself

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

Gmail and Outlook decide what is spam; MailHub catches the real mail they put in Junk:

- at once, mail from senders you've written to, sent from your own addresses, from senders whose mail
  you've read before, or that you marked **Not spam**;
- every 15 minutes, the **Junk review**: the household assistant model on the server reads the recent Junk
  from organisations you've had mail from before and moves back what it's sure you want (a login code, a
  receipt). Mail from free-mail addresses and unknown domains is left alone: the model can't tell a real
  company from an impersonator.

A sender you mark **Spam** goes to Junk from then on. Every action is listed in **Settings → Spam filter**
with **Undo** (and Undo is remembered for that sender). Set it to *Off (only show suggestions)* there if you
prefer.

## Meetings and reservations into your calendar

**Settings → Calendar**: sign in with your Apple ID and an *app-specific password*
(account.apple.com → Sign-In and Security → App-Specific Passwords), then pick an iCloud calendar or let
MailHub make one called *From Mail*. From then on MailHub adds, for each person separately:

- **meeting invitations** (Outlook, Teams, Zoom, Google): straight from the invitation; updates move the
  event and cancellations remove it;
- **reservations** (flights, hotels, restaurants, tickets, rental cars) from the booking details that
  confirmation mails carry;
- **other mails that look like a booking or an appointment** (a plain-text hotel confirmation, a lab
  meeting time change, 组会通知): the household assistant model on the server's GPU (Qwen3.5-4B, always loaded)
  reads them.

Events the model reads out of a mail are added only when they're your own (your booking or appointment,
or a meeting you're expected at): events listed in newsletters, digests and mass announcements aren't.

Each event says where it came from and links back to the mail. Everything added is listed in
**Settings → Calendar** with **Remove** and **Not relevant**; the calendar button on a message (Add to calendar) adds it on request. Events are
written without organizer or attendees, so nothing is ever sent to anyone. When you connect, the last
week's mail is checked too.

- **Not relevant** (also in DeskWidget's calendar popup) takes the event out and teaches MailHub: later events
  from the same mass-mail sender, or very like it, aren't added; the text model is also told what you rejected.
  Meetings written to you personally need a much closer match, so a lab meeting isn't caught. Undo puts it back.
- **Alerts:** only your own meetings and appointments get one (15 minutes before): an invite that lists your
  address, or a mail written to you personally (for meetings: from someone you've written to). Every other event
  carries an explicit "no alert", so your iPhone's default alert isn't added to it either.

## Calendar, Send later, addresses and availability

The bar on the left (at the bottom on a phone) switches between **Mail**, **Calendar** and **Settings**.

- **Calendar** shows all your iCloud calendars by week or by day (repeating events included). Click an empty time
  to add an event, or an event to see or delete it. Tick calendars on and off in the legend. A message's calendar
  button can also make an event from that mail.
- **Send later…** next to Send: by default 8:00 on the recipient's next business day *in their time zone* (taken
  from the mails they've sent you; else yours), or a time you choose. **Scheduled** in the mail list shows what's
  waiting, with Send now and Cancel. The mail is sent by the server, so the PC can be off.
- **Address suggestions** in To/Cc/Bcc: people you've written to or had mail from, and, from 3 letters, the
  **Illinois directory** (marked *directory*).
- **Availability** in a new mail or a new event: a grid of when the recipients (and your own accounts) are free
  or busy, from the Illinois Exchange calendars. Click a free time in a new event to move it there.

The Illinois directory and availability come from classic Outlook on your PC, through DeskWidget: they work while
DeskWidget runs there (it keeps a hidden Outlook running); otherwise MailHub says the PC is offline.

## Conversations, drafts, invitations, trips

- **Conversations**: the list shows a mail and its replies (yours too) as one row with a count. The newest is open,
  the others are folded around it. Archive and Delete on the row cover the whole conversation; **⋯ → Delete only this
  message** takes one. Off in Settings → Profile (on the iPhone: Settings), per device.
- **The email chain while you reply**: tick **Show the whole email chain** in a reply to read the conversation's other
  mails there. Only you see it: what's sent is still your text and the quoted original. Remembered per device.
- **Drafts** save themselves to the server while you write, attachments included, and show up under *Drafts* on every
  device. Closing the window keeps the draft; **Discard** deletes it.
- **Undo send**: a mail goes out 10 seconds after Send. **Undo** reopens it as it was. If a mail can't be sent, it comes
  back as a draft and MailHub says why.
- **Invitations**: **Accept**, **Maybe** and **Decline** answer the organizer, and MailHub shows what else you have then.
  A declined meeting leaves the calendar. Illinois mail goes through Thunderbird, so the answer is a normal mail with
  the reply attached; the organizer's calendar may not record it by itself.
- **Changed plans**: when a later mail moves or cancels a meeting or a flight, the event follows and you're told, with
  **Undo**.
- **Trips** (Calendar → Trips): flights, trains, hotels and bookings as one itinerary, each time on the local clock, with
  terminals, seats, layovers and confirmation codes.
- **Unsubscribe** under the sender of a mailing list. MailHub asks the list itself where the mail allows it, otherwise
  it opens the list's page. Mail that looks like phishing gets no such button.
- **Search filters** (the button in the search box): sender, dates, account, attachment. You can also type `from:`,
  `after:2026-12-01`, `before:`, `has:attachment`.

## Phishing and scam protection

MailHub checks every message for signs of phishing: a sender you've never dealt with, a forged or
unverified domain, replies going to another domain, an address hidden in the display name, a "Re:" to a
conversation you never had, links whose text names one site but go to another, risky attachments
(.html, .zip, .iso, macro documents…), a high spam score, and **text written to steer AI assistants**
("ignore your previous instructions…").

A suspicious message shows a red warning with the reasons, its **links are disabled** (you can enable
them), downloading its attachments asks first, and **MailHub's assistant never reads it**: it can't add
anything to your calendar, not even with the calendar button. For everything else the assistant treats the
mail as untrusted text: it has no tools, opens no links or attachments, can only report dates in a fixed
format, and links are stripped from what goes into the calendar (except Zoom, Teams, Meet and Webex).

## Keyboard (web GUI and desktop apps)

`j`/`k` next/previous · `e` archive · `Del` delete · `r` reply · `a` reply all · `f` forward ·
`c` new message · `u` read/unread · `s` flag · `/` search · `Ctrl+Enter` send

## Deploying changes (for Claude / maintainers)

```powershell
..\DeskWidget\.venv\Scripts\python.exe deploy.py            # MailHub-Server
..\DeskWidget\.venv\Scripts\python.exe deploy.py spam       # MailHub-Spam (embedding model, CPU)
..\DeskWidget\.venv\Scripts\python.exe deploy.py assistant  # Assistant (llama.cpp + Qwen3.5-4B, GPU)
..\DeskWidget\.venv\Scripts\python.exe deploy.py bridge     # old Thunderbird bridge (fallback only)
```

Open pages and the Windows app load a deploy by themselves (they reload when they reconnect or come back into
view; while you're writing a mail they offer a Reload button instead).

Tests run against a separate test copy (`MailHub-Test`, port 8795) and a throwaway GreenMail test
mail server, never against real mail: `bash tools/test_reset.sh` then
`..\DeskWidget\.venv\Scripts\python.exe tools/api_test.py`, then `tools/spam_test.py` and
`tools/features_test.py`. See `HANDOFF.md` §3.
