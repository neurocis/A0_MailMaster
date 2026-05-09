"""Inject MailMaster email context into active email sessions."""

from __future__ import annotations

from typing import Any

from helpers.extension import Extension
from agent import LoopData
from usr.plugins.a0_mailmaster.helpers.dispatcher import CTX_EMAIL_HANDLER


class MailMasterContextPrompt(Extension):

    async def execute(
        self,
        system_prompt: list[str] = [],
        loop_data: LoopData = LoopData(),
        **kwargs: Any,
    ):
        if not self.agent:
            return
        if self.agent.context.data.get(CTX_EMAIL_HANDLER):
            system_prompt.append(
                self.agent.read_prompt("fw.mail.system_context_reply.md")
            )
