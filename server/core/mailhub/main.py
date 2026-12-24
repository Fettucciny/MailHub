"""MailHub server: household logins, mail accounts, sync workers, spam filter, API and web GUI."""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
import logging
import os
import re
import secrets
import shutil
import smtplib
import ssl
import threading
import time
from collections import OrderedDict
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

import imapclient
from aiohttp import WSMsgType, web

from . import drafts, invites, mime, msoauth, threads, trips, unsubscribe
from .db import DB
from .imap_sync import AccountWorker
from .limits import attach_limit, send_error, too_big
from .providers import PRESETS, SPECIAL_ORDER
from .security import tls_context, Throttle, Vault, check_password, hash_password, is_lan, new_token, token_hash
from .schedule import UNDO_MAX_S, Scheduler
from .spam import SpamFilter
from .risk import SUSPICIOUS
from .caldav import ICLOUD, CalDAV, CalDAVError
from .calview import CalendarView
from .contacts import Contacts
from .relay import Offline, Relay
from . import app_updates
from .push import Pusher
from .screening import Screening
from .urgency import Urgency
from .drafts import Drafts
from .events import LOCAL_TZ, CalendarAgent, Suspicious, Unavailable, change_text
from .tb_sync import Bridge, BridgeDown, BridgeError, ThunderbirdWorker

log = logging.getLogger("mailhub")
DATA = os.environ.get("MAILHUB_DATA", "/data")
WEB = os.environ.get("MAILHUB_WEB", os.path.join(os.path.dirname(__file__), "..", "web"))
EMBED_URL = os.environ.get("MAILHUB_EMBED_URL", "http://172.17.0.1:8794")
COOKIE = "mh_session"
SESSION_DAYS = 180


class Hub:
    """Live events to each user's open web GUIs and apps."""

    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.subs: dict[int, set[web.WebSocketResponse]] = {}
        self.listeners: list = []  # called with (user_id, event) on the publishing thread (push.Pusher)

    def publish(self, user_id: int, event: dict) -> None:
        for fn in self.listeners:
            try:
                fn(user_id, event)
            except Exception:  # noqa: BLE001
                log.exception("event listener failed")
        if self.loop is None:
            return
        self.loop.call_soon_threadsafe(self._send, user_id, json.dumps(event, ensure_ascii=False))

    def _send(self, user_id: int, text: str) -> None:
        for ws in list(self.subs.get(user_id, ())):
            if not ws.closed:
                asyncio.ensure_future(ws.send_str(text))


class MailHub:
    def __init__(self):
        os.makedirs(os.path.join(DATA, "cache"), exist_ok=True)
        self.db = DB(os.path.join(DATA, "mailhub.db"))
        self.vault = Vault(os.path.join(DATA, "master.key"))
        with self.db.lock:
            self.db.conn.executescript(unsubscribe.SCHEMA + invites.SCHEMA)
        self.hub = Hub()
        self.tokens = msoauth.TokenCache()
        self.throttle = Throttle()
        self.workers: dict[int, AccountWorker] = {}
        self.spam = SpamFilter(self, EMBED_URL)
        self.calendar = CalendarAgent(self, EMBED_URL)
        self.drafts = Drafts(self)
        self.scheduler = Scheduler(self)
        self.calview = CalendarView(self)
        self.contacts = Contacts(self.db)
        self.relay = Relay()
        self.urgency = Urgency(self)
        self.pusher = Pusher(self.db, urgency=self.urgency)
        self.screening = Screening(self)
        self.hub.listeners.append(self.pusher.on_event)
        self.ms_flows: dict[str, dict] = {}
        self.parsed: OrderedDict[int, mime.Parsed] = OrderedDict()
        self._plock = threading.Lock()

    def cache_path(self, account_id: int, msg_id: int) -> str:
        return os.path.join(DATA, "cache", str(account_id), f"{msg_id}.eml")

    def ms_access_token(self, acct) -> str:
        client_id = self.db.get_setting("ms_client_id")
        if not client_id:
            raise msoauth.OAuthError("Microsoft sign-in isn't set up (no app client id)")
        tenant = PRESETS.get(acct["preset"], {}).get("tenant", "common")

        def get_refresh():
            return self.vault.open(self.db.one("SELECT secret_enc FROM accounts WHERE id=?", (acct["id"],))["secret_enc"])

        def save_refresh(tok):
            self.db.x("UPDATE accounts SET secret_enc=? WHERE id=?", (self.vault.seal(tok), acct["id"]))

        return self.tokens.access_token(acct["id"], client_id, tenant, get_refresh, save_refresh)

    def _thread_backfill(self) -> None:
        t = time.time()
        n = threads.backfill(self.db)
        if n:
            log.info("conversations worked out for %d messages in %.0f s", n, time.time() - t)

    def start_worker(self, account_id: int) -> None:
        old = self.workers.pop(account_id, None)
        if old:
            old.stop()
        a = self.db.one("SELECT kind FROM accounts WHERE id=?", (account_id,))
        w = (ThunderbirdWorker if a and a["kind"] == "thunderbird" else AccountWorker)(self, account_id)
        self.workers[account_id] = w
        w.start()

    def start_all(self) -> None:
        threading.Thread(target=self._thread_backfill, name="threads", daemon=True).start()
        for a in self.db.q("SELECT id FROM accounts"):
            self.start_worker(a["id"])

    def parse(self, msg_id: int, raw: bytes) -> mime.Parsed:
        with self._plock:
            p = self.parsed.get(msg_id)
            if p is not None:
                self.parsed.move_to_end(msg_id)
                return p
        p = mime.Parsed(raw)
        with self._plock:
            self.parsed[msg_id] = p
            while len(self.parsed) > 30:
                self.parsed.popitem(last=False)
        return p


# ====================================================================== helpers
def jerr(status: int, msg: str):
    return web.json_response({"error": msg}, status=status)


def user_of(request):
    u = request.get("user")
    if u is None:
        raise web.HTTPUnauthorized(text=json.dumps({"error": "not signed in"}), content_type="application/json")
    return u


def admin_of(request):
    u = user_of(request)
    if not u["is_admin"]:
        raise web.HTTPForbidden(text=json.dumps({"error": "admins only"}), content_type="application/json")
    return u


def remote_ip(request) -> str:
    return request.headers.get("Cf-Connecting-Ip") or request.remote or "?"


def secure(request) -> bool:
    return request.secure or request.headers.get("X-Forwarded-Proto") == "https" or "Cf-Visitor" in request.headers


def own_message(hub: MailHub, user, msg_id: int):
    r = hub.db.one("SELECT m.*, f.special, f.path, f.name AS folder_name, a.user_id, a.email AS account_email "
                   "FROM messages m JOIN folders f ON f.id=m.folder_id JOIN accounts a ON a.id=m.account_id "
                   "WHERE m.id=?", (msg_id,))
    if r is None or r["user_id"] != user["id"]:
        raise web.HTTPNotFound(text=json.dumps({"error": "message not found"}), content_type="application/json")
    return r


async def raw_of(hub: MailHub, row) -> bytes:
    path = hub.cache_path(row["account_id"], row["id"])
    if os.path.exists(path):
        return await asyncio.to_thread(lambda: open(path, "rb").read())
    w = hub.workers.get(row["account_id"])
    if w is None:
        raise web.HTTPServiceUnavailable(text=json.dumps({"error": "account not running"}), content_type="application/json")
    return await asyncio.wrap_future(w.call(w.raw, row["id"]))


async def parsed_of(hub: MailHub, row) -> mime.Parsed:
    raw = await raw_of(hub, row)
    return await asyncio.to_thread(hub.parse, row["id"], raw)


def msg_summary(r) -> dict:
    return {"id": r["id"], "account_id": r["account_id"], "folder_id": r["folder_id"], "subject": r["subject"] or "",
            "from_name": r["from_name"] or "", "from": r["from_addr"] or "", "date": r["date"], "seen": bool(r["seen"]),
            "flagged": bool(r["flagged"]), "answered": bool(r["answered"]), "has_att": bool(r["has_att"]),
            "snippet": r["snippet"] or "", "spam_note": r["spam_note"], "to": json.loads(r["to_json"] or "[]"),
            "suspicious": (r["risk"] or 0) >= SUSPICIOUS}


# ====================================================================== middleware
@web.middleware
async def auth_mw(request, handler):
    hub: MailHub = request.app["hub"]
    request["user"] = None
    tok = request.cookies.get(COOKIE)
    bearer = request.headers.get("Authorization", "")
    if bearer.startswith("Bearer "):
        tok = bearer[7:]
    if tok:
        th = token_hash(tok)
        row = hub.db.one("SELECT u.*, s.last_seen FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
                         (th,))
        if row and time.time() - row["last_seen"] < SESSION_DAYS * 86400:
            request["user"] = row
            request["session"] = th
            if time.time() - row["last_seen"] > 3600:
                hub.db.x("UPDATE sessions SET last_seen=? WHERE token_hash=?", (time.time(), th))
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.path.startswith("/api/"):
        # cross-site request guard: a custom header can't be sent cross-origin without CORS (which we don't allow)
        if request.headers.get("X-MailHub") != "1" and not bearer:
            return jerr(403, "missing X-MailHub header")
    try:
        resp = await handler(request)
    except web.HTTPException as e:
        raise e
    except (KeyError, ValueError) as e:
        return jerr(400, str(e))
    except Exception as e:  # noqa: BLE001
        log.exception("%s %s failed", request.method, request.path)
        return jerr(500, f"{type(e).__name__}: {e}")
    if request.path.startswith("/api/") and not isinstance(resp, web.WebSocketResponse):
        resp.headers.setdefault("Cache-Control", "no-store")
    elif request.path.startswith("/static/"):
        resp.headers.setdefault("Cache-Control", "no-cache")  # always ask; unchanged files cost a 304
    return resp


# ====================================================================== auth
routes = web.RouteTableDef()


@routes.get("/api/state")
async def state(request):
    hub: MailHub = request.app["hub"]
    n = hub.db.one("SELECT COUNT(*) n FROM users")["n"]
    u = request["user"]
    return web.json_response({
        "setup_needed": n == 0, "setup_allowed": n == 0 and is_lan(request.remote, request.headers),
        "user": None if u is None else {"id": u["id"], "username": u["username"], "display": u["display"],
                                         "is_admin": bool(u["is_admin"]), "spam_mode": u["spam_mode"]},
        "ms_configured": bool(hub.db.get_setting("ms_client_id")),
        "build": web_build(),
        "presets": {k: {kk: v[kk] for kk in ("label", "kind", "secret_label", "help", "help_url") if kk in v}
                    for k, v in PRESETS.items()
                    if not v.get("admin_only") or (u is not None and u["is_admin"])},
    })


def _login_response(request, hub: MailHub, user_id: int) -> web.Response:
    tok, th = new_token()
    hub.db.x("INSERT INTO sessions(token_hash, user_id, created, last_seen, agent) VALUES(?,?,?,?,?)",
             (th, user_id, time.time(), time.time(), request.headers.get("User-Agent", "")[:200]))
    resp = web.json_response({"ok": True, "token": tok})
    resp.set_cookie(COOKIE, tok, max_age=SESSION_DAYS * 86400, httponly=True, samesite="Lax", secure=secure(request),
                    path="/")
    return resp


@routes.post("/api/setup")
async def setup(request):
    hub: MailHub = request.app["hub"]
    if hub.db.one("SELECT COUNT(*) n FROM users")["n"]:
        return jerr(403, "already set up")
    if not is_lan(request.remote, request.headers):
        return jerr(403, "the first account can only be created from the home network")
    b = await request.json()
    username, pw = b["username"].strip(), b["password"]
    if len(pw) < 8 or not username:
        return jerr(400, "username and a password of at least 8 characters are required")
    h = await asyncio.to_thread(hash_password, pw)
    uid = hub.db.x("INSERT INTO users(username, display, pw_hash, is_admin, created) VALUES(?,?,?,1,?)",
                   (username, b.get("display") or username, h, time.time()))
    return _login_response(request, hub, uid)


@routes.post("/api/login")
async def login(request):
    hub: MailHub = request.app["hub"]
    b = await request.json()
    username, pw = (b.get("username") or "").strip(), b.get("password") or ""
    ip = remote_ip(request)
    if hub.throttle.blocked(ip, username):
        return jerr(429, "too many attempts, try again in 15 minutes")
    row = hub.db.one("SELECT * FROM users WHERE username=?", (username,))
    ok = row is not None and await asyncio.to_thread(check_password, pw, row["pw_hash"])
    if not ok:
        hub.throttle.fail(ip, username)
        await asyncio.sleep(0.5)
        return jerr(401, "wrong username or password")
    hub.throttle.ok(ip, username)
    log.info("login: %s from %s", username, ip)
    return _login_response(request, hub, row["id"])


@routes.post("/api/logout")
async def logout(request):
    hub: MailHub = request.app["hub"]
    if request.get("session"):
        hub.db.x("DELETE FROM sessions WHERE token_hash=?", (request["session"],))
    resp = web.json_response({"ok": True})
    resp.del_cookie(COOKIE, path="/")
    return resp


@routes.patch("/api/me")
async def me_update(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    if "spam_mode" in b and b["spam_mode"] in ("auto", "trial", "off"):
        hub.db.x("UPDATE users SET spam_mode=? WHERE id=?", (b["spam_mode"], u["id"]))
        if b["spam_mode"] == "trial":
            hub.spam.start_trial(u["id"])
    if b.get("display"):
        hub.db.x("UPDATE users SET display=? WHERE id=?", (b["display"][:80], u["id"]))
    return web.json_response({"ok": True})


@routes.post("/api/me/password")
async def me_password(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    if not await asyncio.to_thread(check_password, b.get("old", ""), u["pw_hash"]):
        return jerr(403, "current password is wrong")
    if len(b.get("new", "")) < 8:
        return jerr(400, "use at least 8 characters")
    h = await asyncio.to_thread(hash_password, b["new"])
    hub.db.x("UPDATE users SET pw_hash=? WHERE id=?", (h, u["id"]))
    hub.db.x("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (u["id"], request["session"]))
    return web.json_response({"ok": True})


# ====================================================================== household users (admin)
@routes.get("/api/users")
async def users_list(request):
    hub: MailHub = request.app["hub"]
    admin_of(request)
    rows = hub.db.q("SELECT u.id, u.username, u.display, u.is_admin, (SELECT COUNT(*) FROM accounts a WHERE "
                    "a.user_id=u.id) accounts FROM users u ORDER BY u.id")
    return web.json_response([dict(r) for r in rows])


@routes.post("/api/users")
async def users_add(request):
    hub: MailHub = request.app["hub"]
    admin_of(request)
    b = await request.json()
    if len(b.get("password", "")) < 8 or not b.get("username", "").strip():
        return jerr(400, "username and a password of at least 8 characters are required")
    if hub.db.one("SELECT id FROM users WHERE username=?", (b["username"].strip(),)):
        return jerr(409, "that username is taken")
    h = await asyncio.to_thread(hash_password, b["password"])
    uid = hub.db.x("INSERT INTO users(username, display, pw_hash, is_admin, created) VALUES(?,?,?,?,?)",
                   (b["username"].strip(), b.get("display") or b["username"].strip(), h, int(bool(b.get("is_admin"))),
                    time.time()))
    return web.json_response({"id": uid})


@routes.post("/api/users/{id}/password")
async def users_password(request):
    hub: MailHub = request.app["hub"]
    admin_of(request)
    b = await request.json()
    if len(b.get("password", "")) < 8:
        return jerr(400, "use at least 8 characters")
    h = await asyncio.to_thread(hash_password, b["password"])
    uid = int(request.match_info["id"])
    hub.db.x("UPDATE users SET pw_hash=? WHERE id=?", (h, uid))
    hub.db.x("DELETE FROM sessions WHERE user_id=?", (uid,))
    return web.json_response({"ok": True})


@routes.delete("/api/users/{id}")
async def users_delete(request):
    hub: MailHub = request.app["hub"]
    me = admin_of(request)
    uid = int(request.match_info["id"])
    if uid == me["id"]:
        return jerr(400, "you can't delete yourself")
    for a in hub.db.q("SELECT id FROM accounts WHERE user_id=?", (uid,)):
        await _remove_account(hub, a["id"])
    hub.db.x("DELETE FROM users WHERE id=?", (uid,))
    return web.json_response({"ok": True})


@routes.get("/api/admin/settings")
async def admin_settings(request):
    hub: MailHub = request.app["hub"]
    admin_of(request)
    return web.json_response({"ms_client_id": hub.db.get_setting("ms_client_id", "")})


@routes.post("/api/admin/settings")
async def admin_settings_set(request):
    hub: MailHub = request.app["hub"]
    admin_of(request)
    b = await request.json()
    if "ms_client_id" in b:
        cid = (b["ms_client_id"] or "").strip()
        if cid and not re.fullmatch(r"[0-9a-fA-F-]{36}", cid):
            return jerr(400, "that doesn't look like an Application (client) ID")
        hub.db.set_setting("ms_client_id", cid)
    return web.json_response({"ok": True})


# ====================================================================== mail accounts
def _account_json(hub: MailHub, a) -> dict:
    return {"id": a["id"], "email": a["email"], "name": a["name"], "preset": a["preset"], "kind": a["kind"],
            "status": a["status"], "error": a["error"], "archive_folder": a["archive_folder"],
            "signature": a["signature"] or "",
            **dict(zip(("attach_limit", "attach_limit_of"), attach_limit(a))),
            "label": PRESETS.get(a["preset"], {}).get("label", a["preset"])}


SIGNATURE_MAX = 20000
_SIG_DROP = re.compile(r"<(script|style|iframe|frame|object|embed|form|link|meta|base|title)\b.*?(</\1\s*>|$)",
                       re.I | re.S)
_SIG_TAG = re.compile(r"<(input|button|textarea|select)\b[^>]*>", re.I)
_SIG_ATTR = re.compile(r"""\s(on\w+|srcdoc)\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_SIG_JS = re.compile(r"""(href|src)\s*=\s*(["']?)\s*(javascript|vbscript|data:text/html)[^"'\s>]*\2""", re.I)


def clean_signature(html: str) -> str:
    """A mail account's signature (HTML the user pasted or typed): no scripts, frames, forms or event handlers."""
    s = (html or "")[:SIGNATURE_MAX]
    s = _SIG_DROP.sub("", s)
    s = _SIG_TAG.sub("", s)
    s = _SIG_ATTR.sub("", s)
    s = _SIG_JS.sub(lambda m: m.group(1) + '=""', s)
    return s.strip()


@routes.get("/api/accounts")
async def accounts_list(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    return web.json_response([_account_json(hub, a) for a in
                              hub.db.q("SELECT * FROM accounts WHERE user_id=? ORDER BY sort, id", (u["id"],))])


def _test_imap_smtp(cfg: dict, secret: str) -> None:
    c = imapclient.IMAPClient(cfg["imap_host"], port=cfg["imap_port"], ssl=True,
                              ssl_context=tls_context(cfg["imap_host"]), timeout=30)
    try:
        c.login(cfg["username"], secret)
    except imapclient.exceptions.LoginError as e:
        raise ValueError(f"The mail server refused the sign-in: {e}") from e
    finally:
        try:
            c.logout()
        except Exception:
            pass
    ctx = tls_context(cfg["smtp_host"])
    if cfg["smtp_tls"] == "ssl":
        s = smtplib.SMTP_SSL(cfg["smtp_host"], cfg["smtp_port"], context=ctx, timeout=30)
    else:
        s = smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=30)
        s.starttls(context=ctx)
    try:
        s.login(cfg["username"], secret)
    except smtplib.SMTPAuthenticationError as e:
        raise ValueError(f"Sending server refused the sign-in: {e.smtp_error.decode(errors='replace')[:200]}") from e
    finally:
        try:
            s.quit()
        except Exception:
            pass


@routes.post("/api/accounts")
async def accounts_add(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    preset = PRESETS.get(b.get("preset"))
    if not preset or preset["kind"] != "imap":
        return jerr(400, "unknown account type")
    email_addr = (b.get("email") or "").strip()
    secret = (b.get("secret") or "").strip()
    if b.get("preset") == "gmail":
        secret = secret.replace(" ", "")
    if "@" not in email_addr or not secret:
        return jerr(400, "email address and password are required")
    cfg = {
        "imap_host": b.get("imap_host") or preset["imap"][0], "imap_port": int(b.get("imap_port") or preset["imap"][1]),
        "smtp_host": b.get("smtp_host") or preset["smtp"][0], "smtp_port": int(b.get("smtp_port") or preset["smtp"][1]),
        "smtp_tls": b.get("smtp_tls") or preset["smtp"][2], "username": b.get("username") or email_addr,
    }
    if not cfg["imap_host"] or not cfg["smtp_host"]:
        return jerr(400, "server names are required for this account type")
    if hub.db.one("SELECT id FROM accounts WHERE user_id=? AND lower(email)=lower(?)", (u["id"], email_addr)):
        return jerr(409, "this address is already added")
    try:
        await asyncio.to_thread(_test_imap_smtp, cfg, secret)
    except ValueError as e:
        return jerr(400, str(e))
    except OSError as e:
        return jerr(400, f"Couldn't reach the mail server: {e}")
    aid = hub.db.x(
        "INSERT INTO accounts(user_id, kind, preset, email, name, imap_host, imap_port, smtp_host, smtp_port, smtp_tls, "
        "username, secret_enc, saves_sent, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (u["id"], "imap", b["preset"], email_addr, b.get("name") or u["display"], cfg["imap_host"], cfg["imap_port"],
         cfg["smtp_host"], cfg["smtp_port"], cfg["smtp_tls"], cfg["username"], hub.vault.seal(secret),
         preset["saves_sent"], time.time()))
    hub.start_worker(aid)
    log.info("account added: %s (%s) for user %s", aid, b["preset"], u["id"])
    return web.json_response(_account_json(hub, hub.db.one("SELECT * FROM accounts WHERE id=?", (aid,))))


@routes.post("/api/accounts/microsoft")
async def ms_start(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    preset = PRESETS.get(b.get("preset"))
    if not preset or preset["kind"] != "microsoft":
        return jerr(400, "unknown account type")
    client_id = hub.db.get_setting("ms_client_id")
    if not client_id:
        return jerr(400, "Microsoft sign-in isn't set up yet: an admin has to enter the app's client ID in Settings")
    try:
        r = await asyncio.to_thread(msoauth.start_device_flow, client_id, preset["tenant"])
    except msoauth.OAuthError as e:
        return jerr(400, str(e))
    flow = secrets.token_urlsafe(12)
    hub.ms_flows[flow] = {"user_id": u["id"], "preset": b["preset"], "state": "pending", "error": None,
                          "account_id": None, "name": b.get("name") or u["display"]}
    asyncio.ensure_future(_ms_poll(hub, flow, client_id, preset, r))
    return web.json_response({"flow": flow, "user_code": r["user_code"], "verification_uri": r["verification_uri"],
                              "expires_in": r.get("expires_in", 900)})


async def _ms_poll(hub: MailHub, flow: str, client_id: str, preset: dict, r: dict) -> None:
    f = hub.ms_flows[flow]
    deadline = time.time() + int(r.get("expires_in", 900))
    interval = int(r.get("interval", 5))
    try:
        while time.time() < deadline:
            await asyncio.sleep(interval)
            res = await asyncio.to_thread(msoauth.poll_device_flow, client_id, preset["tenant"], r["device_code"])
            if res.get("pending"):
                continue
            claims = msoauth.id_claims(res)
            email_addr = (claims.get("email") or claims.get("preferred_username") or "").strip()
            if not email_addr or not res.get("refresh_token"):
                raise msoauth.OAuthError("Microsoft didn't return the account's address or a refresh token")
            existing = hub.db.one("SELECT id FROM accounts WHERE user_id=? AND lower(email)=lower(?)",
                                  (f["user_id"], email_addr))
            sealed = hub.vault.seal(res["refresh_token"])
            if existing:
                hub.db.x("UPDATE accounts SET secret_enc=?, status='new', error=NULL WHERE id=?", (sealed, existing["id"]))
                aid = existing["id"]
                hub.tokens.forget(aid)
            else:
                aid = hub.db.x(
                    "INSERT INTO accounts(user_id, kind, preset, email, name, imap_host, imap_port, smtp_host, smtp_port, "
                    "smtp_tls, username, secret_enc, saves_sent, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f["user_id"], "microsoft", f["preset"], email_addr, f["name"], preset["imap"][0], preset["imap"][1],
                     preset["smtp"][0], preset["smtp"][1], preset["smtp"][2], email_addr, sealed, preset["saves_sent"],
                     time.time()))
            hub.start_worker(aid)
            f.update(state="done", account_id=aid)
            log.info("microsoft account %s added for user %s", aid, f["user_id"])
            return
        f.update(state="error", error="The sign-in code expired. Start again.")
    except msoauth.OAuthError as e:
        f.update(state="error", error=str(e))
    except Exception as e:  # noqa: BLE001
        log.exception("microsoft sign-in failed")
        f.update(state="error", error=f"{type(e).__name__}: {e}")


@routes.get("/api/accounts/microsoft/{flow}")
async def ms_poll(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    f = hub.ms_flows.get(request.match_info["flow"])
    if not f or f["user_id"] != u["id"]:
        return jerr(404, "unknown sign-in")
    return web.json_response({k: f[k] for k in ("state", "error", "account_id")})


@routes.get("/api/thunderbird/accounts")
async def tb_accounts(request):
    """Accounts signed in to the server's Thunderbird, and which MailHub account (if any) reads each."""
    hub: MailHub = request.app["hub"]
    admin_of(request)
    try:
        accts = await asyncio.to_thread(Bridge().accounts)
    except BridgeDown as e:
        return jerr(503, f"Thunderbird isn't reachable: {e}")
    except BridgeError as e:
        return jerr(502, str(e))
    claimed = {r["imap_host"]: r for r in hub.db.q(
        "SELECT a.imap_host, u.display FROM accounts a JOIN users u ON u.id=a.user_id WHERE a.kind='thunderbird'")}
    out = []
    for a in accts:
        if a.get("type") not in ("imap", "pop3", "ews", "owl", "exchange"):
            continue  # Local Folders, news, feeds
        ident = (a.get("identities") or [{}])[0]
        out.append({"id": a["id"], "name": a.get("name"), "email": ident.get("email") or a.get("name"),
                    "type": a.get("type"), "used_by": claimed[a["id"]]["display"] if a["id"] in claimed else None})
    return web.json_response(out)


@routes.post("/api/accounts/thunderbird")
async def tb_add(request):
    hub: MailHub = request.app["hub"]
    u = admin_of(request)
    b = await request.json()
    tb_id = str(b.get("tb_account") or "")
    try:
        accts = await asyncio.to_thread(Bridge().accounts)
    except (BridgeDown, BridgeError) as e:
        return jerr(503, f"Thunderbird isn't reachable: {e}")
    acc = next((a for a in accts if a["id"] == tb_id), None)
    if acc is None:
        return jerr(404, "Thunderbird doesn't have that account")
    if hub.db.one("SELECT id FROM accounts WHERE kind='thunderbird' AND imap_host=?", (tb_id,)):
        return jerr(409, "this Thunderbird account is already in MailHub")
    ident = (acc.get("identities") or [{}])[0]
    email_addr = ident.get("email") or acc.get("name") or tb_id
    if hub.db.one("SELECT id FROM accounts WHERE user_id=? AND lower(email)=lower(?)", (u["id"], email_addr)):
        return jerr(409, "this address is already added")
    aid = hub.db.x(
        "INSERT INTO accounts(user_id, kind, preset, email, name, imap_host, username, saves_sent, created) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (u["id"], "thunderbird", "thunderbird", email_addr, ident.get("name") or u["display"], tb_id, email_addr, 1,
         time.time()))
    hub.start_worker(aid)
    log.info("thunderbird account %s added for user %s", aid, u["id"])
    return web.json_response(_account_json(hub, hub.db.one("SELECT * FROM accounts WHERE id=?", (aid,))))


def _owned_account(hub, u, aid):
    a = hub.db.one("SELECT * FROM accounts WHERE id=? AND user_id=?", (aid, u["id"]))
    if a is None:
        raise web.HTTPNotFound(text=json.dumps({"error": "account not found"}), content_type="application/json")
    return a


@routes.patch("/api/accounts/{id}")
async def accounts_update(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    a = _owned_account(hub, u, int(request.match_info["id"]))
    b = await request.json()
    if "name" in b:
        hub.db.x("UPDATE accounts SET name=? WHERE id=?", (b["name"][:80], a["id"]))
    if "archive_folder" in b:
        hub.db.x("UPDATE accounts SET archive_folder=? WHERE id=?", (b["archive_folder"] or None, a["id"]))
    if "signature" in b:
        hub.db.x("UPDATE accounts SET signature=? WHERE id=?", (clean_signature(str(b["signature"] or "")) or None, a["id"]))
    if b.get("secret") and a["kind"] == "imap":
        secret = b["secret"].strip().replace(" ", "") if a["preset"] == "gmail" else b["secret"].strip()
        cfg = {k: a[k] for k in ("imap_host", "imap_port", "smtp_host", "smtp_port", "smtp_tls", "username")}
        try:
            await asyncio.to_thread(_test_imap_smtp, cfg, secret)
        except (ValueError, OSError) as e:
            return jerr(400, str(e))
        hub.db.x("UPDATE accounts SET secret_enc=? WHERE id=?", (hub.vault.seal(secret), a["id"]))
        hub.start_worker(a["id"])
    return web.json_response({"ok": True})


async def _remove_account(hub: MailHub, aid: int) -> None:
    w = hub.workers.pop(aid, None)
    if w:
        w.stop()
    ids = [r["id"] for r in hub.db.q("SELECT id FROM messages WHERE account_id=?", (aid,))]
    await asyncio.to_thread(hub.db.delete_message_rows, ids)
    hub.db.x("DELETE FROM accounts WHERE id=?", (aid,))
    shutil.rmtree(os.path.join(DATA, "cache", str(aid)), ignore_errors=True)
    hub.tokens.forget(aid)


@routes.delete("/api/accounts/{id}")
async def accounts_delete(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    a = _owned_account(hub, u, int(request.match_info["id"]))
    await _remove_account(hub, a["id"])
    log.info("account removed: %s", a["id"])
    return web.json_response({"ok": True})


# ====================================================================== folders and lists
@routes.get("/api/folders")
async def folders(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    out = []
    for a in hub.db.q("SELECT * FROM accounts WHERE user_id=? ORDER BY sort, id", (u["id"],)):
        fl = [dict(f) for f in hub.db.q("SELECT id, path, name, delim, special, total, unread, synced_at FROM folders "
                                        "WHERE account_id=?", (a["id"],))
              if f["special"] not in ("all", "important", "starred")]
        fl.sort(key=lambda f: (SPECIAL_ORDER.get(f["special"], 9), f["path"].lower()))
        out.append(dict(_account_json(hub, a), folders=fl))
    return web.json_response(out)


MSG_COLS = ("m.id, m.account_id, m.folder_id, m.subject, m.from_name, m.from_addr, m.date, m.seen, m.flagged, "
            "m.answered, m.has_att, m.snippet, m.spam_note, m.to_json, m.risk")


@routes.get("/api/messages")
async def messages(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    q = request.query
    folder = q.get("folder", "inbox")
    limit = min(int(q.get("limit", 60)), 200)
    where, args = [], []
    if folder.isdigit():
        f = hub.db.one("SELECT f.id FROM folders f JOIN accounts a ON a.id=f.account_id WHERE f.id=? AND a.user_id=?",
                       (int(folder), u["id"]))
        if f is None:
            return jerr(404, "folder not found")
        where.append("m.folder_id=?")
        args.append(f["id"])
        join = ""
    else:
        join = " JOIN folders f ON f.id=m.folder_id JOIN accounts a ON a.id=m.account_id"
        where.append("a.user_id=?")
        args.append(u["id"])
        if folder == "inbox":
            where.append("f.special='inbox'")
        elif folder == "unread":
            where.append("m.seen=0 AND f.special IN ('inbox')")
        elif folder == "flagged":
            where.append("m.flagged=1 AND f.special IS NOT 'trash' AND f.special IS NOT 'junk'")
        elif folder == "junk":
            where.append("f.special='junk'")
        else:
            return jerr(400, "unknown view")
    if q.get("threads") == "1":   # conversations: one row for each, standing for its newest mail in this view
        before = (float(q["before_date"]), int(q.get("before_id", 0))) if q.get("before_date") else None
        if folder.isdigit():
            groups = threads.page(hub.db, u["id"], "m.folder_id=?", args, limit, before)
        else:
            groups = threads.page(hub.db, u["id"], " AND ".join(where[1:]), args[1:], limit, before)
        marks = ",".join("?" * len(groups))
        rows = {r["id"]: r for r in hub.db.q(f"SELECT {MSG_COLS} FROM messages m WHERE m.id IN ({marks})", [g["id"] for g in groups])}
        out = []
        for g in groups:
            s = msg_summary(rows[g["id"]])
            s.update(seen=not g["unread"], flagged=g["flagged"],
                     thread={"count": g["count"], "ids": g["ids"], "unread": g["unread"], "people": g["people"]})
            out.append(s)
        return web.json_response({"messages": out, "more": len(groups) == limit})
    if q.get("before_date"):
        where.append("(m.date < ? OR (m.date = ? AND m.id < ?))")
        bd = float(q["before_date"])
        args += [bd, bd, int(q.get("before_id", 0))]
    sql = (f"SELECT {MSG_COLS} FROM messages m{join} WHERE {' AND '.join(where)} "
           f"ORDER BY m.date DESC, m.id DESC LIMIT ?")
    rows = hub.db.q(sql, (*args, limit))
    return web.json_response({"messages": [msg_summary(r) for r in rows], "more": len(rows) == limit})


@routes.get("/api/search")
async def search(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    q = request.query
    text = (q.get("q") or "").strip()
    who, after, before, attached = (q.get("from") or "").strip(), q.get("after"), q.get("before"), q.get("attachment") == "1"
    # the same filters typed into the box: from:anna after:2026-11-01 before:2026-12 has:attachment

    def typed(m):
        nonlocal who, after, before, attached
        key, value = m[1].lower(), m[2].strip('"')
        if key == "from":
            who = value
        elif key == "after":
            after = value
        elif key == "before":
            before = value
        elif value.lower().startswith("att"):
            attached = True
        else:
            return m[0]
        return " "
    text = re.sub(r'(?<!\S)(from|after|before|has):("[^"]+"|\S+)', typed, text, flags=re.I).strip()
    where, args = ["a.user_id=?"], [u["id"]]
    try:
        for value, op in ((after, ">="), (before, "<")):
            if value:
                y, m, d = (int(x) for x in (value.split("-") + ["1", "1"])[:3])
                where.append(f"m.date{op}?")
                args.append(dt.datetime(y, m, d, tzinfo=LOCAL_TZ).timestamp())
    except ValueError:
        return jerr(400, "write dates like 2026-12-31")
    if who:
        like = "%" + who.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(m.from_addr LIKE ? ESCAPE '\\' OR m.from_name LIKE ? ESCAPE '\\')")
        args += [like, like]
    if (q.get("account") or "").isdigit():
        where.append("m.account_id=?")
        args.append(int(q["account"]))
    if attached:
        where.append("m.has_att=1")
    filtered = len(where) > 1
    if (q.get("folder") or "").isdigit():
        where.append("m.folder_id=?")
        args.append(int(q["folder"]))
    if not text and not filtered:
        return web.json_response({"messages": [], "more": False})
    frm = "messages m JOIN accounts a ON a.id=m.account_id"
    if len(text) >= 3:
        frm = "msg_fts JOIN messages m ON m.id=msg_fts.rowid JOIN accounts a ON a.id=m.account_id"
        where.append("msg_fts MATCH ?")
        args.append('"' + text.replace('"', '""') + '"')
    elif text:
        # 1-2 characters (common in Chinese) are below the trigram index: scan instead
        frm = "msg_fts JOIN messages m ON m.id=msg_fts.rowid JOIN accounts a ON a.id=m.account_id"
        where.append("(msg_fts.subject LIKE ? OR msg_fts.sender LIKE ? OR msg_fts.body LIKE ?)")
        args += [f"%{text}%"] * 3
    rows = await asyncio.to_thread(hub.db.q, f"SELECT {MSG_COLS} FROM {frm} WHERE {' AND '.join(where)} "
                                             f"ORDER BY m.date DESC LIMIT 200", args)
    return web.json_response({"messages": [msg_summary(r) for r in rows], "more": False})


# ====================================================================== one message
@routes.get("/api/messages/{id}")
async def message(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    p = await parsed_of(hub, r)
    msg = p.msg
    out = msg_summary(r)
    out.update({
        "cc": json.loads(r["cc_json"] or "[]"), "reply_to": r["reply_to"], "folder_special": r["special"],
        "folder_name": r["folder_name"], "account_email": r["account_email"], "msgid": r["msgid"],
        "attachments": [a for a in p.attachments if not a["inline"] or not p.html],
        "list_unsubscribe": str(msg.get("List-Unsubscribe", "") or "")[:500],
        "risk_reasons": json.loads(r["risk_note"]) if r["risk_note"] else [],
        "has_invite": any(a["type"] == "text/calendar" or a["name"].lower().endswith(".ics") for a in p.attachments)
                      and (r["risk"] or 0) < SUSPICIOUS,
    })
    changes = hub.db.q("SELECT * FROM cal_events WHERE user_id=? AND message_id=? AND prev IS NOT NULL", (u["id"], r["id"]))
    out["event_changes"] = [{"id": e["id"], "title": e["title"], "change": _change_of(e), "cancelled": e["status"] == "cancelled"}
                            for e in changes if _change_of(e)]
    # mail that looks like phishing gets no button: answering it only confirms the address
    un = unsubscribe.options(msg) if (r["risk"] or 0) < SUSPICIOUS else None
    if un:
        out["unsubscribe"] = {"how": un["how"], "url": un["url"] if un["how"] == "link" else None,
                              "done": unsubscribe.when(hub.db, u["id"], r["from_addr"])}
    return web.json_response(out)


@routes.get("/api/messages/{id}/thread")
async def message_thread(request):
    """The whole conversation of a message, oldest first, the user's own answers included."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    ids = threads.members(hub.db, u["id"], r)[-200:]
    rows = {x["id"]: x for x in hub.db.q(f"SELECT {MSG_COLS}, f.special FROM messages m JOIN folders f ON f.id=m.folder_id "
                                         f"WHERE m.id IN ({','.join('?' * len(ids))})", ids)}
    return web.json_response({"messages": [{**msg_summary(rows[i]), "folder_special": rows[i]["special"]}
                                           for i in ids if i in rows]})


@routes.post("/api/messages/{id}/unsubscribe")
async def message_unsubscribe(request):
    """Leaves the mailing list the way the mail says to (a web page is opened by the app instead)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    if (r["risk"] or 0) >= SUSPICIOUS:
        return jerr(409, "this message looks like phishing, so MailHub won't answer it")
    un = unsubscribe.options((await parsed_of(hub, r)).msg)
    if un is None:
        return jerr(404, "this mail has no unsubscribe address")
    a = _owned_account(hub, u, r["account_id"])
    try:
        if un["how"] == "one-click":
            await asyncio.to_thread(unsubscribe.one_click, un["url"])
        elif un["how"] == "mail":
            w = hub.workers.get(a["id"])
            if w is None:
                return jerr(503, "account isn't running")
            await asyncio.wrap_future(w.call(w.send, unsubscribe.mail(a, un["mailto"]), None))
    except (smtplib.SMTPException, OSError, RuntimeError, msoauth.OAuthError) as e:
        return jerr(502, str(e) if un["how"] == "one-click" else send_error(e, a))
    unsubscribe.remember(hub.db, u["id"], r["from_addr"] or "", un["how"])
    log.info("unsubscribed user %s from a list (%s)", u["id"], un["how"])
    return web.json_response({"ok": True, "how": un["how"], "url": un.get("url") if un["how"] == "link" else None})


async def _invite_of(hub, u, r):
    if (r["risk"] or 0) >= SUSPICIOUS:
        return None
    p = await parsed_of(hub, r)
    return await asyncio.to_thread(lambda: invites.find(p, hub.calendar._my_addrs(u["id"]), r["account_email"]))


@routes.get("/api/messages/{id}/invite")
async def message_invite(request):
    """The invitation in a mail, the answer already given, and what else is in the calendar then."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    inv = await _invite_of(hub, u, r)
    if inv is None:
        return web.json_response({"invite": None})
    out = {k: v for k, v in inv.items() if k not in ("event", "uid", "sequence", "occurrence")}
    out["answer"] = invites.answered(hub.db, u["id"], inv)
    out["past"] = inv["end"] < time.time() and not inv["repeats"]
    try:
        out["clashes"] = [] if out["past"] else await asyncio.wait_for(
            asyncio.to_thread(invites.clashes, hub, u["id"], inv), 15)
    except KeyError:
        out["clashes"] = None      # no calendar connected
    except (CalDAVError, asyncio.TimeoutError) as e:
        log.info("clash check failed: %s", type(e).__name__)
        out["clashes"] = None
    return web.json_response({"invite": out})


@routes.post("/api/messages/{id}/invite")
async def message_invite_answer(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    answer = (await request.json()).get("answer")
    if answer not in invites.ANSWERS:
        return jerr(400, "answer accepted, tentative or declined")
    inv = await _invite_of(hub, u, r)
    if inv is None:
        return jerr(404, "there's no invitation to answer in this mail")
    a = _owned_account(hub, u, r["account_id"])
    w = hub.workers.get(a["id"])
    if w is None:
        return jerr(503, "account isn't running")
    as_file = a["kind"] == "thunderbird"
    try:
        await asyncio.wrap_future(w.call(w.send, invites.reply(a, inv, answer, as_file), None))
    except (smtplib.SMTPException, OSError, RuntimeError, msoauth.OAuthError) as e:
        return jerr(502, send_error(e, a))
    invites.remember(hub.db, u["id"], inv, answer)
    log.info("user %s answered an invitation: %s", u["id"], answer)
    note = None
    try:   # the calendar follows the answer
        await asyncio.to_thread(hub.calendar.follow_answer, u["id"], r["id"], "ics:" + inv["uid"], answer, bool(inv["occurrence"]))
    except Exception as e:  # noqa: BLE001  the answer is sent either way
        log.warning("calendar after an answer: %s: %s", type(e).__name__, e)
        note = "The answer was sent, but the calendar couldn't be updated."
    return web.json_response({"ok": True, "answer": answer, "as_file": as_file, "note": note})


@routes.get("/api/messages/{id}/body")
async def message_body(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    p = await parsed_of(hub, r)
    html = mime.display_html(p, r["id"], links=(r["risk"] or 0) < SUSPICIOUS or request.query.get("links") == "1")
    resp = web.Response(text=html, content_type="text/html", charset="utf-8")
    resp.headers["Content-Security-Policy"] = mime.DISPLAY_CSP
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Cache-Control"] = "private, max-age=300"
    return resp


async def _part_response(hub, r, idx: int, download: bool):
    p = await parsed_of(hub, r)
    data, ctype, name = p.part_bytes(idx)
    resp = web.Response(body=data, content_type=ctype if "/" in ctype else "application/octet-stream")
    disp = "attachment" if download else "inline"
    from urllib.parse import quote
    resp.headers["Content-Disposition"] = f"{disp}; filename*=UTF-8''{quote(name)}"
    resp.headers["Cache-Control"] = "private, max-age=3600"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if ctype in ("text/html", "image/svg+xml", "application/xhtml+xml"):
        resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"
    return resp


@routes.get("/api/messages/{id}/cid/{cid:.+}")
async def message_cid(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    p = await parsed_of(hub, r)
    from urllib.parse import unquote
    idx = p.by_cid(unquote(request.match_info["cid"]))
    if idx is None:
        return jerr(404, "no such image")
    return await _part_response(hub, r, idx, False)


@routes.get("/api/messages/{id}/att/{index}")
async def message_att(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    return await _part_response(hub, r, int(request.match_info["index"]), request.query.get("download") == "1")


@routes.get("/api/messages/{id}/raw")
async def message_raw(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    raw = await raw_of(hub, r)
    resp = web.Response(body=raw, content_type="message/rfc822")
    resp.headers["Content-Disposition"] = f'attachment; filename="message-{r["id"]}.eml"'
    return resp


@routes.get("/api/messages/{id}/quote")
async def message_quote(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    r = own_message(hub, u, int(request.match_info["id"]))
    p = await parsed_of(hub, r)
    sender = f"{r['from_name']} <{r['from_addr']}>" if r["from_name"] else r["from_addr"]
    date_str = formatdate(r["date"] or time.time(), localtime=True)
    text, html = mime.quote_for_reply(p, sender, date_str)
    html = re.sub(r"""(["'(])cid:([^"')\s>]+)""", lambda m: f"{m.group(1)}/api/messages/{r['id']}/cid/{m.group(2)}", html)
    reply_to = mime.addresses(r["reply_to"] or "") or [{"name": r["from_name"], "email": r["from_addr"]}]
    mine = hub.spam.own_addrs(u["id"])
    to_all = [a for a in json.loads(r["to_json"] or "[]") + json.loads(r["cc_json"] or "[]")
              if a.get("email") and a["email"] not in mine]
    fwd_head = (f"---------- Forwarded message ----------<br>From: {mime.htmllib.escape(sender)}<br>Date: {date_str}<br>"
                f"Subject: {mime.htmllib.escape(r['subject'] or '')}<br>To: "
                + mime.htmllib.escape(", ".join(a["email"] for a in json.loads(r["to_json"] or "[]"))) + "<br><br>")
    body_only = p.html or ("<div style='white-space:pre-wrap'>" + mime.htmllib.escape(p.text or "") + "</div>")
    m = re.search(r"<body[^>]*>(.*)</body>", body_only, re.S | re.I)
    body_only = mime._SCRIPT.sub("", m.group(1) if m else body_only)
    body_only = re.sub(r"""(["'(])cid:([^"')\s>]+)""",
                       lambda mm: f"{mm.group(1)}/api/messages/{r['id']}/cid/{mm.group(2)}", body_only)
    return web.json_response({
        "subject": r["subject"] or "", "reply_html": html, "forward_html": fwd_head + body_only,
        "reply_to": reply_to, "reply_all_cc": [a for a in to_all if a["email"] not in {x["email"] for x in reply_to}],
        "account_id": r["account_id"], "msgid": r["msgid"], "refs": r["refs"],
        "attachments": [a for a in p.attachments if not a["inline"]],
    })


# ====================================================================== actions and undo
ACTIONS = {"read", "unread", "flag", "unflag", "archive", "delete", "move", "spam", "notspam"}


@routes.post("/api/actions")
async def actions(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    action = b["action"]
    if action not in ACTIONS:
        return jerr(400, "unknown action")
    ids = [int(i) for i in b["ids"]][:500]
    if not ids:
        return web.json_response({"ok": True})
    marks = ",".join("?" * len(ids))
    rows = hub.db.q(f"SELECT m.id, m.account_id FROM messages m JOIN accounts a ON a.id=m.account_id "
                    f"WHERE m.id IN ({marks}) AND a.user_id=?", (*ids, u["id"]))
    by_acct: dict[int, list[int]] = {}
    for r in rows:
        by_acct.setdefault(r["account_id"], []).append(r["id"])
    undo_moves = []
    if action in ("spam", "notspam"):
        hub.spam.label(u["id"], [r["id"] for r in rows], action == "spam")
    for aid, mids in by_acct.items():
        w = hub.workers.get(aid)
        if w is None:
            return jerr(503, "account isn't running")
        if action in ("read", "unread", "flag", "unflag"):
            flag = "seen" if action in ("read", "unread") else "flagged"
            await asyncio.wrap_future(w.call(w.set_flag, mids, flag, action in ("read", "flag")))
        elif action == "archive":
            undo_moves += [(aid, *m) for m in await asyncio.wrap_future(w.call(w.archive, mids))]
        elif action == "delete":
            undo_moves += [(aid, *m) for m in await asyncio.wrap_future(
                w.call(w.delete, mids, bool(b.get("permanently"))))]
        elif action == "move":
            fid = int(b["folder_id"])
            if not hub.db.one("SELECT id FROM folders WHERE id=? AND account_id=?", (fid, aid)):
                return jerr(400, "can only move within the same account")
            undo_moves += [(aid, *m) for m in await asyncio.wrap_future(w.call(w.move, mids, fid))]
        elif action in ("spam", "notspam"):
            undo_moves += [(aid, *m) for m in await asyncio.wrap_future(
                w.call(w.to_special, mids, "junk" if action == "spam" else "inbox"))]
    out = {"ok": True}
    if undo_moves:
        tok = secrets.token_urlsafe(12)
        hub.db.x("INSERT INTO undo(token, user_id, payload, ts) VALUES(?,?,?,?)",
                 (tok, u["id"], json.dumps(undo_moves), time.time()))
        hub.db.x("DELETE FROM undo WHERE ts < ?", (time.time() - 86400,))
        out["undo"] = tok
    return web.json_response(out)


async def _move_back(hub: MailHub, moves) -> None:
    groups: dict[tuple[int, int], list[int]] = {}
    for aid, mid, fid in moves:
        groups.setdefault((aid, fid), []).append(mid)
    for (aid, fid), mids in groups.items():
        w = hub.workers.get(aid)
        if w:
            await asyncio.wrap_future(w.call(w.move, mids, fid))


@routes.post("/api/undo")
async def undo(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    row = hub.db.one("SELECT * FROM undo WHERE token=? AND user_id=?", (b["token"], u["id"]))
    if row is None:
        return jerr(404, "nothing to undo")
    hub.db.x("DELETE FROM undo WHERE token=?", (b["token"],))
    await _move_back(hub, json.loads(row["payload"]))
    return web.json_response({"ok": True})


# ====================================================================== sending
@routes.post("/api/send")
async def send(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    a = _owned_account(hub, u, int(b["account_id"]))
    to = mime.addresses(b.get("to", ""))
    cc = mime.addresses(b.get("cc", ""))
    bcc = mime.addresses(b.get("bcc", ""))
    if not (to or cc or bcc):
        return jerr(400, "add at least one recipient")
    msg = EmailMessage()
    msg["From"] = formataddr((a["name"] or "", a["email"]))
    fmt = lambda lst: ", ".join(formataddr((x["name"], x["email"])) for x in lst)  # noqa: E731
    if to:
        msg["To"] = fmt(to)
    if cc:
        msg["Cc"] = fmt(cc)
    if bcc:
        msg["Bcc"] = fmt(bcc)
    msg["Subject"] = b.get("subject", "")
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=a["email"].split("@")[-1])
    reply_id = None
    if b.get("reply_to_id"):
        orig = own_message(hub, u, int(b["reply_to_id"]))
        reply_id = orig["id"]
        if orig["msgid"]:
            msg["In-Reply-To"] = orig["msgid"]
            refs = " ".join(x for x in (orig["refs"] or "").split() if x.startswith("<"))
            msg["References"] = (refs + " " + orig["msgid"]).strip()
    html = b.get("html") or ""
    # inline images from quoted mail: turn our /api/... links back into cid: parts
    related = []
    for m in set(re.findall(r"/api/messages/(\d+)/cid/([^\"')\s>]+)", html)):
        related.append(m)
    text = mime.html_to_text(html) if html else (b.get("text") or "")
    msg.set_content(text)
    if html:
        doc = html if "<html" in html.lower() else (
            "<!doctype html><html><head><meta charset='utf-8'></head><body>" + html + "</body></html>")
        for mid, cid in related:
            doc = doc.replace(f"/api/messages/{mid}/cid/{cid}", f"cid:{cid}")
        msg.add_alternative(doc, subtype="html")
        if related:
            html_part = msg.get_payload()[1]
            from urllib.parse import unquote
            for mid, cid in related:
                src = own_message(hub, u, int(mid))
                p = await parsed_of(hub, src)
                idx = p.by_cid(unquote(cid))
                if idx is None:
                    continue
                data, ctype, name = p.part_bytes(idx)
                maintype, _, subtype = ctype.partition("/")
                html_part.add_related(data, maintype=maintype, subtype=subtype or "octet-stream", cid=f"<{unquote(cid)}>",
                                      filename=name)
    attached = 0
    for att in b.get("attachments") or []:
        data = base64.b64decode(att["data"])
        attached += len(data)
        maintype, _, subtype = (att.get("type") or "application/octet-stream").partition("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=att["name"])
    if b.get("forward_of") and b.get("include_attachments", True):
        src = own_message(hub, u, int(b["forward_of"]))
        p = await parsed_of(hub, src)
        for att in p.attachments:
            if att["inline"]:
                continue
            data, ctype, name = p.part_bytes(att["index"])
            attached += len(data)
            maintype, _, subtype = ctype.partition("/")
            msg.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=name)
    problem = too_big(attached, a)  # before scheduling too: a refusal hours later is no use
    if problem:
        return jerr(413, problem)
    draft = b.get("draft") if isinstance(b.get("draft"), dict) else None
    if b.get("send_at"):
        send_at = float(b["send_at"])
        if send_at > time.time() + 30:
            sid = await asyncio.to_thread(hub.scheduler.add, u["id"], a["id"], msg, reply_id, send_at)
            _drop_draft(hub, u, draft)
            return web.json_response({"ok": True, "scheduled": sid, "send_at": send_at})
    w = hub.workers.get(a["id"])
    if w is None:
        return jerr(503, "account isn't running")
    if draft is not None and b.get("undo_s"):
        # undo send: it waits a few seconds as a hidden draft, and is a draft again if undone or if sending fails
        wait = max(3.0, min(float(b["undo_s"]), UNDO_MAX_S))
        try:
            saved = hub.drafts.save(u["id"], {**draft, "account_id": a["id"]}, sending=True)
        except KeyError:   # deleted on another device meanwhile
            saved = hub.drafts.save(u["id"], {**draft, "id": None, "account_id": a["id"]}, sending=True)
        except drafts.Conflict as e:
            return jerr(409, str(e))
        await asyncio.to_thread(hub.drafts.set_files, saved["id"], b.get("attachments") or [])
        # held before it is due: nothing can send it without its draft attached
        sid = await asyncio.to_thread(hub.scheduler.add, u["id"], a["id"], msg, reply_id, time.time() + wait, True)
        hub.drafts.hold(u["id"], saved["id"], sid)
        hub.scheduler.start()
        return web.json_response({"ok": True, "undo": sid, "draft": saved["id"], "wait": wait})
    try:
        await asyncio.wrap_future(w.call(w.send, msg, reply_id))
    except (smtplib.SMTPException, OSError, RuntimeError, msoauth.OAuthError) as e:
        return jerr(502, send_error(e, a))
    log.info("sent mail from account %s", a["id"])
    _drop_draft(hub, u, draft)
    return web.json_response({"ok": True})


def _drop_draft(hub, u, draft) -> None:
    if draft and draft.get("id"):
        try:
            hub.drafts.delete(u["id"], int(draft["id"]))
        except (KeyError, RuntimeError):
            pass


@routes.post("/api/send/{id}/undo")
async def send_undo(request):
    hub: MailHub = request.app["hub"]
    did = hub.scheduler.undo(user_of(request)["id"], int(request.match_info["id"]))
    return web.json_response({"ok": True, "draft": did}) if did else jerr(409, "too late, it has already been sent")


# ====================================================================== drafts
@routes.get("/api/drafts")
async def drafts_list(request):
    hub: MailHub = request.app["hub"]
    return web.json_response({"drafts": hub.drafts.list(user_of(request)["id"])})


@routes.post("/api/drafts")
async def drafts_save(request):
    """Creates a draft, or saves over one (id, and rev as last seen: 409 if another device saved it since)."""
    hub: MailHub = request.app["hub"]
    try:
        return web.json_response(hub.drafts.save(user_of(request)["id"], await request.json()))
    except KeyError:
        return jerr(404, "draft not found")
    except drafts.Conflict as e:
        return jerr(409, str(e))


@routes.get("/api/drafts/{id}")
async def drafts_get(request):
    hub: MailHub = request.app["hub"]
    try:
        return web.json_response(hub.drafts.get(user_of(request)["id"], int(request.match_info["id"])))
    except KeyError:
        return jerr(404, "draft not found")


@routes.delete("/api/drafts/{id}")
async def drafts_delete(request):
    hub: MailHub = request.app["hub"]
    try:
        hub.drafts.delete(user_of(request)["id"], int(request.match_info["id"]))
    except KeyError:
        return jerr(404, "draft not found")
    except drafts.Conflict as e:
        return jerr(409, str(e))
    return web.json_response({"ok": True})


@routes.post("/api/drafts/{id}/files")
async def drafts_add_file(request):
    hub: MailHub = request.app["hub"]
    u, b = user_of(request), await request.json()
    try:
        return web.json_response(await asyncio.to_thread(hub.drafts.add_file, u["id"], int(request.match_info["id"]),
                                                         b.get("name"), b.get("type"), b["data"]))
    except KeyError:
        return jerr(404, "draft not found")
    except ValueError as e:
        return jerr(413, str(e))


@routes.get("/api/drafts/{id}/files/{fid}")
async def drafts_get_file(request):
    hub: MailHub = request.app["hub"]
    try:
        r = hub.drafts.file(user_of(request)["id"], int(request.match_info["id"]), int(request.match_info["fid"]))
    except KeyError:
        return jerr(404, "file not found")
    from urllib.parse import quote
    # always a download, whatever the file claims to be
    return web.Response(body=r["data"], content_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(r['name'])}", "X-Content-Type-Options": "nosniff"})


@routes.delete("/api/drafts/{id}/files/{fid}")
async def drafts_drop_file(request):
    hub: MailHub = request.app["hub"]
    try:
        hub.drafts.drop_file(user_of(request)["id"], int(request.match_info["id"]), int(request.match_info["fid"]))
    except KeyError:
        return jerr(404, "file not found")
    return web.json_response({"ok": True})


@routes.get("/api/contacts")
async def contacts_search(request):
    """Address suggestions for To/Cc/Bcc from the user's own mail (?q=part of a name or address)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    return web.json_response({"people": await asyncio.to_thread(hub.contacts.search, u["id"], request.query.get("q", ""))})


# ---------------------------------------------------------------------- iPhone push (push.py)
@routes.post("/api/push/register")
async def push_register(request):
    """The iPhone app's APNs device token; pushes go to it while this sign-in lasts."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    hub.pusher.register(u["id"], str(b.get("token") or ""), str(b.get("environment") or "production"),
                        request.get("session"))
    return web.json_response({"ok": True, "enabled": hub.pusher.apns.enabled})


@routes.post("/api/push/unregister")
async def push_unregister(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    hub.pusher.unregister(u["id"], token=str(b.get("token") or "") or None, session=request.get("session"))
    return web.json_response({"ok": True})


@routes.get("/api/push/summary")
async def push_summary(request):
    """For the app's notification extension: sender and subject of ?ids= (the user's own messages only)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    ids = [int(x) for x in request.query.get("ids", "").split(",") if x.strip().isdigit()][:5]
    items = []
    if ids:
        marks = ",".join("?" * len(ids))
        rows = hub.db.q(f"SELECT m.id, m.from_name, m.from_addr, m.subject, m.snippet FROM messages m "
                        f"JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? AND m.id IN ({marks}) "
                        f"ORDER BY m.date DESC", (u["id"], *ids))
        items = [{"id": r["id"], "from": r["from_name"] or r["from_addr"] or "", "subject": r["subject"] or "",
                  "snippet": (r["snippet"] or "")[:160]} for r in rows]
    return web.json_response({"items": items, "unread": hub.pusher.unread(u["id"])})


@routes.get("/api/push/test-sent")
async def push_test_sent(request):
    """TEST instance only (MAILHUB_APNS_MEMORY=1): the pushes recorded instead of sent."""
    hub: MailHub = request.app["hub"]
    user_of(request)
    if not hub.pusher.apns.memory:
        raise web.HTTPNotFound()
    await asyncio.to_thread(hub.pusher.drain)
    return web.json_response({"sent": hub.pusher.apns.sent})


# ---------------------------------------------------------------------- Outlook on the user's PC, relayed (relay.py)
@routes.get("/api/relay/next")
async def relay_next(request):
    """DeskWidget's long poll: questions for Outlook on this user's PC (?wait=seconds, at most 25)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    wait = min(25.0, max(0.0, float(request.query.get("wait", 25))))
    return web.json_response({"jobs": await hub.relay.next(u["id"], wait)})


@routes.post("/api/relay/answer")
async def relay_answer(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    ok = hub.relay.answer(u["id"], int(b.get("id") or 0), b.get("result"), (str(b["error"])[:300] if b.get("error") else None))
    return web.json_response({"ok": ok})


@routes.get("/api/directory")
async def directory_search(request):
    """People in the Illinois directory whose name starts like ?q= (Outlook's address book on the user's PC)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    q = " ".join(request.query.get("q", "").split())[:80]
    if len(q) < 2:
        return web.json_response({"online": hub.relay.online(u["id"]), "people": []})
    try:
        people = await hub.relay.ask(u["id"], "directory", {"q": q.lower(), "limit": 8}, timeout=6)
    except Offline as e:
        return web.json_response({"online": False, "people": [], "error": str(e)})
    except RuntimeError as e:
        return web.json_response({"online": True, "people": [], "error": str(e)})
    return web.json_response({"online": True, "people": people})


@routes.get("/api/freebusy")
async def freebusy(request):
    """Busy times from Outlook (Exchange free/busy) for ?emails=a,b from ?start=<unix time> for ?days=, in 30-minute
    slots starting at local midnight of the start day: 0 free, 1 tentative, 2 busy, 3 away, 4 elsewhere."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    emails = sorted({e["email"].lower() for e in mime.addresses(request.query.get("emails", ""))})[:15]
    if not emails:
        return jerr(400, "no addresses")
    try:
        start, days = float(request.query["start"]), min(14, max(1, int(request.query.get("days", 5))))
    except (KeyError, ValueError):
        return jerr(400, "start is required")
    try:
        r = await hub.relay.ask(u["id"], "freebusy", {"emails": emails, "start": int(start // 3600 * 3600), "days": days},
                                timeout=12 + 3 * len(emails))
    except Offline as e:
        return jerr(503, str(e))
    except RuntimeError as e:
        return jerr(502, f"Outlook: {e}")
    return web.json_response(r)


@routes.get("/api/send/suggest")
async def send_suggest(request):
    """When "Send later" should send: 8:00 on the first recipient's next business day, in their time zone
    (?to=...&tz=<the browser's UTC offset in minutes>)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    q = request.query
    return web.json_response(await asyncio.to_thread(hub.scheduler.suggest, u["id"], q.get("to", ""), int(q.get("tz", 0))))


@routes.get("/api/scheduled")
async def scheduled_list(request):
    hub: MailHub = request.app["hub"]
    return web.json_response({"scheduled": hub.scheduler.list(user_of(request)["id"])})


@routes.post("/api/scheduled/{id}/{action}")
async def scheduled_action(request):
    """cancel, or send (now: a failed or waiting one)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    sid, action = int(request.match_info["id"]), request.match_info["action"]
    fn = {"cancel": hub.scheduler.cancel, "send": hub.scheduler.retry}.get(action)
    if fn is None:
        return jerr(400, "unknown action")
    return web.json_response({"ok": True}) if fn(u["id"], sid) else jerr(409, "it was already sent or cancelled")


# ====================================================================== calendar (meetings and reservations from mail)
def _cal_json(r) -> dict:
    return {k: r[k] for k in ("id", "message_id", "source", "kind", "title", "start", "end", "all_day", "location",
                              "status", "error", "created", "alert")} | {"change": _change_of(r)}


def _change_of(r) -> str | None:
    """What a later mail changed, while it can be undone."""
    if not r["prev"] or r["status"] not in ("added", "cancelled"):
        return None
    return change_text(json.loads(r["prev"]), None if r["status"] == "cancelled" else dict(r))


@routes.get("/api/trips")
async def trips_list(request):
    hub: MailHub = request.app["hub"]
    return web.json_response({"trips": await asyncio.to_thread(trips.trips, hub.db, user_of(request)["id"])})


@routes.get("/api/calendar/events/{id}")
async def calendar_event(request):
    """One event MailHub keeps (the phone asks for it to fill in a notification about a change)."""
    hub: MailHub = request.app["hub"]
    r = hub.db.one("SELECT * FROM cal_events WHERE id=? AND user_id=?", (int(request.match_info["id"]), user_of(request)["id"]))
    return web.json_response(_cal_json(r)) if r else jerr(404, "event not found")


@routes.post("/api/calendar/events/{id}/revert")
async def calendar_revert(request):
    """Undo of a change (or cancellation) a later mail made."""
    hub: MailHub = request.app["hub"]
    try:
        done = await asyncio.to_thread(hub.calendar.revert, user_of(request)["id"], int(request.match_info["id"]))
    except KeyError as e:
        return jerr(404, str(e).strip("'"))
    except CalDAVError as e:
        return jerr(502, str(e))
    return web.json_response({"ok": True, **done})


@routes.get("/api/calendar/events")
async def calendar_events(request):
    """The events MailHub added from one message (?message_id=), for apps that show the calendar."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    rows = hub.db.q("SELECT * FROM cal_events WHERE user_id=? AND message_id=? ORDER BY start",
                    (u["id"], int(request.query["message_id"])))
    return web.json_response({"events": [_cal_json(r) for r in rows]})


@routes.post("/api/calendar/events/{id}/irrelevant")
async def calendar_irrelevant(request):
    """'Not relevant': out of the calendar, and similar events aren't added again."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    try:
        done = await asyncio.to_thread(hub.calendar.mark_irrelevant, u["id"], int(request.match_info["id"]))
    except KeyError:
        return jerr(404, "event not found")
    except CalDAVError as e:
        return jerr(502, str(e))
    return web.json_response({"ok": True, **done})


@routes.post("/api/calendar/events/{id}/relevant")
async def calendar_relevant(request):
    """Undo of 'not relevant'."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    try:
        done = await asyncio.to_thread(hub.calendar.mark_relevant, u["id"], int(request.match_info["id"]))
    except KeyError:
        return jerr(404, "event not found")
    except CalDAVError as e:
        return jerr(502, str(e))
    return web.json_response({"ok": True, **done})


@routes.get("/api/calendar/view")
async def calendar_view(request):
    """The Calendar view: events of all the user's calendars in [start, end) (unix times)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    try:
        start, end = float(request.query["start"]), float(request.query["end"])
    except (KeyError, ValueError):
        return jerr(400, "start and end are required")
    try:
        return web.json_response(await asyncio.to_thread(hub.calview.range, u["id"], start, end))
    except KeyError:
        return web.json_response({"connected": False, "calendars": [], "events": []})
    except CalDAVError as e:
        return jerr(502, str(e))


@routes.post("/api/calendar/view/events")
async def calendar_view_create(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    title = str(b.get("title") or "").strip()[:300]
    if not title:
        return jerr(400, "give the event a title")
    ev = {"calendar": str(b.get("calendar") or ""), "title": title, "all_day": bool(b.get("all_day")),
          "location": str(b.get("location") or "")[:300], "notes": str(b.get("notes") or "")[:5000],
          "alert": int(b["alert"]) if str(b.get("alert") or "").isdigit() else 0}
    try:
        if ev["all_day"]:
            ev["start_date"] = str(b["start_date"])[:10]
            ev["end_date"] = str(b.get("end_date") or b["start_date"])[:10]
            if ev["end_date"] < ev["start_date"]:
                return jerr(400, "the event ends before it starts")
        else:
            ev["start"], ev["end"] = float(b["start"]), float(b["end"])
            if ev["end"] <= ev["start"]:
                return jerr(400, "the event ends before it starts")
    except (KeyError, ValueError):
        return jerr(400, "give the event a start and an end")
    try:
        r = await asyncio.to_thread(hub.calview.create, u["id"], ev)
    except KeyError as e:
        return jerr(400, str(e).strip("'"))
    except (CalDAVError, ValueError) as e:
        return jerr(502, str(e))
    log.info("calendar view: user %s added an event", u["id"])
    return web.json_response({"ok": True, **r})


@routes.post("/api/calendar/view/delete")
async def calendar_view_delete(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    try:
        await asyncio.to_thread(hub.calview.delete, u["id"], str(b.get("href") or ""))
    except KeyError as e:
        return jerr(400, str(e).strip("'"))
    except CalDAVError as e:
        return jerr(502, str(e))
    return web.json_response({"ok": True})


@routes.get("/api/calendar")
async def calendar_info(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    s = hub.calendar.settings(u["id"])
    rows = hub.db.q("SELECT * FROM cal_events WHERE user_id=? ORDER BY created DESC LIMIT 100", (u["id"],))
    return web.json_response({
        "connected": bool(s and s["cal_url"]), "server": s["server"] if s else ICLOUD,
        "username": s["username"] if s else "", "calendar": s["cal_name"] if s else None,
        "auto": bool(s["auto"]) if s else True, "model": await asyncio.to_thread(hub.calendar.health),
        "events": [_cal_json(r) for r in rows]})


def _cal_client(hub: MailHub, u, b) -> CalDAV:
    s = hub.calendar.settings(u["id"])
    server = (b.get("server") or (s["server"] if s else ICLOUD)).strip()
    if not server.startswith(("https://", "http://")):
        raise web.HTTPBadRequest(text=json.dumps({"error": "the server address must start with https://"}),
                                 content_type="application/json")
    username = (b.get("username") or (s["username"] if s else "")).strip()
    password = (b.get("password") or "").strip().replace(" ", "") if server == ICLOUD else (b.get("password") or "")
    if not password and s:
        password = hub.vault.open(s["secret_enc"])
    if not username or not password:
        raise web.HTTPBadRequest(text=json.dumps({"error": "Apple ID and app-specific password are required"}),
                                 content_type="application/json")
    return CalDAV(server, username, password)


@routes.post("/api/calendar/calendars")
async def calendar_list(request):
    """Signs in to the calendar server (testing the password) and lists the calendars."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    c = _cal_client(hub, u, await request.json())
    try:
        cals = await asyncio.to_thread(c.calendars)
    except CalDAVError as e:
        return jerr(400, str(e))
    return web.json_response({"calendars": [{"url": x["url"], "name": x["name"]} for x in cals]})


@routes.post("/api/calendar")
async def calendar_connect(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    c = _cal_client(hub, u, b)
    try:
        cals = await asyncio.to_thread(c.calendars)
        if b.get("create_name"):
            url = await asyncio.to_thread(c.create_calendar, str(b["create_name"])[:60])
            name = str(b["create_name"])[:60]
        else:
            pick = next((x for x in cals if x["url"] == b.get("cal_url")), None)
            if pick is None:
                return jerr(400, "choose one of the calendars")
            url, name = pick["url"], pick["name"]
    except CalDAVError as e:
        return jerr(400, str(e))
    first = hub.calendar.settings(u["id"]) is None
    hub.db.x("INSERT INTO user_calendar(user_id, server, username, secret_enc, cal_url, cal_name, auto, enabled_at) "
             "VALUES(?,?,?,?,?,?,1,?) ON CONFLICT(user_id) DO UPDATE SET server=excluded.server, username=excluded.username, "
             "secret_enc=excluded.secret_enc, cal_url=excluded.cal_url, cal_name=excluded.cal_name",
             (u["id"], c.base, c.username, hub.vault.seal(c.password), url, name, time.time()))
    queued = hub.calendar.first_scan(u["id"]) if first else 0
    log.info("calendar connected for user %s (%s), %d recent messages to look at", u["id"], name, queued)
    return web.json_response({"ok": True, "calendar": name, "scanning": queued})


@routes.patch("/api/calendar")
async def calendar_update(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    if "auto" in b:
        hub.db.x("UPDATE user_calendar SET auto=? WHERE user_id=?", (int(bool(b["auto"])), u["id"]))
    return web.json_response({"ok": True})


@routes.delete("/api/calendar")
async def calendar_disconnect(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    hub.db.x("DELETE FROM user_calendar WHERE user_id=?", (u["id"],))
    return web.json_response({"ok": True})


@routes.post("/api/calendar/events/{id}/remove")
async def calendar_remove(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    try:
        await asyncio.to_thread(hub.calendar.remove, u["id"], int(request.match_info["id"]))
    except KeyError:
        return jerr(404, "event not found")
    except CalDAVError as e:
        return jerr(502, str(e))
    return web.json_response({"ok": True})


@routes.post("/api/messages/{id}/calendar")
async def calendar_from_message(request):
    """'Add to calendar' on a message: reads it now (with the text model if needed)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    row = own_message(hub, u, int(request.match_info["id"]))
    if not hub.calendar.settings(u["id"]):
        return jerr(400, "connect a calendar first (Settings → Calendar)")
    raw = await raw_of(hub, row)
    try:
        done = await asyncio.to_thread(hub.calendar.process, u["id"], row["id"], True, raw)
    except Suspicious as e:
        return jerr(409, str(e))
    except Unavailable as e:
        return jerr(503, f"The text model can't run right now ({e}). Try again in a few minutes.")
    except CalDAVError as e:
        return jerr(502, str(e))
    return web.json_response({"done": done})


# ====================================================================== spam
@routes.get("/api/spam")
async def spam_info(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    rows = hub.db.q("SELECT * FROM spam_log WHERE user_id=? ORDER BY ts DESC LIMIT 200", (u["id"],))
    trial = await asyncio.to_thread(hub.spam.trial_summary, u["id"], request.query.get("show", "disagree"))
    return web.json_response({"mode": u["spam_mode"], "status": hub.spam.status(u["id"]),
                              "log": [dict(r) for r in rows], "trial": trial})


@routes.post("/api/spam/trial/feedback")
async def spam_trial_feedback(request):
    """Who was right about one mail in the trial: {"account_id", "msgid", "who": "mailhub"|"provider"|null}."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    try:
        ok = hub.spam.trial_feedback(u["id"], int(b["account_id"]), str(b["msgid"]), b.get("who"))
    except (KeyError, ValueError) as e:
        return jerr(400, str(e))
    return web.json_response({"ok": True}) if ok else jerr(404, "no such verdict")


@routes.post("/api/spam/undo")
async def spam_undo(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    b = await request.json()
    return await _spam_undo(hub, u, int(b["log_id"]))


async def _spam_undo(hub: MailHub, u, log_id: int):
    row = hub.db.one("SELECT * FROM spam_log WHERE id=? AND user_id=?", (log_id, u["id"]))
    if row is None or row["undone"]:
        return jerr(404, "nothing to undo")
    m = hub.db.one("SELECT id, account_id, msgid FROM messages WHERE id=?", (row["message_id"],))
    if row["msgid"] and (m is None or m["account_id"] != row["account_id"] or m["msgid"] != row["msgid"]):
        # the provider moved the mail since, so it has a new row (and this row id may now be another mail)
        m = hub.db.one("SELECT id, account_id, msgid FROM messages WHERE account_id=? AND msgid=? ORDER BY id DESC "
                       "LIMIT 1", (row["account_id"], row["msgid"]))
    if m is None:
        return jerr(410, "that message is gone (moved or deleted since)")
    cur = hub.db.one("SELECT folder_id FROM messages WHERE id=?", (m["id"],))
    if cur["folder_id"] != row["from_folder"]:
        await _move_back(hub, [(m["account_id"], m["id"], row["from_folder"])])
    hub.spam.label(u["id"], [m["id"]], row["action"] == "rescue")
    hub.db.x("UPDATE spam_log SET undone=1 WHERE id=?", (row["id"],))
    hub.db.x("UPDATE messages SET spam_note=NULL WHERE id=?", (m["id"],))
    return web.json_response({"ok": True})


# ====================================================================== screening (screening.py)
@routes.get("/api/screening")
async def screening_list(request):
    """MailHub's recent automatic decisions (spam moves, calendar additions, trial disagreements)."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    days = float(request.query.get("days", 14))
    return web.json_response(await asyncio.to_thread(hub.screening.items, u["id"], days))


@routes.post("/api/screening/{action}")
async def screening_act(request):
    """{"key"}: for a mail, real or junk (the user's score: the mail goes there, MailHub learns); for a calendar
    event, keep, revert (not relevant) or reopen (undo a swipe). Older apps send keep/revert for mail too."""
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    action = request.match_info["action"]
    key = str((await request.json()).get("key") or "")
    kind, _, ref = key.partition(":")
    if kind == "mail" and action in ("keep", "revert"):
        action = "real" if action == "keep" else "junk"
    try:
        if action in ("real", "junk"):
            if kind != "mail":
                return jerr(400, "only mail can be scored as real or junk")
            await asyncio.to_thread(hub.screening.choose, u["id"], key, action)
        elif action == "keep":
            await asyncio.to_thread(hub.screening.keep, u["id"], key)
        elif action == "reopen":
            await asyncio.to_thread(hub.screening.reopen, u["id"], key)
        elif action == "revert":
            if kind == "cal" and ref.isdigit():
                await asyncio.to_thread(hub.calendar.mark_irrelevant, u["id"], int(ref))
            else:
                return jerr(400, "unknown item")
            hub.db.x("INSERT OR REPLACE INTO screening_reviewed(user_id, key, action, ts) VALUES(?,?,?,?)",
                     (u["id"], key, "revert", time.time()))
        else:
            return jerr(400, "unknown action")
    except KeyError:
        return jerr(404, "not found")
    except CalDAVError as e:
        return jerr(502, str(e))
    except (RuntimeError, TimeoutError) as e:   # the mail's account isn't connected, or the move timed out
        return jerr(503, str(e) or "couldn't move the mail right now")
    return web.json_response({"ok": True})


# ====================================================================== events, health, web
@routes.get("/api/events")
async def events(request):
    hub: MailHub = request.app["hub"]
    u = user_of(request)
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    hub.hub.subs.setdefault(u["id"], set()).add(ws)
    try:
        async for m in ws:
            if m.type == WSMsgType.ERROR:
                break
    finally:
        hub.hub.subs.get(u["id"], set()).discard(ws)
    return ws


@routes.get("/api/health")
async def health(request):
    return web.json_response({"ok": True})


def web_build() -> str:
    """Which version of the web GUI this server serves (the pages compare it to their own and reload)."""
    return "-".join(str(int(os.path.getmtime(os.path.join(WEB, n)))) for n in ("app.js", "style.css"))


@routes.get("/")
async def index(request):
    """The page, with ?v=<file time> on its script and style: a new deploy gets new URLs, so no browser or app
    keeps running an old copy (2026-12-15: the Windows app kept an old app.js after a deploy)."""
    with open(os.path.join(WEB, "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    for name in ("app.js", "style.css"):
        v = int(os.path.getmtime(os.path.join(WEB, name)))
        html = html.replace(f'"/static/{name}"', f'"/static/{name}?v={v}"')
    html = html.replace("</head>", f'<meta name="mailhub-build" content="{web_build()}"></head>', 1)
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})


@web.middleware
async def headers_mw(request, handler):
    resp = await handler(request)
    if not request.path.startswith("/api/messages/") or "/body" not in request.path:
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


def make_app() -> web.Application:
    logging.basicConfig(level=os.environ.get("MAILHUB_LOG", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("imapclient").setLevel(logging.WARNING)
    import faulthandler
    import signal
    faulthandler.register(signal.SIGUSR1, all_threads=True)  # `docker kill -s USR1 MailHub-Server` dumps threads to the log
    hub = MailHub()
    app = web.Application(middlewares=[headers_mw, auth_mw], client_max_size=60 * 1024 * 1024)
    app["hub"] = hub
    app.add_routes(routes)
    app.add_routes(app_updates.routes)
    app_updates.upload_key()  # made on first start; CI uploads app builds with it (GitHub secret MAILHUB_UPLOAD_KEY)
    app.router.add_static("/static/", WEB)

    async def on_start(_app):
        hub.hub.loop = asyncio.get_running_loop()
        hub.start_all()

    async def on_stop(_app):
        for w in hub.workers.values():
            w.stop()

    app.on_startup.append(on_start)
    app.on_shutdown.append(on_stop)
    return app


if __name__ == "__main__":
    web.run_app(make_app(), host="0.0.0.0", port=int(os.environ.get("MAILHUB_PORT", "8080")), access_log=None)
