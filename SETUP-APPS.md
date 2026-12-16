# Installing the MailHub apps

All three apps show the same MailHub you see in the browser, and add notifications, an unread
badge and (on the computers) a tray icon. On first start they ask which server to use: pick
**Anywhere (mail.<your-domain>)** once Cloudflare is set up (see `SETUP-CLOUDFLARE.md`), or
**Home network only** before that.

The apps are built on GitHub's machines (this PC can't build Mac or iPhone apps):
https://github.com/Fettucciny/MailHub → **Actions → apps** (it runs by itself when the app code
changes, or **Run workflow**). When it finishes, download the files under **Artifacts**:
`MailHub-Windows`, `MailHub-macOS`. The latest ones are also in the `dist` folder next to this file.
The iPhone app goes to TestFlight instead (below).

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

## iPhone / iPad (TestFlight)

The iPhone app is signed with the household's Apple developer team and delivered through **TestFlight**
(built and uploaded by GitHub Actions, `.github/workflows/ios.yml`, whenever the app's own code changes).

1. Install **TestFlight** from the App Store. In App Store Connect → MailHub → TestFlight, add yourself (and
   household members) under **Internal Testing**; each gets an invitation email, or open TestFlight → MailHub.
2. Install MailHub from TestFlight and turn on **Automatic Updates** there.
3. Open MailHub, choose the server and sign in. Allow notifications when asked. Until `mail.<your-domain>` is
   set up (`SETUP-CLOUDFLARE.md`), choose **Home network only**: the app then works only on the home Wi-Fi.

Notifications are real pushes from the MailHub server (Apple's push service): a new mail in your inbox, after
the spam filter, pings the phone within seconds, whether the app is open or not, and the badge shows your unread
inbox count. The push itself only says "New mail"; the phone asks your MailHub server for the sender and subject
before showing it, so they never pass through Apple. Away from home, before `mail.<your-domain>` works, the phone
can't reach the server and shows just "New mail". Signing out of MailHub on the phone stops its notifications.

A TestFlight build works for 90 days; a newer one arrives by itself whenever the app changes. To get a fresh
one without a change, run **Actions → ios → Run workflow**. Changes to MailHub's screens need no new build:
the app shows the server's MailHub.
