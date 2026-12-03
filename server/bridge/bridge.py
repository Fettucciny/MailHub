"""MailHub bridge: an HTTP API for the mail that Thunderbird (in its own container) holds.

    Windows app ──HTTPS (Cloudflare tunnel)──► :8790 API ─┐
                                                          │  bridge (this file)
    Thunderbird + MailHub add-on ──WebSocket──► :8791 ────┘

Thunderbird keeps every account signed in and synced. Its add-on (extension/) connects out to
port 8791 with a shared secret and answers calls; this process turns them into an API:

    GET  /api/health                       {"ok": true}            (no token: for monitoring)
    GET  /api/status                       {"connected", "addon", "thunderbird" (version), "since"}
    POST /api/call   {"method", "params"}  any add-on method in ALLOWED → {"result": ...}
    GET  /api/messages/{id}/raw            the message as .eml bytes
    GET  /api/messages/{id}/parts/{part}   one attachment as bytes
    GET  /api/events                       WebSocket: newMail, updated, moved, deleted,
                                           folderInfo, thunderbird {connected}

Every /api route but health needs "Authorization: Bearer <api token>". The token and the add-on
secret are created on first start in /data/secrets.json (mode 600) and never logged.

On start the bridge builds the add-on with its secret (config.js) into Thunderbird's profile
(/xpi/mailhub-bridge@jerry-joy.com.xpi); Thunderbird loads it on its next start.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import itertools
import json
import logging
import os
import secrets
import time
import zipfile

from aiohttp import WSMsgType, web

DATA = os.environ.get("MAILHUB_DATA", "/data")
XPI_DIR = os.environ.get("MAILHUB_XPI_DIR", "/xpi")
EXT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "extension")
EXT_URL = os.environ.get("MAILHUB_EXT_URL", "ws://172.17.0.1:8791/ext")
EXT_ID = "mailhub-bridge@jerry-joy.com"
API_PORT = int(os.environ.get("MAILHUB_API_PORT", "8790"))
EXT_PORT = int(os.environ.get("MAILHUB_EXT_PORT", "8791"))
CALL_TIMEOUT_S = 90
MAX_MESSAGE = 80 * 1024 * 1024  # base64 of a large message with attachments

ALLOWED = {
    "ping", "accounts", "folderInfo", "list", "more", "abort", "query", "header", "full",
    "attachments", "update", "move", "copy", "archive", "delete", "send",
    "listAll", "moveIds", "createFolder",
}

log = logging.getLogger("mailhub")


# ---------------------------------------------------------------- secrets and the add-on

def load_secrets() -> dict:
    path = os.path.join(DATA, "secrets.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        data = {}
    changed = False
    for key in ("api_token", "ext_secret"):
        if not data.get(key):
            data[key] = secrets.token_urlsafe(32)
            changed = True
    if changed:
        os.makedirs(DATA, exist_ok=True)
        tmp = path + ".tmp"
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path)
        log.info("created new secrets in %s", path)
    return data


def build_xpi(ext_secret: str) -> None:
    """Write the add-on with this bridge's address and secret into Thunderbird's profile, if it
    differs from what's there. Thunderbird picks up a changed add-on when it next starts."""
    files = {}
    for name in sorted(os.listdir(EXT_DIR)):
        with open(os.path.join(EXT_DIR, name), "rb") as fh:
            files[name] = fh.read()
    files["config.js"] = ("const MAILHUB = " + json.dumps({"url": EXT_URL, "secret": ext_secret}) + ";\n").encode()
    digest = hashlib.sha256(b"".join(k.encode() + v for k, v in sorted(files.items()))).hexdigest()
    stamp = os.path.join(DATA, "xpi.sha256")
    target = os.path.join(XPI_DIR, EXT_ID + ".xpi")
    try:
        with open(stamp, encoding="ascii") as fh:
            if fh.read().strip() == digest and os.path.exists(target):
                return
    except FileNotFoundError:
        pass
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in sorted(files.items()):
            zf.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data)
    os.makedirs(XPI_DIR, exist_ok=True)
    with open(target + ".tmp", "wb") as fh:
        fh.write(buf.getvalue())
    os.replace(target + ".tmp", target)
    with open(stamp, "w", encoding="ascii") as fh:
        fh.write(digest)
    log.info("wrote the add-on to %s; restart Thunderbird to load it", target)


# ---------------------------------------------------------------- Thunderbird link

class Thunderbird:
    """The add-on's WebSocket: calls go out with an id, replies resolve the waiting future."""

    def __init__(self, ext_secret: str, clients: "Clients") -> None:
        self.secret = ext_secret
        self.clients = clients
        self.ws: web.WebSocketResponse | None = None
        self.pending: dict[int, asyncio.Future] = {}
        self.ids = itertools.count(1)
        self.addon = None
        self.since = None

    @property
    def connected(self) -> bool:
        return self.ws is not None and not self.ws.closed

    async def call(self, method: str, params: dict | None = None):
        if not self.connected:
            raise web.HTTPServiceUnavailable(text=json.dumps({"error": "Thunderbird is not connected"}),
                                             content_type="application/json")
        call_id = next(self.ids)
        future = asyncio.get_running_loop().create_future()
        self.pending[call_id] = future
        try:
            await self.ws.send_json({"id": call_id, "method": method, "params": params or {}})
            reply = await asyncio.wait_for(future, CALL_TIMEOUT_S)
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text=json.dumps({"error": f"Thunderbird didn't answer {method}"}),
                                         content_type="application/json")
        finally:
            self.pending.pop(call_id, None)
        if "error" in reply:
            raise web.HTTPBadGateway(text=json.dumps({"error": reply["error"]}), content_type="application/json")
        return reply.get("result")

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=MAX_MESSAGE)
        await ws.prepare(request)
        try:
            first = await ws.receive(timeout=10)
            hello = json.loads(first.data) if first.type == WSMsgType.TEXT else {}
        except (asyncio.TimeoutError, ValueError):
            hello = {}
        if not hmac.compare_digest(str(hello.get("hello", "")), self.secret):
            log.warning("refused an add-on connection from %s (wrong secret)", request.remote)
            await ws.close(code=4001)
            return ws
        if self.connected:
            await self.ws.close(code=4000)
        self.ws, self.addon, self.since = ws, hello.get("addon"), time.time()
        log.info("Thunderbird connected (add-on %s)", self.addon)
        await self.clients.broadcast({"event": "thunderbird", "data": {"connected": True}})
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                if "id" in data:
                    future = self.pending.get(data["id"])
                    if future is not None and not future.done():
                        future.set_result(data)
                elif "event" in data:
                    await self.clients.broadcast(data)
        finally:
            if self.ws is ws:
                self.ws = None
                for future in self.pending.values():
                    if not future.done():
                        future.set_result({"error": "Thunderbird disconnected"})
                log.info("Thunderbird disconnected")
                await self.clients.broadcast({"event": "thunderbird", "data": {"connected": False}})
        return ws


class Clients:
    """Event subscribers (/api/events)."""

    def __init__(self) -> None:
        self.sockets: set[web.WebSocketResponse] = set()

    async def broadcast(self, data: dict) -> None:
        for ws in list(self.sockets):
            try:
                await ws.send_json(data)
            except Exception:
                self.sockets.discard(ws)


# ---------------------------------------------------------------- API

def make_api(tb: Thunderbird, clients: Clients, api_token: str) -> web.Application:
    @web.middleware
    async def auth(request: web.Request, handler):
        if request.path != "/api/health":
            given = request.headers.get("Authorization", "")
            if not hmac.compare_digest(given, "Bearer " + api_token):
                return web.json_response({"error": "not authorised"}, status=401)
        return await handler(request)

    async def health(_request):
        return web.json_response({"ok": True})

    async def status(_request):
        info = {"connected": tb.connected, "addon": tb.addon, "since": tb.since}
        if tb.connected:
            try:
                info.update(await tb.call("ping"))
            except web.HTTPException:
                pass
        return web.json_response(info)

    async def call(request: web.Request):
        body = await request.json()
        method = body.get("method")
        if method not in ALLOWED:
            return web.json_response({"error": f"unknown method {method!r}"}, status=400)
        return web.json_response({"result": await tb.call(method, body.get("params") or {})})

    async def raw(request: web.Request):
        result = await tb.call("raw", {"id": int(request.match_info["id"])})
        return web.Response(body=base64.b64decode(result["base64"]), content_type="message/rfc822")

    async def part(request: web.Request):
        result = await tb.call("attachment", {"id": int(request.match_info["id"]),
                                              "partName": request.match_info["part"]})
        name = (result.get("name") or "attachment").replace('"', "")
        return web.Response(body=base64.b64decode(result["base64"]),
                            content_type=result.get("type") or "application/octet-stream",
                            headers={"Content-Disposition": f'attachment; filename="{name}"'})

    async def events(request: web.Request):
        ws = web.WebSocketResponse(heartbeat=30)
        await ws.prepare(request)
        clients.sockets.add(ws)
        await ws.send_json({"event": "thunderbird", "data": {"connected": tb.connected}})
        try:
            async for _msg in ws:
                pass
        finally:
            clients.sockets.discard(ws)
        return ws

    app = web.Application(middlewares=[auth], client_max_size=MAX_MESSAGE)
    app.add_routes([
        web.get("/api/health", health),
        web.get("/api/status", status),
        web.post("/api/call", call),
        web.get(r"/api/messages/{id:\d+}/raw", raw),
        web.get(r"/api/messages/{id:\d+}/parts/{part}", part),
        web.get("/api/events", events),
    ])
    return app


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    keys = load_secrets()
    try:
        build_xpi(keys["ext_secret"])
    except OSError as exc:
        log.error("couldn't write the add-on into Thunderbird's profile: %s", exc)
    clients = Clients()
    tb = Thunderbird(keys["ext_secret"], clients)

    ext_app = web.Application()
    ext_app.add_routes([web.get("/ext", tb.handle)])
    api_app = make_api(tb, clients, keys["api_token"])

    runners = []
    for app, port in ((api_app, API_PORT), (ext_app, EXT_PORT)):
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", port).start()
        runners.append(runner)
    log.info("MailHub bridge listening: API on %d, Thunderbird add-on on %d", API_PORT, EXT_PORT)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
