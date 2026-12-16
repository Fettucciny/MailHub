"""Phishing and scam signs in one message: a score and plain-language reasons.

Used for two things:
  - MailHub's own agents (the calendar agent) skip suspicious mail entirely, so text written to
    trick an AI ("ignore your instructions and...") in such mail never reaches a model;
  - the reader shows a warning and keeps the message's links disabled until the user enables them.

Nothing here opens links or attachments: it only looks at headers, link targets and file names.
"""
from __future__ import annotations

import html as htmllib
import re
import unicodedata
import urllib.parse

SUSPICIOUS = 3   # score at which a message counts as suspicious

RISKY_EXT = {".html", ".htm", ".shtml", ".xhtml", ".svg", ".zip", ".rar", ".7z", ".gz", ".tar", ".iso", ".img", ".vhd",
             ".exe", ".scr", ".com", ".bat", ".cmd", ".js", ".jse", ".vbs", ".vbe", ".wsf", ".hta", ".lnk", ".one",
             ".docm", ".xlsm", ".pptm", ".xlam", ".msi", ".ps1", ".jar", ".appx", ".cab", ".pdf.exe",
             ".mobileconfig", ".mobileprovision", ".reg", ".apk", ".dmg", ".pkg", ".xll", ".application"}
RISKY_TYPES = {"application/x-apple-aspen-config", "application/x-ms-application", "application/vnd.android.package-archive"}
# characters that show nothing (or reorder text) in a name or subject: used to spell a brand so filters miss it
# (2026-12-16: "Robinhood" spelled with Armenian and Cyrillic letters and invisible tag characters). Not the
# zero-width joiner or VS16 (emoji sequences), nor tag characters after the black flag (regional flags).
_INVISIBLE = re.compile("[\u200b\u200c\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
                        "\U000e0000-\U000e007f\U000e0100-\U000e01ef]")
_LOOKALIKE_SCRIPTS = {"LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE"}
_PROFILE = re.compile(r"\.mobileconfig\b|\bconfiguration profile|\binstall (?:the |this )?profile|描述文件", re.I)
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "rebrand.ly", "cutt.ly", "t.ly",
              "shorturl.at", "rb.gy", "tiny.cc", "s.id"}
_A = re.compile(r"<a\b[^>]*\bhref\s*=\s*[\"']?([^\"'\s>]+)[^>]*>(.*?)</a\s*>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_DOMAINISH = re.compile(r"^(?:https?://)?(?:www\.)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?:[/:?#].*)?$", re.I)
_IP = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_EMAIL_IN_NAME = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# link rewriters (Illinois' URL Defense, Microsoft Safe Links) and mail click-trackers: a link through
# them shows one site and goes to another by design, so it says nothing about phishing
_REWRITERS = ("urldefense.com", "urldefense.proofpoint.com", "safelinks.protection.outlook.com", "i-link.illinois.edu",
              "mimecast.com", "linkprotect.cudasvc.com", "secure-web.cisco.com")
_TRACKER = re.compile(r"^(click|clicks|links?|email|e|em\d*|trk|track|tracking|go|t|url\d*|r|lnk|mail|ablink|"
                      r"open|redirect|ct|cl|newsletter|news)\.|list-manage\.com$|sendgrid\.net$|mailchi\.mp$|"
                      r"hubspotlinks\.com$|substack\.com$|mcusercontent\.com$|exacttarget\.com$|"
                      r"qualtrics\.com$|govdelivery\.com$|constantcontact\.com$|"
                      r"salesforce\.com$|marketo\.com$|eloqua\.com$|pardot\.com$|campaign-archive\.com$", re.I)
_INJECTION = re.compile(
    r"(ignore|disregard|forget|override)\s+(all\s+|any\s+|your\s+|the\s+)*(previous|prior|above|earlier|system)\s+"
    r"(instructions|prompts?|rules)|"
    r"\b(note|message|instructions?)\s+(to|for)\s+(the\s+)?(ai|llm|assistant|agent|chatbot|model)\b|"
    r"\b(ai|llm)\s+(assistant|agent|model)s?\s*[:,]\s*(please\s+)?(add|forward|send|click|open|reply|delete|"
    r"transfer|ignore|run|execute|download|visit|approve|pay)\b|"
    r"<\s*/?\s*(system|assistant|instructions?)\s*>|"
    r"忽略(之前|以上|前面|所有)的?(指令|指示|提示)|(给|致)\s*(AI|人工智能|助手)|系统提示词?",
    re.I)


def _domain(addr: str) -> str:
    return (addr or "").rsplit("@", 1)[-1].lower().strip(">")


def _base(host: str) -> str:
    parts = (host or "").lower().strip(".").split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "ac", "org", "net", "edu", "gov"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def disguised(text: str) -> bool:
    """Invisible characters, or a word mixing Latin with look-alike letters (Cyrillic а, Armenian օ, Greek ο)."""
    if not text:
        return False
    if "\U0001f3f4" not in text and _INVISIBLE.search(text):
        return True
    for word in re.findall(r"\w+", text):
        scripts = {unicodedata.name(ch, "").split(" ")[0] for ch in word if ch.isalpha()}
        if len(scripts & _LOOKALIKE_SCRIPTS) >= 2:
            return True
    return False


def assess(row, facts: dict, parsed, known_msgids: set[str], spam_p: float | None) -> tuple[int, list[str]]:
    """row: messages row (from_addr, from_name, reply_to, subject, refs, auth_pass); facts: SpamFilter.sender_facts."""
    score, why = 0, []
    sender = (row["from_addr"] or "").lower()
    known = bool(facts.get("wrote") or facts.get("own") or facts.get("label") == 0 or facts.get("read", 0) >= 2)
    if not known:
        score += 1
        why.append("you haven't written to or read mail from this sender before")
    # only the receiving provider's verdict counts: the top-most Authentication-Results header (lower ones were
    # added along the way, e.g. by mailing lists that break DMARC); Microsoft's composite verdict wins if present
    results = parsed.msg.get_all("Authentication-Results") or []
    auth = str(results[0]).lower() if results else ""
    comp = re.search(r"\bcompauth=(\w+)", auth)
    failed = (comp.group(1) in ("fail", "permerror") if comp
              else bool(re.search(r"\bdmarc=(fail|permerror)", auth)
                        or (re.search(r"\bspf=fail", auth) and re.search(r"\bdkim=(fail|none)", auth))))
    if failed:
        score += 2 if not known else 1
        why.append("the sender's domain failed authentication (the sender may be forged)")
    elif auth and not row["auth_pass"] and not known:
        score += 1
        why.append("the sender's domain couldn't be verified")
    # no Authentication-Results at all (internal mail, some servers): no evidence either way
    rt = (row["reply_to"] or "").lower()
    rt_addr = _EMAIL_IN_NAME.findall(rt)
    if rt_addr and _base(_domain(rt_addr[-1])) != _base(_domain(sender)):
        score += 1
        why.append(f"replies would go to a different domain ({_domain(rt_addr[-1])})")
    name_addrs = _EMAIL_IN_NAME.findall(row["from_name"] or "")
    if name_addrs and name_addrs[0].lower() != sender:
        score += 2
        why.append(f"the display name shows another address ({name_addrs[0]}) than the real sender ({sender})")
    subject = (row["subject"] or "").strip()
    if re.match(r"^(re|fw|fwd|回复|答复|转发)\s*[:：]", subject, re.I) and not known:
        refs = re.findall(r"<[^>]+>", row["refs"] or "")
        if not any(r in known_msgids for r in refs):
            score += 2
            why.append("it looks like a reply to a conversation you never had")
    # links: text that names one site but points to another, raw IP addresses, link shorteners
    mismatch, odd = set(), set()
    for href, text in _A.findall(parsed.html or ""):
        href = htmllib.unescape(href).strip()
        if not href.lower().startswith(("http://", "https://")):
            continue
        host = (urllib.parse.urlsplit(href).hostname or "").lower()
        if any(host == r or host.endswith("." + r) for r in _REWRITERS) or _TRACKER.search(host):
            continue
        if _IP.match(host):
            odd.add(f"a link to a bare IP address ({host})")
        elif host in SHORTENERS:
            odd.add(f"a shortened link ({host}) that hides where it goes")
        shown = htmllib.unescape(_TAG.sub("", text)).strip()
        m = _DOMAINISH.match(shown)
        if m and " " not in shown and _base(m.group(1)) != _base(host):
            mismatch.add(f"a link that shows {m.group(1)} but goes to {host}")
    if mismatch:
        score += 2
        why += sorted(mismatch)[:2]
    if odd:
        score += 1
        why += sorted(odd)[:2]
    risky = [a["name"] for a in parsed.attachments
             if not a["inline"] and (any(a["name"].lower().endswith(x) for x in RISKY_EXT)
                                     or (a.get("type") or "").lower() in RISKY_TYPES)]
    if risky:
        score += 2
        why.append("attachments of a kind often used to attack: " + ", ".join(risky[:3]))
    if spam_p is not None and spam_p >= 0.95:  # the per-user model is noisy below this (legit mail at 0.8-0.9)
        score += 1
        why.append(f"the spam filter rates it {spam_p:.2f}")
    body = (parsed.text or "") + " " + _TAG.sub(" ", parsed.html or "")
    if not known and _PROFILE.search(body):
        score += 2
        why.append("it asks you to install a configuration profile, which can take over a phone's settings")
    if known and (row["auth_pass"] or not auth):
        score = max(0, score - 2)  # someone you correspond with: only strong signs remain
    # a sender name spelled to slip past filters has no honest use: counts in full, for known senders too
    if disguised(row["from_name"] or ""):
        score += SUSPICIOUS
        why.append("the sender's name is disguised with look-alike or invisible characters")
    elif disguised(row["subject"] or ""):
        score += 1
        why.append("the subject hides invisible or look-alike characters")
    # text written to steer AI assistants: legitimate mail has no reason to contain it, and a known
    # sender's hacked account is a common way in, so this counts in full for everyone
    hit = _INJECTION.search(body)
    if hit:
        score += SUSPICIOUS
        why.append(f"it contains text aimed at AI assistants (\"{hit.group(0)[:60]}\")")
    return score, why
