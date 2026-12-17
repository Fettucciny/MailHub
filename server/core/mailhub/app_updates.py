"""Updates for the Windows and macOS apps (Tauri's updater).

CI builds the apps, signs them with the updater key (GitHub secret TAURI_SIGNING_PRIVATE_KEY) and uploads each
one here with the upload key (GitHub secret MAILHUB_UPLOAD_KEY = <data>/app-updates/upload_key, made on first
start). The apps ask /api/app/update/<target>/<arch>/<their version> and get 204 (nothing newer) or Tauri's
update JSON. The apps check the signature against the public key built into them, so a file here can't be
swapped for another.

The update check and download need no sign-in: the updater runs in the app's native part, which has no session.
They give out only the newest installer, the same one every household member installs.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import secrets
import time

from aiohttp import web

log = logging.getLogger("mailhub.app_updates")

DIR = os.path.join(os.environ.get("MAILHUB_DATA", "/data"), "app-updates")
PLATFORMS = ("windows-x86_64", "darwin-universal")
VERSION = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,6}$")
FILE = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
KEEP = 2  # files kept per platform: the newest, plus one that a running download may still be reading

routes = web.RouteTableDef()


def upload_key() -> str:
    path = os.path.join(DIR, "upload_key")
    try:
        with open(path, encoding="ascii") as fh:
            return fh.read().strip()
    except FileNotFoundError:
        os.makedirs(DIR, exist_ok=True)
        key = secrets.token_urlsafe(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(key)
        log.info("app updates: made the upload key")
        return key


def vtuple(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.split(".")) if VERSION.match(v or "") else (0,)


def latest(platform: str) -> dict | None:
    try:
        with open(os.path.join(DIR, platform, "latest.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, ValueError):
        return None


def platform_of(target: str, arch: str) -> str | None:
    if target == "windows" and arch == "x86_64":
        return "windows-x86_64"
    if target == "darwin" and arch in ("aarch64", "x86_64"):
        return "darwin-universal"
    return None


def base_url(request) -> str:
    proto = "https" if (request.secure or request.headers.get("X-Forwarded-Proto") == "https"
                        or "Cf-Visitor" in request.headers) else "http"
    return f"{proto}://{request.host}"


@routes.get("/api/app/update/{target}/{arch}/{current}")
async def check(request):
    plat = platform_of(request.match_info["target"], request.match_info["arch"])
    info = latest(plat) if plat else None
    if not info or vtuple(info["version"]) <= vtuple(request.match_info["current"]):
        return web.Response(status=204)
    return web.json_response({
        "version": info["version"], "pub_date": info["pub_date"], "notes": info.get("notes", ""),
        "url": f"{base_url(request)}/api/app/download/{plat}/{info['file']}", "signature": info["signature"]})


@routes.get("/api/app/download/{platform}/{file}")
async def download(request):
    plat, name = request.match_info["platform"], request.match_info["file"]
    if plat not in PLATFORMS or not FILE.match(name) or name in ("latest.json",) or name.startswith("."):
        raise web.HTTPNotFound()
    path = os.path.join(DIR, plat, name)
    if not os.path.isfile(path):
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Content-Disposition": f'attachment; filename="{name}"',
                                           "Cache-Control": "no-store"})


@routes.post("/api/app/upload")
async def upload(request):
    """CI: POST the signed file as the body. ?platform=&version=&file=, headers X-Upload-Key and X-Signature
    (the .sig file's text, base64 as Tauri writes it)."""
    if not hmac.compare_digest(request.headers.get("X-Upload-Key", ""), upload_key()):
        log.warning("app updates: upload with a wrong key from %s",
                    request.headers.get("Cf-Connecting-Ip") or request.remote)
        return web.json_response({"error": "wrong upload key"}, status=403)
    q = request.query
    plat, version, name = q.get("platform", ""), q.get("version", ""), q.get("file", "")
    sig = request.headers.get("X-Signature", "").strip()
    if plat not in PLATFORMS or not VERSION.match(version) or not FILE.match(name) or name.startswith(".") \
            or name == "latest.json" or not re.fullmatch(r"[A-Za-z0-9+/=]{40,2000}", sig):
        return web.json_response({"error": "bad platform, version, file or signature"}, status=400)
    body = await request.read()
    if len(body) < 1024:
        return web.json_response({"error": "file too small"}, status=400)
    folder = os.path.join(DIR, plat)
    os.makedirs(folder, exist_ok=True)
    tmp = os.path.join(folder, f".{name}.part")
    with open(tmp, "wb") as fh:
        fh.write(body)
    os.replace(tmp, os.path.join(folder, name))
    info = {"version": version, "file": name, "signature": sig, "size": len(body),
            "pub_date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "notes": q.get("notes", "")[:500]}
    with open(os.path.join(folder, ".latest.json"), "w", encoding="utf-8") as fh:
        json.dump(info, fh)
    os.replace(os.path.join(folder, ".latest.json"), os.path.join(folder, "latest.json"))
    # drop old files, keeping the newest few
    files = sorted((f for f in os.listdir(folder) if f != "latest.json" and not f.startswith(".")),
                   key=lambda f: os.path.getmtime(os.path.join(folder, f)), reverse=True)
    for old in files[KEEP:]:
        try:
            os.remove(os.path.join(folder, old))
        except OSError:
            pass
    log.info("app updates: %s %s uploaded (%d bytes)", plat, version, len(body))
    return web.json_response({"ok": True})
