"""Questions only the user's PC can answer, relayed (the user asked 2026-12-15 for Illinois name lookup and
colleagues' availability "like Outlook").

The server can't reach the Illinois directory (LDAP answers on campus only, the web directory has a reCAPTCHA,
Microsoft Graph waits on the university's approval), but classic Outlook on the user's PC has it: the offline
address book (~435k entries) and free/busy for anyone in the tenant. DeskWidget on that PC long-polls
`GET /api/relay/next` with the user's token, answers on its Outlook thread and posts `POST /api/relay/answer`.
A question waits a few seconds at most; with no PC polling, the GUI says so and works without it.

Everything here runs on the aiohttp event loop (no locks needed).
"""
from __future__ import annotations

import asyncio
import itertools
import time

ONLINE_S = 45          # a PC that polled this recently counts as connected
CACHE_S = {"directory": 600, "freebusy": 300}


class Offline(RuntimeError):
    pass


class Relay:
    def __init__(self):
        self._queues: dict[int, asyncio.Queue] = {}
        self._pending: dict[int, tuple[int, asyncio.Future]] = {}
        self._seen: dict[int, float] = {}
        self._polling: dict[int, int] = {}
        self._cache: dict[tuple, tuple[float, object]] = {}
        self._ids = itertools.count(1)

    def _queue(self, user_id: int) -> asyncio.Queue:
        return self._queues.setdefault(user_id, asyncio.Queue())

    def online(self, user_id: int) -> bool:
        return self._polling.get(user_id, 0) > 0 or time.time() - self._seen.get(user_id, 0) < ONLINE_S

    # ------------------------------------------------------------------ the PC's side
    async def next(self, user_id: int, wait: float) -> list[dict]:
        """Questions for this user's PC: waits up to `wait` seconds for the first one."""
        self._seen[user_id] = time.time()
        self._polling[user_id] = self._polling.get(user_id, 0) + 1
        q = self._queue(user_id)
        try:
            try:
                jobs = [await asyncio.wait_for(q.get(), timeout=wait)]
            except asyncio.TimeoutError:
                return []
            while not q.empty() and len(jobs) < 10:
                jobs.append(q.get_nowait())
            # a question its asker stopped waiting for isn't worth Outlook's time
            return [j for j in jobs if j["id"] in self._pending]
        finally:
            self._polling[user_id] -= 1
            self._seen[user_id] = time.time()

    def answer(self, user_id: int, job_id: int, result=None, error: str | None = None) -> bool:
        owner, fut = self._pending.get(job_id, (None, None))
        if fut is None or owner != user_id or fut.done():
            return False
        if error:
            fut.set_exception(RuntimeError(error))
        else:
            fut.set_result(result)
        return True

    # ------------------------------------------------------------------ the asking side
    async def ask(self, user_id: int, kind: str, args: dict, timeout: float):
        key = (user_id, kind, repr(sorted(args.items())))
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < CACHE_S.get(kind, 0):
            return hit[1]
        if not self.online(user_id):
            raise Offline("Outlook on your PC isn't connected (DeskWidget relays it)")
        job_id = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._pending[job_id] = (user_id, fut)
        self._queue(user_id).put_nowait({"id": job_id, "kind": kind, "args": args})
        try:
            result = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise Offline("Outlook on your PC didn't answer in time") from None
        finally:
            self._pending.pop(job_id, None)
        if len(self._cache) > 500:
            self._cache = {k: v for k, v in self._cache.items() if time.time() - v[0] < 600}
        self._cache[key] = (time.time(), result)
        return result
