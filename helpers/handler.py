"""A0 MailMaster — per-context email orchestration.

Forked from ``plugins/_email_integration/helpers/handler.py`` and simplified:

- The owning chat context is the inbox owner. There is no LLM dispatcher round
  trip. Inbound mail is delivered straight into the context (or, if the account
  has ``deliver_to`` set, into the named persistent superordinate context).
- Account, state, and inbox cache live under ``/a0/usr/chats/<ctxid>/mail/``.
- A poll loop task is run per ``ctxid`` from the job_loop extension.
"""

from __future__ import annotations

import asyncio
import base64
import uuid
from dataclasses import asdict
from typing import Any

from agent import Agent, AgentContext, AgentContextType, UserMessage
from helpers import guids, runtime
from helpers import message_queue as mq
from helpers.persist_chat import save_tmp_chat
from helpers.print_style import PrintStyle
from helpers.errors import format_error
from initialize import initialize_agent

from usr.plugins.a0_mailmaster.helpers import dispatcher as disp
from usr.plugins.a0_mailmaster.helpers import storage
from usr.plugins.a0_mailmaster.helpers.imap_client import (
    InboundMessage,
    connect_imap,
    disconnect_imap,
    fetch_new,
    fetch_unread_since,
    get_highest_uid,
    connect_exchange,
    fetch_unread_exchange,
)
from usr.plugins.a0_mailmaster.helpers.smtp_client import SmtpConfig, send_reply


PLUGIN_NAME = "a0_mailmaster"


# Poll task registry — lives here (not in extension module) because
# extension modules are re-executed on each job_loop tick (cache disabled),
# which would reset module-level state and orphan running tasks.
_poll_tasks: dict[str, asyncio.Task] = {}  # type: ignore[type-arg]


# ------------------------------------------------------------------
# Public: poll one mailbox
# ------------------------------------------------------------------

async def poll_mailbox(ctxid: str) -> None:
    """Poll the mailbox for ``ctxid`` once.

    Reads ``account.json``, fetches new messages, routes them, persists state
    and inbox cache. Failures are logged on ``state.json`` and surfaced via
    PrintStyle but never raised to the caller.
    """
    account = storage.load_account(ctxid)
    if account is None or not account.enabled:
        return

    try:
        if account.account_type == "exchange":
            await _poll_exchange(ctxid, account)
        else:
            await _poll_imap(ctxid, account)
        storage.record_poll_success(ctxid)
    except Exception as e:  # noqa: BLE001 — defensive top-level
        err = format_error(e)
        PrintStyle.error(f"MailMaster poll error ({ctxid}): {err}")
        storage.record_poll_error(ctxid, err)


# ------------------------------------------------------------------
# IMAP polling
# ------------------------------------------------------------------

async def _poll_imap(ctxid: str, account: storage.MailAccount) -> None:
    state = storage.load_state(ctxid)
    last_uid = int(state.get("last_uid", 0) or 0)
    whitelist = list(account.sender_whitelist or [])
    process_unread_days = int(account.process_unread_days or 0)
    download_dir = storage.attachments_dir(ctxid)

    client = await connect_imap(
        server=account.imap_server,
        port=int(account.imap_port or 993),
        username=account.username,
        password=account.password,
    )
    try:
        if last_uid == 0:
            if process_unread_days > 0:
                messages, highest = await fetch_unread_since(
                    client, download_dir, process_unread_days, whitelist or None,
                )
                highest = highest or await get_highest_uid(client)
                state["last_uid"] = highest
                storage.save_state(ctxid, state)
                if messages:
                    PrintStyle.info(
                        f"MailMaster ({ctxid}): processing {len(messages)} unread"
                        f" from last {process_unread_days} days"
                    )
                    await _route_messages(ctxid, account, messages)
                else:
                    PrintStyle.info(
                        f"MailMaster ({ctxid}): no unread in last {process_unread_days} days"
                    )
            else:
                highest = await get_highest_uid(client)
                state["last_uid"] = highest
                storage.save_state(ctxid, state)
                PrintStyle.info(f"MailMaster ({ctxid}): initialized at UID {highest}")
            return

        messages, new_uid = await fetch_new(
            client, download_dir, last_uid, whitelist or None,
        )

        if new_uid > last_uid:
            state["last_uid"] = new_uid
            storage.save_state(ctxid, state)

        if messages:
            PrintStyle.info(f"MailMaster ({ctxid}): {len(messages)} new messages")
            await _route_messages(ctxid, account, messages)
    finally:
        await disconnect_imap(client)


# ------------------------------------------------------------------
# Exchange polling
# ------------------------------------------------------------------

async def _poll_exchange(ctxid: str, account: storage.MailAccount) -> None:
    download_dir = storage.attachments_dir(ctxid)
    whitelist = list(account.sender_whitelist or [])
    since_days = int(account.process_unread_days or 0)

    ex_account = await connect_exchange(
        server=account.imap_server,
        username=account.username,
        password=account.password,
    )
    messages = await fetch_unread_exchange(
        ex_account, download_dir, whitelist or None, since_days=since_days,
    )
    if messages:
        PrintStyle.info(f"MailMaster ({ctxid}): {len(messages)} new (Exchange)")
        await _route_messages(ctxid, account, messages)


# ------------------------------------------------------------------
# Routing
# ------------------------------------------------------------------

async def _route_messages(
    ctxid: str, account: storage.MailAccount, messages: list[InboundMessage],
) -> None:
    own_address = (account.username or "").lower()
    target_ctx = _resolve_target_context(ctxid, account)
    if target_ctx is None:
        PrintStyle.warning(
            f"MailMaster ({ctxid}): owner context not found; messages dropped"
        )
        return
    target_ctxid = target_ctx.id

    for msg in messages:
        if own_address and _is_own_email(msg.sender, own_address):
            PrintStyle.info(f"MailMaster: skipping self-sent from {msg.sender}")
            continue
        try:
            await _deliver_to_context(target_ctx, account, msg)
            storage.append_inbox_entry(
                ctxid,
                sender=msg.sender,
                subject=msg.subject,
                snippet=msg.body or "",
                message_id=msg.message_id or "",
                has_attachments=bool(msg.attachments),
                routed_to=target_ctxid,
                cap=int(account.inbox_cache_count or 50),
            )
        except Exception as e:  # noqa: BLE001
            PrintStyle.error(f"MailMaster route error ({ctxid}): {format_error(e)}")


def _resolve_target_context(
    owner_ctxid: str, account: storage.MailAccount,
) -> AgentContext | None:
    """Return the context that should receive inbound mail.

    If ``account.deliver_to`` is set, look up that named persistent
    superordinate context. Fall back to the owner context (the chat that owns
    this mailbox configuration). If neither is found, return None.
    """
    deliver_to = (account.deliver_to or "").strip()
    if deliver_to:
        for ctx in AgentContext._contexts.values():  # type: ignore[attr-defined]
            if not isinstance(ctx, AgentContext):
                continue
            if (ctx.name or "").strip().lower() == deliver_to.lower():
                return ctx
            if ctx.id == deliver_to:
                return ctx
        # Named target not found — fall through to owner so mail isn't lost.
        PrintStyle.warning(
            f"MailMaster: deliver_to='{deliver_to}' not resolved; "
            f"using owner {owner_ctxid}"
        )

    return AgentContext.get(owner_ctxid)


async def _deliver_to_context(
    context: AgentContext, account: storage.MailAccount, msg: InboundMessage,
) -> None:
    """Inject an inbound email into ``context`` as a user message.

    Initializes (or refreshes) the email session metadata on ``context.data``
    and uses ``context.communicate`` so the agent picks the message up via the
    standard pipeline.  Adds a system context prompt on first inbound.
    """
    handler_name = f"mailmaster:{account.username or context.id}"
    is_first_message = not context.data.get(disp.CTX_EMAIL_HANDLER)

    # Thread id comes from the subject if present, else generate a new one.
    thread_id = disp.extract_thread_id(msg.subject) or context.data.get(
        disp.CTX_EMAIL_THREAD_ID, ""
    ) or guids.generate_id()

    # Update / initialize email session metadata.
    context.data[disp.CTX_EMAIL_HANDLER] = handler_name
    context.data[disp.CTX_EMAIL_SENDER] = msg.sender
    context.data[disp.CTX_EMAIL_THREAD_ID] = thread_id
    if is_first_message or not context.data.get(disp.CTX_EMAIL_SUBJECT):
        context.data[disp.CTX_EMAIL_SUBJECT] = msg.subject
    context.data[disp.CTX_EMAIL_MESSAGE_ID] = msg.message_id
    context.data[disp.CTX_EMAIL_LAST_BODY] = msg.body
    if account.deliver_to:
        context.data[disp.CTX_EMAIL_DELIVER_TO] = account.deliver_to

    refs_list: list[str] = []
    existing_refs = context.data.get(disp.CTX_EMAIL_REFERENCES, "")
    if existing_refs:
        refs_list.extend(existing_refs.split())
    if msg.references:
        for r in msg.references.split():
            if r not in refs_list:
                refs_list.append(r)
    if msg.message_id and msg.message_id not in refs_list:
        refs_list.append(msg.message_id)
    context.data[disp.CTX_EMAIL_REFERENCES] = " ".join(refs_list)

    # Stash the owner ctxid so the reply path can find the account.json
    # regardless of which context actually received the message.
    owner_ctxid = _owner_ctxid_for_account(account, fallback=context.id)
    if owner_ctxid:
        context.data["email_owner_ctxid"] = owner_ctxid

    agent = context.agent0
    user_msg = _build_user_message(agent, account, msg)

    msg_id = str(uuid.uuid4())
    if is_first_message:
        system_ctx = agent.read_prompt("fw.mail.system_context.md")
        mq.log_user_message(context, user_msg, msg.attachments or [], message_id=msg_id, source=" (email)")
        context.communicate(UserMessage(
            message=user_msg,
            system_message=[system_ctx],
            attachments=msg.attachments,
            id=msg_id,
        ))
    else:
        mq.log_user_message(context, user_msg, msg.attachments or [], message_id=msg_id, source=" (email)")
        context.communicate(UserMessage(
            message=user_msg,
            attachments=msg.attachments,
            id=msg_id,
        ))

    save_tmp_chat(context)
    PrintStyle.success(
        f"MailMaster: delivered '{msg.subject[:50]}' from {msg.sender} to {context.id}"
    )


def _owner_ctxid_for_account(account: storage.MailAccount, fallback: str = "") -> str:
    """Find which ctxid the account.json belongs to."""
    for candidate in storage.list_configured_contexts():
        cand_account = storage.load_account(candidate)
        if cand_account and cand_account.username == account.username and cand_account.imap_server == account.imap_server:
            return candidate
    return fallback


# ------------------------------------------------------------------
# Sender helpers
# ------------------------------------------------------------------

def _is_own_email(sender: str, own_address: str) -> bool:
    s = (sender or "").lower()
    if "<" in s:
        try:
            start = s.index("<") + 1
            end = s.index(">", start)
            return s[start:end].strip() == own_address
        except ValueError:
            return False
    return s.strip() == own_address


# ------------------------------------------------------------------
# Message builders
# ------------------------------------------------------------------

def _build_user_message(
    agent: Agent, account: storage.MailAccount, msg: InboundMessage,
) -> str:
    text = agent.read_prompt(
        "fw.mail.user_message.md",
        sender=msg.sender,
        recipient=account.username,
        subject=msg.subject,
        body=msg.body,
    )
    instructions = (account.agent_instructions or "").strip()
    if instructions:
        text += agent.read_prompt(
            "fw.mail.user_message_instructions.md", instructions=instructions,
        )
    return text


# ------------------------------------------------------------------
# Reply sending (called from process_chain_end and tool_execute_after)
# ------------------------------------------------------------------

async def send_email_reply(
    context: AgentContext,
    response_text: str,
    attachments: list[str] | None = None,
) -> str | None:
    """Send a reply for the email session active on ``context``.

    Returns ``None`` on success, or an error string on failure.
    """
    handler_name = context.data.get(disp.CTX_EMAIL_HANDLER)
    if not handler_name:
        return "No email session on this context"

    # Resolve the owning mailbox account. The owner ctxid is stashed when the
    # message is delivered; for legacy contexts fall back to current ctx id.
    owner_ctxid = context.data.get("email_owner_ctxid") or context.id
    account = storage.load_account(owner_ctxid)
    if account is None:
        # Try every configured mailbox in case the owner ctxid was lost.
        for candidate in storage.list_configured_contexts():
            account = storage.load_account(candidate)
            if account is not None:
                owner_ctxid = candidate
                break
    if account is None:
        return f"No mailbox account found for handler '{handler_name}'"

    sender = context.data.get(disp.CTX_EMAIL_SENDER, "")
    if not sender:
        return "Cannot reply — no email sender on context"

    original_subject = context.data.get(disp.CTX_EMAIL_SUBJECT, "")
    thread_id = context.data.get(disp.CTX_EMAIL_THREAD_ID, "") or guids.generate_id()
    original_msg_id = context.data.get(disp.CTX_EMAIL_MESSAGE_ID, "")
    references = context.data.get(disp.CTX_EMAIL_REFERENCES, "")

    subject = disp.build_reply_subject(original_subject, thread_id)

    smtp_cfg = SmtpConfig(
        server=account.smtp_server or account.imap_server,
        port=int(account.smtp_port or 587),
        username=account.username,
        password=account.password,
    )

    attachment_data = await _read_attachments_via_rfc(attachments)

    last_body = (context.data.get(disp.CTX_EMAIL_LAST_BODY, "") or "").strip()
    if last_body:
        quoted = "\n> " + "\n> ".join(last_body.splitlines())
        response_text = f"{response_text}\n\nOn previous message:\n{quoted}"

    error = await send_reply(
        config=smtp_cfg,
        to=sender,
        subject=subject,
        body=response_text,
        in_reply_to=original_msg_id,
        references=references,
        attachments=attachment_data or None,
    )

    storage.append_outbox_log(
        owner_ctxid,
        to=sender,
        subject=subject,
        ok=not error,
        error=error or "",
    )
    return error


async def _read_attachments_via_rfc(
    paths: list[str] | None,
) -> list[tuple[str, bytes]]:
    if not paths:
        return []
    from usr.plugins.a0_mailmaster.helpers.attachment_reader import read_attachment

    results: list[tuple[str, bytes]] = []
    for path in paths:
        data = await runtime.call_development_function(read_attachment, path)
        if data.get("error"):
            PrintStyle.error(f"MailMaster attachment: {data['error']}")
            continue
        results.append((data["name"], base64.b64decode(data["content_b64"])))
    return results


# ------------------------------------------------------------------
# Test helpers (used by API)
# ------------------------------------------------------------------

async def send_test_email(account: storage.MailAccount) -> str | None:
    """Send a quick self-test email. Returns None on success or an error."""
    smtp_cfg = SmtpConfig(
        server=account.smtp_server or account.imap_server,
        port=int(account.smtp_port or 587),
        username=account.username,
        password=account.password,
    )
    return await send_reply(
        config=smtp_cfg,
        to=account.username,
        subject="A0 MailMaster — Test",
        body="This is a test email from A0 MailMaster.",
    )
