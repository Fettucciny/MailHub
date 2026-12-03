"""Secrets at rest, password hashing, sessions, login throttling."""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import secrets
import ssl
import time

from cryptography.fernet import Fernet


class Vault:
    """Encrypts mail credentials (app passwords, refresh tokens) with a key kept beside the DB."""

    def __init__(self, key_path: str):
        if not os.path.exists(key_path):
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        with open(key_path, "rb") as f:
            self._f = Fernet(f.read().strip())

    def seal(self, text: str) -> str:
        return self._f.encrypt(text.encode()).decode()

    def open(self, token: str) -> str:
        return self._f.decrypt(token.encode()).decode()


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=base64.b64decode(salt), n=2 ** 15, r=8, p=1,
                             maxmem=64 * 1024 * 1024)
        return hmac.compare_digest(got, base64.b64decode(dk))
    except Exception:
        return False


def new_token() -> tuple[str, str]:
    tok = secrets.token_urlsafe(32)
    return tok, token_hash(tok)


def token_hash(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


class Throttle:
    """10 failed logins per (ip, user) or 30 per ip within 15 minutes locks that key out."""

    WINDOW = 900

    def __init__(self):
        self.fails: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        t = time.time()
        lst = [x for x in self.fails.get(key, []) if t - x < self.WINDOW]
        self.fails[key] = lst
        return lst

    def blocked(self, ip: str, user: str) -> bool:
        return len(self._recent(f"{ip}|{user.lower()}")) >= 10 or len(self._recent(ip)) >= 30

    def fail(self, ip: str, user: str) -> None:
        for k in (f"{ip}|{user.lower()}", ip):
            self._recent(k).append(time.time())

    def ok(self, ip: str, user: str) -> None:
        self.fails.pop(f"{ip}|{user.lower()}", None)


def is_lan(remote: str | None, headers) -> bool:
    """True for requests from the home network that didn't come through Cloudflare."""
    if any(h in headers for h in ("Cf-Connecting-Ip", "Cf-Ray", "X-Forwarded-For")):
        return False
    try:
        ip = ipaddress.ip_address(remote or "")
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


_INSECURE = {h.strip() for h in os.environ.get("MAILHUB_TEST_INSECURE_HOSTS", "").split(",") if h.strip()}


def tls_context(host: str) -> ssl.SSLContext:
    """Verified TLS. Test instances may list self-signed test servers in MAILHUB_TEST_INSECURE_HOSTS."""
    ctx = ssl.create_default_context()
    if host in _INSECURE:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx
