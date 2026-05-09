"""A0 MailMaster background poll scheduler.

Scans per-context mail/account.json files and keeps one asyncio polling task per
enabled mailbox context.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

try:
    from helpers.extension import Extension
except Exception:  # pragma: no cover
    class Extension:  # type: ignore
        def __init__(self, agent: Any | None = None, **kwargs: Any) -> None:
            self.agent = agent

try:
    from crontab import CronTab
except Exception:  # pragma: no cover
    CronTab = None  # type: ignore

from helpers.print_style import PrintStyle
from helpers.errors import format_error


DEFAULT_INTERVAL: int = 60
MIN_INTERVAL: int = 5


class MailMasterPollLoop(Extension):

    async def execute(self, **kwargs: Any) -> None:
        from usr.plugins.a0_mailmaster.helpers import storage
        from usr.plugins.a0_mailmaster.helpers.handler import _poll_tasks

        enabled_ctxids: set[str] = set()
        for ctxid in storage.list_configured_contexts():
            account = storage.load_account(ctxid)
            if account and account.enabled:
                enabled_ctxids.add(ctxid)

        for ctxid in list(_poll_tasks):
            if ctxid not in enabled_ctxids or _poll_tasks[ctxid].done():
                task = _poll_tasks.pop(ctxid, None)
                if task and not task.done():
                    task.cancel()

        for ctxid in enabled_ctxids:
            if ctxid not in _poll_tasks or _poll_tasks[ctxid].done():
                _poll_tasks[ctxid] = asyncio.create_task(_mailbox_poll_loop(ctxid))


async def _mailbox_poll_loop(ctxid: str) -> None:
    from usr.plugins.a0_mailmaster.helpers import storage
    from usr.plugins.a0_mailmaster.helpers.handler import poll_mailbox

    while True:
        account = storage.load_account(ctxid)
        if account is None or not account.enabled:
            break

        try:
            async with storage._lock_for(ctxid):  # serialize state.json and fetch for this ctxid
                await poll_mailbox(ctxid)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            PrintStyle.error(f"MailMaster poll loop error ({ctxid}): {format_error(e)}")

        await asyncio.sleep(_get_sleep_seconds(account))


def _get_sleep_seconds(account) -> float:
    mode = getattr(account, "poll_mode", "seconds")
    if mode == "cron" and CronTab is not None:
        expr = getattr(account, "poll_interval_cron", "*/2 * * * *") or "*/2 * * * *"
        try:
            cron = CronTab(expr)
            next_sec = cron.next(now=datetime.now(timezone.utc))  # type: ignore[union-attr]
            return max(float(next_sec), MIN_INTERVAL)
        except Exception:
            return DEFAULT_INTERVAL
    try:
        return max(float(getattr(account, "poll_interval_seconds", DEFAULT_INTERVAL) or DEFAULT_INTERVAL), MIN_INTERVAL)
    except Exception:
        return DEFAULT_INTERVAL
