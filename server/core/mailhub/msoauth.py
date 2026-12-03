"""Microsoft sign-in (device code flow, public client, no client secret) for IMAP/SMTP XOAUTH2.

The app registration (Azure portal → App registrations) must:
  - allow "Accounts in any organizational directory and personal Microsoft accounts",
  - have "Allow public client flows" = Yes,
  - list delegated permissions offline_access, IMAP.AccessAsUser.All, SMTP.Send (Office 365 Exchange Online).
Its client id is stored in the settings table (`ms_client_id`), set by an admin in the web GUI.
"""
from __future__ import annotations

import base64
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

SCOPES = ("offline_access openid email profile "
          "https://outlook.office.com/IMAP.AccessAsUser.All https://outlook.office.com/SMTP.Send")
LOGIN = "https://login.microsoftonline.com"


class OAuthError(RuntimeError):
    pass


def _post(url: str, form: dict) -> dict:
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read())
        except Exception:
            body = {"error": f"http_{e.code}"}
        return body


def start_device_flow(client_id: str, tenant: str) -> dict:
    r = _post(f"{LOGIN}/{tenant}/oauth2/v2.0/devicecode", {"client_id": client_id, "scope": SCOPES})
    if "device_code" not in r:
        raise OAuthError(r.get("error_description") or r.get("error") or "Microsoft refused the sign-in request")
    return r


def poll_device_flow(client_id: str, tenant: str, device_code: str) -> dict:
    """Returns the token response, {'pending': True}, or raises OAuthError."""
    r = _post(f"{LOGIN}/{tenant}/oauth2/v2.0/token", {
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": client_id,
        "device_code": device_code})
    if "access_token" in r:
        return r
    err = r.get("error")
    if err in ("authorization_pending", "slow_down"):
        return {"pending": True}
    raise OAuthError(r.get("error_description", err or "sign-in failed").split("\r\n")[0])


def id_claims(token_response: dict) -> dict:
    tok = token_response.get("id_token")
    if not tok:
        return {}
    try:
        payload = tok.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


class TokenCache:
    """Access tokens in memory, refreshed from the stored refresh token when near expiry."""

    def __init__(self):
        self._tokens: dict[int, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def access_token(self, account_id: int, client_id: str, tenant: str, get_refresh, save_refresh) -> str:
        with self._lock:
            tok = self._tokens.get(account_id)
            if tok and tok[1] - time.time() > 300:
                return tok[0]
            r = _post(f"{LOGIN}/{tenant}/oauth2/v2.0/token", {
                "grant_type": "refresh_token", "client_id": client_id, "refresh_token": get_refresh(),
                "scope": SCOPES})
            if "access_token" not in r:
                raise OAuthError("Microsoft sign-in expired or was revoked; sign in again. "
                                 + (r.get("error_description", "") or "").split("\r\n")[0])
            if r.get("refresh_token"):
                save_refresh(r["refresh_token"])
            self._tokens[account_id] = (r["access_token"], time.time() + int(r.get("expires_in", 3600)))
            return r["access_token"]

    def forget(self, account_id: int) -> None:
        with self._lock:
            self._tokens.pop(account_id, None)


def xoauth2(user: str, token: str) -> str:
    return f"user={user}\x01auth=Bearer {token}\x01\x01"
