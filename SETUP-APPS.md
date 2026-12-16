# Installing the MailHub apps

All three apps show the same MailHub you see in the browser, and add notifications, an unread
badge and (on the computers) a tray icon. On first start they ask which server to use: pick
**Anywhere (mail.<your-domain>)** once Cloudflare is set up (see `SETUP-CLOUDFLARE.md`), or
**Home network only** before that.

The apps are built on GitHub's machines (this PC can't build Mac or iPhone apps):
https://github.com/Fettucciny/MailHub → **Actions → apps** (it runs by itself when the app code
changes, or **Run workflow**). When it finishes, download the files under **Artifacts**:
`MailHub-Windows`, `MailHub-macOS`, `MailHub-iOS`. The latest ones are also in the `dist` folder
next to this file.

## Windows

Run `MailHub_x.y.z_x64-setup.exe`. Windows SmartScreen may say *Windows protected your PC* because
the app isn't code-signed: **More info → Run anyway**. Closing the window keeps MailHub in the
tray (so notifications keep coming); right-click the tray icon → **Quit** to exit.

The app shows the server's MailHub, so updates to MailHub reach it without a new installer: it reloads by itself
after the server is updated. A new installer is needed only when the app itself (tray, notifications, badge)
changes.

## macOS

Open the `.dmg` and drag MailHub to Applications. The first time, macOS says it can't check the
app for malware (it isn't notarized): **System Settings → Privacy & Security → Open Anyway**.
Notifications: allow them when asked. The dock icon shows the unread count.

## iPhone / iPad (Sideloadly)

1. Install Sideloadly on this PC (https://sideloadly.io) and connect the iPhone with a cable
   (trust the computer on the phone).
2. Drag `MailHub-unsigned.ipa` into Sideloadly, enter your Apple ID, and click **Start**.
   Sideloadly signs the app with your Apple ID; it uses one of the 3 app slots a free Apple ID has.
3. On the phone: **Settings → General → VPN & Device Management** → your Apple ID → **Trust**.
   On iOS 16+, also turn on **Settings → Privacy & Security → Developer Mode** (the phone restarts).
4. Open MailHub, choose the server, sign in, and allow notifications. Until `mail.<your-domain>` is set up
   (`SETUP-CLOUDFLARE.md`), choose **Home network only**: the app then works only on the home Wi-Fi.

Limits of a free Apple ID:
- The app stops opening after **7 days** unless it's re-signed. In Sideloadly, enable
  **auto-refresh** (the PC must be on and the phone on the same Wi-Fi) or re-sign by hand.
  A paid Apple Developer account ($99/year) makes it 1 year, and allows real push notifications.
- **No push notifications.** The app checks for new mail when iOS lets it run in the background
  (iOS decides how often: from every ~15 minutes to a few times a day, more often for apps you
  open a lot), and live while it's open.
