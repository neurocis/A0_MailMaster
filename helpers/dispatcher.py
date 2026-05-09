"""Email dispatch helpers — per-context variant.

No LLM dispatch round-trip is needed in MailMaster because each chat owns its
own inbox.  This module keeps just the thread-id parser, reply-subject builder,
and the canonical context-data keys used to round-trip email state through
``AgentContext.data``.
"""

from __future__ import annotations

import re

# Pattern for extracting the chat thread ID from an email subject.
# Matches: [a0-xxxxxxxx] anywhere in the subject.
_THREAD_ID_RE = re.compile(r"\[a0-([a-zA-Z0-9]+)\]")

# Context.data keys (kept compatible with _email_integration so existing prompts
# and reasoning patterns continue to work).  No leading underscore — these must
# survive context reload.
CTX_EMAIL_HANDLER = "email_handler"
CTX_EMAIL_SENDER = "email_sender"
CTX_EMAIL_THREAD_ID = "email_thread_id"
CTX_EMAIL_SUBJECT = "email_subject"
CTX_EMAIL_MESSAGE_ID = "email_message_id"
CTX_EMAIL_REFERENCES = "email_references"
CTX_EMAIL_LAST_BODY = "email_last_body"
# Optional: name of the persistent superordinate this mailbox is pinned to.
CTX_EMAIL_DELIVER_TO = "email_deliver_to"

# Transient — consumed per-reply, not persisted.
CTX_EMAIL_ATTACHMENTS = "_email_response_attachments"


def extract_thread_id(subject: str) -> str:
    match = _THREAD_ID_RE.search(subject or "")
    return match.group(1) if match else ""


def build_reply_subject(original_subject: str, thread_id: str) -> str:
    clean = _THREAD_ID_RE.sub("", original_subject or "").strip()
    if not clean.lower().startswith("re:"):
        clean = f"Re: {clean}"
    return f"{clean} [a0-{thread_id}]"
