# Reaching MailHub from anywhere (Cloudflare)

At home, MailHub is at `http://192.168.50.10:8793`. To use it on the laptop or phone anywhere,
add one public hostname to the Cloudflare tunnel that already runs on the server
(`Unraid-Cloudflared-Tunnel`). It's managed in the Cloudflare dashboard, not on the server.

1. https://one.dash.cloudflare.com → **Networks → Tunnels** → your tunnel → **Public hostnames**
   → **Add a public hostname**.
2. **Subdomain:** `mail` · **Domain:** `jerry-joy.com` · **Service:** `HTTP` ·
   **URL:** `192.168.50.10:8793`. Save. (WebSockets are on by default; MailHub uses one for live updates.)
3. Open https://mail.jerry-joy.com: you should see the MailHub sign-in page.

The apps default to `https://mail.jerry-joy.com`, so they work at home and away.

## Security

- MailHub requires a login on every page and API call. Wrong passwords are slowed down and locked
  out for 15 minutes after 10 tries; passwords are stored as scrypt hashes; mail-account passwords
  and tokens are encrypted on the server.
- **Never publish** port 5800 (the Thunderbird container's screen has no password) or 8790 (the old
  bridge).
- Optional extra layer: a Cloudflare rate-limiting rule on `mail.jerry-joy.com/api/login`
  (Security → WAF → Rate limiting rules, e.g. 20 requests per minute per IP).
- Cloudflare Access (a second login in front of MailHub) also works in the browser and the desktop
  apps, but it blocks the iPhone app's background check for new mail, so it isn't recommended here.
