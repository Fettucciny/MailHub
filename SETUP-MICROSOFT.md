# Setting up Microsoft sign-in (Outlook.com, Hotmail, Illinois)

Microsoft doesn't allow plain passwords for mail apps, so MailHub signs in the way Outlook and
Thunderbird do: you approve it once on Microsoft's own sign-in page, and MailHub keeps a token
that renews itself. For that, MailHub needs its own (free) "app registration" at Microsoft.
You do this once for the whole household. It takes about 5 minutes.

## 1. Register MailHub at Microsoft

1. Open https://entra.microsoft.com and sign in with your Microsoft account (your Outlook.com or
   Hotmail address is fine). If it asks, let it create a default directory: that's free.
   If it says your account has no directory or doesn't exist in tenant "Microsoft Services" (common
   for personal accounts), try https://portal.azure.com → **App registrations** instead; if that
   also refuses, sign up for the free Azure account (it creates a directory; it asks for a card to
   verify identity but doesn't charge for this).
2. Go to **Identity → Applications → App registrations → New registration**.
   - **Name:** `MailHub`
   - **Supported account types:** *Accounts in any organizational directory and personal Microsoft
     accounts*. This option is required so both Outlook.com/Hotmail and Illinois work.
   - **Redirect URI:** leave empty.
   - Click **Register**.
3. On the new app's page, open **Authentication**, scroll to **Advanced settings**, set
   **Allow public client flows** to **Yes**, and click **Save**. MailHub uses the "sign in on another
   device with a code" flow, which needs this. There is no client secret, so nothing expires.
4. Open **API permissions → Add a permission → Microsoft Graph → Delegated permissions**, tick
   **IMAP.AccessAsUser.All**, **SMTP.Send** and **offline_access** (use the search box), and click
   **Add permissions**. `User.Read` can stay. (This list is only informational: MailHub asks for
   these at sign-in anyway, so a missing one isn't fatal.)
5. Go back to **Overview** and copy the **Application (client) ID** (it looks like
   `1a2b3c4d-....`).

## 2. Give it to MailHub

In MailHub (as the household admin): **Settings → Server → Application (client) ID**, paste it
and click **Save**.

## 3. Add the accounts

Everyone adds their own: **Settings → Mail accounts → Outlook.com / Hotmail** (or
**Illinois (Microsoft 365)**). MailHub shows a short code and a link. Open the link on any device,
enter the code, sign in to that mail account and accept. The account appears in MailHub a few
seconds later.

## If Illinois says "Need admin approval"

The university may only allow apps its IT department has approved. If the Illinois sign-in shows
*Need admin approval* or *unverified app*:

It does (checked 2026-12-02). Illinois allows Thunderbird, so MailHub reads Illinois through the
Thunderbird that runs on the server (`MailHub-Thunderbird`):

1. **Once:** set the password of Thunderbird's web page. In Unraid, click the **>_** terminal icon
   and run `docker exec -it MailHub-Thunderbird webauth-user add mailhub` (type a password twice).
2. From home, open **https://192.168.50.10:5800** (accept the certificate warning: the server made
   its own certificate), log in as `mailhub`, and add the account in Thunderbird: ☰ → Account
   Settings → Account Actions → Add Mail Account → your Illinois address → OAuth2 → NetID + Duo.
3. In MailHub (household admin): **Settings → Mail accounts → Through Thunderbird on the server** →
   **Add** next to the Illinois address.

Reading, archiving, deleting, moving, flags, sending and the spam filter all work as for the other
accounts. If Illinois ever signs Thunderbird out (password change, about every 90 days without use),
the account shows an error in MailHub: sign in again on Thunderbird's page. Only the admin can add
these accounts, because whoever adds one reads that Thunderbird account's mail.

## Notes

- Outlook.com, Hotmail and Microsoft 365 keep MailHub signed in as long as it uses the account at
  least every 90 days, which it does every few minutes. Changing your Microsoft password, or
  "Sign out everywhere", signs MailHub out too: use **Sign in again** in Settings → Mail accounts.
- Microsoft's consent page may say the app is *unverified*. That's normal for a private app you
  registered yourself.
