# MailHub

Your mail on your own server, read from a Windows app that works on any network.

```
Gmail, Hotmail, Outlook.com, Illinois, iCloud
        │  (Thunderbird keeps every account signed in and synced)
        ▼
MailHub-Thunderbird   Docker on Unraid, web GUI on http://192.168.50.10:5800 (LAN only)
        │  MailHub Bridge add-on, WebSocket on the Docker network only
        ▼
MailHub-Bridge        Docker on Unraid, API on port 8790 (token required)
        │  Cloudflare tunnel: https://mail.jerry-joy.com (Cloudflare Access in front)
        ▼
MailHub for Windows   (to do) the app on the desktop and laptop
```

Thunderbird does the hard part: Microsoft and Google sign-in (including Illinois, which
allows Thunderbird), IMAP/Exchange sync, sending. The bridge add-on, which runs inside
Thunderbird, exposes that mail through the bridge's API. Nothing is stored twice: the mail
lives in Thunderbird's profile in `appdata/mailhub/thunderbird`.

## Status

- [x] Thunderbird container (`jlesage/thunderbird`, Thunderbird 151) with Unraid template
- [x] Bridge container and add-on: accounts, folders, message lists, raw mail, attachments,
      read/flag/tags, move, archive, delete, search, send/reply/forward, live events
- [ ] Accounts signed in to Thunderbird (you, in the web GUI)
- [ ] `mail.jerry-joy.com` in the Cloudflare tunnel, behind Cloudflare Access
- [ ] Windows app
- [ ] DeskWidget reads from MailHub instead of Outlook

## Setting up the accounts

Open http://192.168.50.10:5800 on the LAN. That's Thunderbird itself. Add each account
(☰ → Account Settings → Account Actions → Add Mail Account). Gmail, Hotmail, Outlook.com
and Illinois open a Microsoft or Google sign-in window inside Thunderbird; iCloud uses an
app-specific password from account.apple.com.

Illinois: IMAP `outlook.office365.com:993` and SMTP `smtp.office365.com:587`, both OAuth2,
user name `<NetID>@illinois.edu`.

## Cloudflare

The tunnel container (`Unraid-Cloudflared-Tunnel`) is token-managed, so hostnames are added in
the Cloudflare dashboard: Zero Trust → Networks → Tunnels → your tunnel → Public hostnames →
`mail.jerry-joy.com` → `http://192.168.50.10:8790`. Then Zero Trust → Access → Applications →
self-hosted `mail.jerry-joy.com`, with a Service Auth policy and a service token for the app.
**Never** publish port 5800 (the Thunderbird GUI has no password).

## API (bridge)

Every route but `/api/health` needs `Authorization: Bearer <token>`. The token is in
`appdata/mailhub/bridge/secrets.json` on the server and in Windows Credential Manager
(`MailHub` / `api_token`).

| Route | |
|---|---|
| `GET /api/status` | `{connected, addon, thunderbird, since}` |
| `POST /api/call` `{method, params}` | `accounts`, `folderInfo {folderId}`, `list {folderId}` then `more {listId}`, `query {query}`, `header/full/attachments {id}`, `update {ids, props}`, `move/copy {ids, folderId}`, `archive {ids}`, `delete {ids, permanently}`, `send {mode, messageId, type, details, prepend, attachments}` |
| `GET /api/messages/{id}/raw` | the message as `.eml` |
| `GET /api/messages/{id}/parts/{part}` | one attachment |
| `GET /api/events` (WebSocket) | `newMail`, `updated`, `moved`, `deleted`, `folderInfo`, `thunderbird {connected}` |

Message ids are Thunderbird's and change when Thunderbird restarts or a message moves. Keep
`headerMessageId` if you need to find a message again, and reload when the events socket says
`thunderbird {connected: true}`.

## Deploying changes

```powershell
..\DeskWidget\.venv\Scripts\python.exe deploy.py
```

`deploy.py` copies `server/` to the server over SSH (DeskWidget's key) and runs
`server/deploy.sh`: builds `local/mailhub-bridge`, recreates `MailHub-Bridge`, and restarts
Thunderbird only if the add-on or `thunderbird-user.js` changed. On a brand-new profile
Thunderbird registers the add-on on its first start and runs it from the second.
