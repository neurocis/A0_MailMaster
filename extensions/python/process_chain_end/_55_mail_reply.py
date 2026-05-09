"""Auto-send final MailMaster email reply when agent responds."""

from __future__ import annotations

import asyncio
from typing import Any

from helpers.extension import Extension
from helpers.print_style import PrintStyle
from agent import AgentContext, LoopData, UserMessage
from usr.plugins.a0_mailmaster.helpers.dispatcher import CTX_EMAIL_HANDLER, CTX_EMAIL_ATTACHMENTS


MAX_SEND_RETRIES: int = 2
CTX_SEND_FAILURES: str = "_mailmaster_send_failures"


class MailMasterAutoReply(Extension):

    async def execute(self, loop_data: LoopData = LoopData(), **kwargs: Any):
        if not self.agent or self.agent.number != 0:
            return

        context = self.agent.context
        if not context.data.get(CTX_EMAIL_HANDLER):
            return

        response_text = _extract_last_response(context)
        if not response_text:
            return

        attachments = context.data.pop(CTX_EMAIL_ATTACHMENTS, [])
        if attachments:
            PrintStyle.info(f"MailMaster: sending reply with {len(attachments)} attachment(s)")
        asyncio.create_task(self._send_reply(context, response_text, attachments))

    async def _send_reply(
        self, context: AgentContext, response_text: str, attachments: list[str],
    ):
        from usr.plugins.a0_mailmaster.helpers.handler import send_email_reply

        error = await send_email_reply(context, response_text, attachments)
        if not error:
            context.data[CTX_SEND_FAILURES] = 0
            return

        failures = int(context.data.get(CTX_SEND_FAILURES, 0) or 0) + 1
        context.data[CTX_SEND_FAILURES] = failures
        if failures <= MAX_SEND_RETRIES:
            _notify_agent_of_failure(context, error, failures)
        else:
            PrintStyle.error(
                f"MailMaster send failed {failures} times, giving up: {error}"
            )
            context.log.log(
                type="error",
                heading="MailMaster send failed (max retries reached)",
                content=error,
            )


def _extract_last_response(context: AgentContext) -> str:
    with context.log._lock:
        logs = list(context.log.logs)
    if not logs:
        return ""
    for item in reversed(logs):
        if item.type == "response":
            return item.content or ""
    return ""


def _notify_agent_of_failure(context: AgentContext, error: str, attempt: int):
    msg = context.agent0.read_prompt(
        "fw.mail.send_failed.md",
        error=error,
        attempt=str(attempt),
        max_retries=str(MAX_SEND_RETRIES),
    )
    context.log.log(type="error", heading="MailMaster send failed", content=error)
    context.communicate(UserMessage(message="", system_message=[msg]))
