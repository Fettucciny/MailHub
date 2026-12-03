"""MailHub's own spam filter, per user, on top of what Gmail/Outlook/QQ already decided.

Signals:
  - text: a multilingual embedding of subject + sender + body from the GPU service (MailHub-Spam),
    fed to a per-user logistic-regression model trained on that user's mail;
  - sender history: addresses the user has written to, read mail from, or marked;
  - authentication (DKIM plus SPF or DMARC passing).

Actions (user's spam_mode 'auto'): rescue mail the provider put in Junk, and move clear spam out
of the Inbox. Every action is logged with Undo, and Undo teaches the model.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.request

import numpy as np

from . import mime, risk

log = logging.getLogger("mailhub.spam")

RESCUE_DAYS = 14          # only look at provider-junk this recent
DIM = 384


class Embedder:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.ok = None
        self._down_until = 0.0

    def embed(self, texts: list[str]) -> np.ndarray | None:
        if not texts or time.time() < self._down_until:
            return None
        body = json.dumps({"texts": texts}).encode()
        req = urllib.request.Request(self.url + "/embed", data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                vecs = np.asarray(json.loads(r.read())["vectors"], dtype=np.float32)
            self.ok = True
            return vecs
        except Exception as e:  # noqa: BLE001
            if self.ok is not False:
                log.warning("spam model service unavailable: %s", e)
            self.ok = False
            self._down_until = time.time() + 120
            return None


def _text(subject: str, sender: str, body: str) -> str:
    return f"query: Subject: {subject}\nFrom: {sender}\n{(body or '')[:1500]}"


class Model:
    """Logistic regression on [embedding, sender features] trained with plain numpy."""

    def __init__(self, w: np.ndarray, b: float, n_ham: int, n_spam: int):
        self.w, self.b, self.n_ham, self.n_spam = w, b, n_ham, n_spam

    @property
    def ready(self) -> bool:
        return self.n_ham >= 150 and self.n_spam >= 30

    def p(self, x: np.ndarray) -> np.ndarray:
        return 1.0 / (1.0 + np.exp(-(x @ self.w + self.b)))


def train(X: np.ndarray, y: np.ndarray, sw: np.ndarray, epochs: int = 300, l2: float = 1e-3) -> tuple[np.ndarray, float]:
    w = np.zeros(X.shape[1], dtype=np.float32)
    b = 0.0
    # balance classes
    pos = sw[y == 1].sum() or 1.0
    neg = sw[y == 0].sum() or 1.0
    sw = sw * np.where(y == 1, 0.5 / pos, 0.5 / neg)
    lr = 2.0
    for _ in range(epochs):
        z = X @ w + b
        p = 1.0 / (1.0 + np.exp(-z))
        g = (p - y) * sw
        w -= lr * (X.T @ g + l2 * w)
        b -= lr * g.sum()
    return w, float(b)


class SpamFilter:
    def __init__(self, app, embed_url: str):
        self.app = app
        self.db = app.db
        self.embedder = Embedder(embed_url)
        self.models: dict[int, Model] = {}
        self.dirty: dict[int, int] = {}
        self._lock = threading.Lock()
        threading.Thread(target=self._trainer, name="spam-train", daemon=True).start()

    # -------------------------------------------------------------- sender knowledge
    def own_addrs(self, user_id: int) -> set[str]:
        return {r["email"].lower() for r in self.db.q("SELECT email FROM accounts WHERE user_id=?", (user_id,))}

    def sender_facts(self, user_id: int, addr: str) -> dict:
        addr = (addr or "").lower()
        wrote = self.db.one("SELECT n FROM sent_addrs WHERE user_id=? AND addr=?", (user_id, addr))
        lab = self.db.q("SELECT label FROM labels WHERE user_id=? AND from_addr=? ORDER BY ts DESC LIMIT 5",
                        (user_id, addr))
        read = self.db.one(
            "SELECT COUNT(*) n FROM messages m JOIN folders f ON f.id=m.folder_id JOIN accounts a ON a.id=m.account_id "
            "WHERE a.user_id=? AND m.from_addr=? AND m.seen=1 AND f.special IS NOT 'junk' AND f.special IS NOT 'trash'",
            (user_id, addr))["n"]
        return {"wrote": wrote["n"] if wrote else 0, "label": lab[0]["label"] if lab else None,
                "read": read, "own": addr in self.own_addrs(user_id)}

    @staticmethod
    def features(facts: dict, auth_pass: int, list_unsub: int) -> np.ndarray:
        return np.array([min(facts["wrote"], 5) / 5, min(facts["read"], 10) / 10, auth_pass, list_unsub],
                        dtype=np.float32)

    # -------------------------------------------------------------- after new bodies (worker thread)
    def after_bodies(self, worker, items: list[dict]) -> None:
        ids = [i["id"] for i in items]
        marks = ",".join("?" * len(ids))
        rows = {r["id"]: r for r in self.db.q(
            f"SELECT m.*, f.special FROM messages m JOIN folders f ON f.id=m.folder_id WHERE m.id IN ({marks})", ids)}
        texts, order = [], []
        for it in items:
            r = rows.get(it["id"])
            if r is None:
                continue
            texts.append(_text(r["subject"] or "", f"{r['from_name']} <{r['from_addr']}>", it["text"]))
            order.append(r)
        vecs = self.embedder.embed(texts)
        if vecs is not None:
            self.db.many("INSERT OR REPLACE INTO embeddings(message_id, vec) VALUES(?,?)",
                         [(r["id"], v.astype(np.float32).tobytes()) for r, v in zip(order, vecs)])
        acct = worker.acct
        user = self.db.one("SELECT * FROM users WHERE id=?", (acct["user_id"],))
        for k, r in enumerate(order):
            v = vecs[k] if vecs is not None else None
            try:
                self._decide(worker, user, acct, r, v)
            except Exception:  # noqa: BLE001
                log.exception("spam decision failed for %s", r["id"])
        self.dirty[user["id"]] = self.dirty.get(user["id"], 0) + len(order)
        for r in order:
            try:
                self._assess_risk(user["id"], acct, r["id"])
            except Exception:  # noqa: BLE001
                log.exception("risk check failed for %s", r["id"])
        # meetings and reservations (after the spam decision, so Junk is skipped; reuses the embeddings)
        fresh = self.db.q(f"SELECT m.id, m.date, f.special FROM messages m JOIN folders f ON f.id=m.folder_id "
                          f"WHERE m.id IN ({marks})", ids)
        self.app.calendar.consider(acct, fresh)

    def _assess_risk(self, user_id: int, acct, msg_id: int) -> None:
        """Phishing signs (risk.py): agents skip suspicious mail, the reader warns and disables links."""
        import os
        r = self.db.one("SELECT * FROM messages WHERE id=?", (msg_id,))
        path = self.app.cache_path(acct["id"], msg_id)
        if r is None or not os.path.exists(path):
            return
        with open(path, "rb") as fh:
            p = mime.Parsed(fh.read())
        refs = re.findall(r"<[^>]+>", r["refs"] or "")[:30]
        known = set()
        if refs:
            marks = ",".join("?" * len(refs))
            known = {x["msgid"] for x in self.db.q(
                f"SELECT m.msgid FROM messages m JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? "
                f"AND m.msgid IN ({marks})", (user_id, *refs))}
        score, why = risk.assess(r, self.sender_facts(user_id, r["from_addr"]), p, known, r["spam_p"])
        self.db.x("UPDATE messages SET risk=?, risk_note=? WHERE id=?",
                  (score, json.dumps(why, ensure_ascii=False) if why else None, msg_id))
        if score >= risk.SUSPICIOUS:
            log.info("message %s looks suspicious (%d): %s", msg_id, score, "; ".join(why))

    def score(self, user_id: int, r, vec, facts) -> float | None:
        m = self.models.get(user_id)
        if m is None or vec is None:
            return None
        x = np.concatenate([vec, self.features(facts, r["auth_pass"], r["list_unsub"])])
        return float(m.p(x[None, :])[0])

    def _decide(self, worker, user, acct, r, vec) -> None:
        if r["spam_checked"]:
            return
        facts = self.sender_facts(user["id"], r["from_addr"])
        p = self.score(user["id"], r, vec, facts)
        model = self.models.get(user["id"])
        ready = bool(model and model.ready)
        action, reason = None, None
        if r["special"] == "junk" and r["date"] and r["date"] > time.time() - RESCUE_DAYS * 86400:
            if facts["label"] == 0:
                action, reason = "rescue", "you marked this sender as not spam"
            elif facts["own"]:
                action, reason = "rescue", "sent from one of your own addresses"
            elif facts["wrote"]:
                action, reason = "rescue", f"you've written to this sender ({facts['wrote']}×)"
            elif facts["read"] >= 2 and r["auth_pass"] and facts["label"] is None:
                action, reason = "rescue", f"you've read {facts['read']} earlier mails from this sender"
            elif ready and p is not None and p < 0.08 and r["auth_pass"]:
                action, reason = "rescue", f"looks like your normal mail (spam score {p:.2f})"
        elif r["special"] == "inbox" and (r["date"] or 0) > (acct["created"] or 0):
            if facts["label"] == 1:
                action, reason = "junk", "you marked this sender as spam"
            elif (ready and p is not None and p > 0.985 and not facts["wrote"] and not facts["read"]
                  and not facts["own"] and facts["label"] is None):
                action, reason = "junk", f"looks like spam (score {p:.2f}), unknown sender"
        self.db.x("UPDATE messages SET spam_p=?, spam_checked=1 WHERE id=?", (p, r["id"]))
        if action is None or user["spam_mode"] != "auto":
            if action:
                self.db.x("UPDATE messages SET spam_note=? WHERE id=?", (f"suggest-{action}: {reason}", r["id"]))
            return
        undo = worker.to_special([r["id"]], "inbox" if action == "rescue" else "junk")
        if not undo:
            return
        to_folder = self.db.one("SELECT folder_id FROM messages WHERE id=?", (r["id"],))
        self.db.x("UPDATE messages SET spam_note=? WHERE id=?", (f"{action}: {reason}", r["id"]))
        lid = self.db.x("INSERT INTO spam_log(user_id, message_id, action, reason, p, subject, from_addr, from_folder, "
                        "to_folder, ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (user["id"], r["id"], action, reason, p, r["subject"], r["from_addr"], undo[0][1],
                         to_folder["folder_id"] if to_folder else None, time.time()))
        log.info("spam: %s message %s (%s)", action, r["id"], reason)
        self.app.hub.publish(user["id"], {"type": "spam", "action": action, "log_id": lid, "subject": r["subject"],
                                          "from": r["from_addr"], "reason": reason})

    # -------------------------------------------------------------- labels from the user
    def label(self, user_id: int, message_ids: list[int], is_spam: bool) -> None:
        marks = ",".join("?" * len(message_ids))
        rows = self.db.q(f"SELECT m.id, m.from_addr, e.vec FROM messages m LEFT JOIN embeddings e ON e.message_id=m.id "
                         f"WHERE m.id IN ({marks})", message_ids)
        self.db.many("INSERT INTO labels(user_id, from_addr, label, vec, ts) VALUES(?,?,?,?,?)",
                     [(user_id, r["from_addr"], int(is_spam), r["vec"], time.time()) for r in rows])
        self.dirty[user_id] = self.dirty.get(user_id, 0) + 50  # retrain soon

    # -------------------------------------------------------------- training (background)
    def _backfill_risk(self) -> None:
        """Phishing check for mail that arrived before it existed (recent mail with a cached body)."""
        rows = self.db.q("SELECT m.id, m.account_id, a.user_id FROM messages m JOIN accounts a ON a.id=m.account_id "
                         "WHERE m.risk IS NULL AND m.body_cached=1 ORDER BY m.date DESC LIMIT 5000")
        flagged = 0
        for r in rows:
            try:
                self._assess_risk(r["user_id"], {"id": r["account_id"]}, r["id"])
                flagged += (self.db.one("SELECT risk FROM messages WHERE id=?", (r["id"],))["risk"] or 0) >= risk.SUSPICIOUS
            except Exception:  # noqa: BLE001
                log.debug("risk backfill failed for %s", r["id"], exc_info=True)
            time.sleep(0.01)
        if rows:
            log.info("phishing check of %d earlier messages: %d look suspicious", len(rows), flagged)

    def _trainer(self) -> None:
        time.sleep(20)
        try:
            self._backfill_risk()
        except Exception:  # noqa: BLE001
            log.exception("risk backfill failed")
        last_full: dict[int, float] = {}
        while True:
            for u in self.db.q("SELECT id FROM users"):
                uid = u["id"]
                if self.dirty.get(uid, 0) >= 50 or time.time() - last_full.get(uid, 0) > 3600:
                    try:
                        self.retrain(uid)
                    except Exception:  # noqa: BLE001
                        log.exception("training failed for user %s", uid)
                    self.dirty[uid] = 0
                    last_full[uid] = time.time()
            time.sleep(60)

    def retrain(self, user_id: int) -> Model | None:
        # Ham: read mail outside Junk/Trash. Spam: provider Junk (noisy, low weight) and user labels (high weight).
        ham = self.db.q(
            "SELECT e.vec, m.from_addr, m.auth_pass, m.list_unsub FROM messages m JOIN embeddings e ON e.message_id=m.id "
            "JOIN folders f ON f.id=m.folder_id JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? AND m.seen=1 "
            "AND f.special IS NOT 'junk' AND f.special IS NOT 'trash' ORDER BY m.date DESC LIMIT 4000", (user_id,))
        junk = self.db.q(
            "SELECT e.vec, m.from_addr, m.auth_pass, m.list_unsub FROM messages m JOIN embeddings e ON e.message_id=m.id "
            "JOIN folders f ON f.id=m.folder_id JOIN accounts a ON a.id=m.account_id WHERE a.user_id=? "
            "AND f.special='junk' ORDER BY m.date DESC LIMIT 3000", (user_id,))
        labels = self.db.q("SELECT vec, from_addr, label FROM labels WHERE user_id=? AND vec IS NOT NULL "
                           "ORDER BY ts DESC LIMIT 3000", (user_id,))
        if len(ham) < 20 or len(junk) + len(labels) < 5:
            return None
        X, y, w = [], [], []
        known: dict[str, dict] = {}

        def add(row, lab, weight, auth=0, unsub=0):
            vec = np.frombuffer(row["vec"], dtype=np.float32)
            if vec.shape[0] != DIM:
                return
            addr = row["from_addr"] or ""
            if addr not in known:
                known[addr] = self.sender_facts(user_id, addr)
            facts = known[addr]
            X.append(np.concatenate([vec, self.features(facts, auth, unsub)]))
            y.append(lab)
            w.append(weight)

        for r in ham:
            add(r, 0, 1.0, r["auth_pass"], r["list_unsub"])
        for r in junk:
            add(r, 1, 0.6, r["auth_pass"], r["list_unsub"])
        for r in labels:
            add(r, r["label"], 4.0)
        X = np.stack(X).astype(np.float32)
        y = np.asarray(y, dtype=np.float32)
        wt, b = train(X, y, np.asarray(w, dtype=np.float32))
        n_spam = int((y == 1).sum())
        m = Model(wt, b, int((y == 0).sum()), n_spam)
        self.models[user_id] = m
        log.info("spam model for user %s: %d ham, %d spam%s", user_id, m.n_ham, m.n_spam,
                 "" if m.ready else " (not enough mail yet to act on scores)")
        return m

    def status(self, user_id: int) -> dict:
        m = self.models.get(user_id)
        return {"service": self.embedder.ok, "trained": bool(m), "ready": bool(m and m.ready),
                "ham": m.n_ham if m else 0, "spam": m.n_spam if m else 0}
