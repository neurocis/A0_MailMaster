"""Per-context storage layer for A0 MailMaster.

All mailbox state for a given chat lives under ``/a0/usr/chats/<ctxid>/mail/``.
This module provides typed read/write access to ``account.json``,
``state.json`` and ``inbox.json``.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass, field, asdict
from typing import Any



MAIL_SUBDIR = "mail"
ACCOUNT_FILE = "account.json"
STATE_FILE = "state.json"
INBOX_FILE = "inbox.json"
ATTACHMENTS_SUBDIR = "attachments"
OUTBOX_LOG = "outbox.log"


# In-process locks per ctxid to serialize state.json updates from the poll loop.
_locks: dict[str, asyncio.Lock] = {}


def _lock_for(ctxid: str) -> asyncio.Lock:
    lock = _locks.get(ctxid)
    if lock is None:
        lock = asyncio.Lock()
        _locks[ctxid] = lock
    return lock


# ------------------------------------------------------------------
# Path helpers
# ------------------------------------------------------------------

def chat_mail_dir(ctxid: str) -> str:
    """Absolute path to the mail directory for ``ctxid``."""
    return os.path.join("/a0", "usr", "chats", ctxid, MAIL_SUBDIR)


def account_path(ctxid: str) -> str:
    return os.path.join(chat_mail_dir(ctxid), ACCOUNT_FILE)


def state_path(ctxid: str) -> str:
    return os.path.join(chat_mail_dir(ctxid), STATE_FILE)


def inbox_path(ctxid: str) -> str:
    return os.path.join(chat_mail_dir(ctxid), INBOX_FILE)


def attachments_dir(ctxid: str) -> str:
    path = os.path.join(chat_mail_dir(ctxid), ATTACHMENTS_SUBDIR)
    os.makedirs(path, exist_ok=True)
    return path


def outbox_log_path(ctxid: str) -> str:
    return os.path.join(chat_mail_dir(ctxid), OUTBOX_LOG)


# ------------------------------------------------------------------
# Account
# ------------------------------------------------------------------

@dataclass
class MailAccount:
    enabled: bool = False
    account_type: str = "imap"           # "imap" or "exchange"
    provider: str = ""                   # ui hint: gmail / icloud / microsoft365 / yahoo / exchange / custom
    imap_server: str = ""
    imap_port: int = 993
    smtp_server: str = ""
    smtp_port: int = 587
    username: str = ""
    password: str = ""
    poll_mode: str = "seconds"           # "seconds" or "cron"
    poll_interval_seconds: int = 60
    poll_interval_cron: str = "*/2 * * * *"
    process_unread_days: int = 0
    sender_whitelist: list[str] = field(default_factory=list)
    agent_instructions: str = ""
    deliver_to: str = ""                 # optional name of a persistent superordinate to receive mail
    inbox_visible_count: int = 10
    inbox_cache_count: int = 50


def load_account(ctxid: str) -> MailAccount | None:
    path = account_path(ctxid)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    # Filter to known fields so unexpected keys don't blow up dataclass init.
    known = {f.name for f in MailAccount.__dataclass_fields__.values()}  # type: ignore[attr-defined]
    clean = {k: v for k, v in raw.items() if k in known}
    try:
        return MailAccount(**clean)
    except Exception:
        return None


def save_account(ctxid: str, account: MailAccount) -> None:
    path = account_path(ctxid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(asdict(account), fh, indent=2)


def remove_account(ctxid: str) -> None:
    """Remove the entire mail/ subdirectory for the context."""
    base = chat_mail_dir(ctxid)
    if not os.path.isdir(base):
        return
    import shutil
    shutil.rmtree(base, ignore_errors=True)


def account_summary(account: MailAccount | None) -> dict[str, Any]:
    """Public-safe view of an account suitable for the UI (password redacted)."""
    if account is None:
        return {}
    data = asdict(account)
    data["has_password"] = bool(data.pop("password", "") or "")
    return data


# ------------------------------------------------------------------
# State (UID cursor, last poll info)
# ------------------------------------------------------------------

def load_state(ctxid: str) -> dict[str, Any]:
    path = state_path(ctxid)
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_state(ctxid: str, state: dict[str, Any]) -> None:
    path = state_path(ctxid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)


def record_poll_success(ctxid: str) -> None:
    state = load_state(ctxid)
    state["last_poll_at"] = int(time.time())
    state["last_error"] = ""
    save_state(ctxid, state)


def record_poll_error(ctxid: str, error: str) -> None:
    state = load_state(ctxid)
    state["last_poll_at"] = int(time.time())
    state["last_error"] = str(error)[:500]
    save_state(ctxid, state)


async def with_state_lock(ctxid: str):
    """Async context manager-like helper to serialize state.json work."""
    return _lock_for(ctxid)


# ------------------------------------------------------------------
# Inbox cache (recent message metadata)
# ------------------------------------------------------------------

def load_inbox(ctxid: str) -> list[dict[str, Any]]:
    path = inbox_path(ctxid)
    if not os.path.isfile(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return []
    return data if isinstance(data, list) else []


def save_inbox(ctxid: str, items: list[dict[str, Any]], cap: int = 50) -> None:
    path = inbox_path(ctxid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(items[-cap:], fh, indent=2)


def append_inbox_entry(
    ctxid: str,
    *,
    sender: str,
    subject: str,
    snippet: str,
    message_id: str,
    received_at: int | None = None,
    has_attachments: bool = False,
    routed_to: str = "",
    cap: int = 50,
) -> None:
    items = load_inbox(ctxid)
    items.append({
        "sender": sender,
        "subject": subject,
        "snippet": snippet[:280],
        "message_id": message_id,
        "received_at": int(received_at if received_at is not None else time.time()),
        "has_attachments": bool(has_attachments),
        "routed_to": routed_to,
    })
    save_inbox(ctxid, items, cap=cap)


# ------------------------------------------------------------------
# Outbox audit log
# ------------------------------------------------------------------

def append_outbox_log(ctxid: str, *, to: str, subject: str, ok: bool, error: str = "") -> None:
    path = outbox_log_path(ctxid)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = json.dumps({
        "at": int(time.time()),
        "to": to,
        "subject": subject,
        "ok": bool(ok),
        "error": error or "",
    })
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


# ------------------------------------------------------------------
# Discovery
# ------------------------------------------------------------------

def list_configured_contexts() -> list[str]:
    """Return ctxids that have a mail/account.json on disk."""
    base = os.path.join("/a0", "usr", "chats")
    if not os.path.isdir(base):
        return []
    out: list[str] = []
    for entry in os.listdir(base):
        if entry.startswith("."):
            continue
        candidate = os.path.join(base, entry, MAIL_SUBDIR, ACCOUNT_FILE)
        if os.path.isfile(candidate):
            out.append(entry)
    return out
