"""Known mail providers: server settings and how each one signs in."""
from __future__ import annotations

PRESETS = {
    "gmail": {
        "label": "Gmail", "kind": "imap",
        "imap": ("imap.gmail.com", 993), "smtp": ("smtp.gmail.com", 465, "ssl"), "saves_sent": 1,
        "secret_label": "App password",
        "help": "Google Account → Security → 2-Step Verification (must be on) → App passwords. "
                "Create one named MailHub and paste the 16 letters here.",
        "help_url": "https://myaccount.google.com/apppasswords",
    },
    "qq": {
        "label": "QQ Mail", "kind": "imap",
        "imap": ("imap.qq.com", 993), "smtp": ("smtp.qq.com", 465, "ssl"), "saves_sent": 0,
        "secret_label": "授权码 (authorization code)",
        "help": "QQ Mail → 设置 → 账号 → POP3/IMAP/SMTP 服务: turn on IMAP/SMTP and generate a 授权码.",
        "help_url": "https://wx.mail.qq.com/",
    },
    "outlook": {
        "label": "Outlook.com / Hotmail", "kind": "microsoft",
        "imap": ("outlook.office365.com", 993), "smtp": ("smtp-mail.outlook.com", 587, "starttls"),
        "saves_sent": 1, "tenant": "consumers",
    },
    "illinois": {
        "label": "Illinois (Microsoft 365)", "kind": "microsoft",
        "imap": ("outlook.office365.com", 993), "smtp": ("smtp.office365.com", 587, "starttls"),
        "saves_sent": 1, "tenant": "organizations",
    },
    "microsoft365": {
        "label": "Other Microsoft 365 (work/school)", "kind": "microsoft",
        "imap": ("outlook.office365.com", 993), "smtp": ("smtp.office365.com", 587, "starttls"),
        "saves_sent": 1, "tenant": "organizations",
    },
    "icloud": {
        "label": "iCloud Mail", "kind": "imap",
        "imap": ("imap.mail.me.com", 993), "smtp": ("smtp.mail.me.com", 587, "starttls"), "saves_sent": 0,
        "secret_label": "App-specific password",
        "help": "account.apple.com → Sign-In and Security → App-Specific Passwords.",
        "help_url": "https://account.apple.com/",
    },
    "thunderbird": {
        # accounts that only allow approved apps (Illinois): Thunderbird on the server signs in, MailHub
        # reads through it. Admins only: whoever adds it reads that Thunderbird account's mail.
        "label": "Through Thunderbird on the server", "kind": "thunderbird", "admin_only": True,
        "help": "For accounts that block MailHub but allow Thunderbird (such as Illinois). First sign the "
                "account in to the server's Thunderbird (from home), then pick it here.",
        "help_url": "https://192.168.50.10:5800/",
    },
    "custom": {
        "label": "Other (IMAP)", "kind": "imap", "imap": (None, 993), "smtp": (None, 465, "ssl"),
        "saves_sent": 0, "secret_label": "Password",
    },
}

# Special folders: IMAP SPECIAL-USE flags first, then common names (lower-case), incl. Chinese.
SPECIAL_FLAGS = {
    b"\\Inbox": "inbox", b"\\Sent": "sent", b"\\Junk": "junk", b"\\Trash": "trash",
    b"\\Drafts": "drafts", b"\\Archive": "archive", b"\\All": "all", b"\\Flagged": "starred",
    b"\\Important": "important",
}
SPECIAL_NAMES = {
    "inbox": "inbox", "收件箱": "inbox",
    "sent": "sent", "sent items": "sent", "sent messages": "sent", "sent mail": "sent", "已发送": "sent",
    "已发送邮件": "sent", "junk": "junk", "junk email": "junk", "junk e-mail": "junk", "spam": "junk",
    "垃圾邮件": "junk", "垃圾箱": "junk", "trash": "trash", "deleted items": "trash",
    "deleted messages": "trash", "已删除": "trash", "已删除邮件": "trash", "drafts": "drafts",
    "草稿箱": "drafts", "草稿": "drafts", "archive": "archive", "存档": "archive", "归档": "archive",
}
# Folders that only duplicate other folders (Gmail labels) or hold nothing useful.
SKIP_SPECIAL = {"all", "important", "starred"}
SKIP_NAMES = {"outbox", "sync issues", "conversation history", "rss feeds", "rss 源", "notes",
              # Exchange's non-mail folders (and everything under them): Illinois lists them over IMAP
              "calendar", "contacts", "journal", "tasks", "日历", "联系人", "任务", "日记", "同步问题"}


def skipped_path(path: str, delim: str | None) -> bool:
    """A folder MailHub doesn't show: a skipped name anywhere in its path (Sync Issues/Conflicts too)."""
    parts = path.split(delim) if delim else [path]
    return any(p.strip().lower() in SKIP_NAMES for p in parts)
SPECIAL_ORDER = {"inbox": 0, "drafts": 1, "sent": 2, "archive": 3, "junk": 4, "trash": 5}
