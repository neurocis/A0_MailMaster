"""API endpoint for per-context A0 MailMaster.

Mirrors the helper-shadow guard pattern from A0 Scheduler so the plugin's
local ``helpers/`` directory does not accidentally shadow the framework's
``/a0/helpers`` package during plugin discovery.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_FRAMEWORK_ROOT = Path("/a0").resolve()
_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_PLUGIN_HELPERS = (_PLUGIN_ROOT / "helpers").resolve()
_ORIGINAL_SYS_PATH = list(sys.path)


def _path_resolves_to_plugin_root(entry: str) -> bool:
    try:
        candidate = Path(entry or os.getcwd()).resolve()
    except Exception:
        return False
    if candidate == _PLUGIN_ROOT:
        return True
    try:
        return candidate.parent == Path("/a0/usr/plugins").resolve()
    except Exception:
        return False


def _module_file_is_plugin_helper(module: object) -> bool:
    try:
        module_file = Path(str(getattr(module, "__file__", "") or "/")).resolve()
    except Exception:
        return False
    try:
        framework_helpers = (_FRAMEWORK_ROOT / "helpers").resolve()
        if module_file == framework_helpers / "__init__.py" or module_file.is_relative_to(framework_helpers):
            return False
    except Exception:
        pass
    try:
        if module_file == _PLUGIN_HELPERS / "__init__.py" or module_file.is_relative_to(_PLUGIN_HELPERS):
            return True
    except Exception:
        pass
    try:
        user_plugins = Path("/a0/usr/plugins").resolve()
        return module_file.is_relative_to(user_plugins) and "helpers" in module_file.parts
    except Exception:
        return False


try:
    for _name in list(sys.modules):
        if _name == "helpers" or _name.startswith("helpers."):
            if _module_file_is_plugin_helper(sys.modules[_name]):
                sys.modules.pop(_name, None)

    _framework_root_str = str(_FRAMEWORK_ROOT)
    sys.path = [
        p for p in sys.path
        if p != _framework_root_str and not _path_resolves_to_plugin_root(p)
    ]
    sys.path.insert(0, _framework_root_str)

    from helpers.api import ApiHandler, Request
    from helpers.errors import format_error
    from helpers.print_style import PrintStyle
    from agent import AgentContext
finally:
    sys.path = _ORIGINAL_SYS_PATH

from usr.plugins.a0_mailmaster.helpers import storage
from usr.plugins.a0_mailmaster.helpers.imap_client import (
    connect_imap, disconnect_imap, get_highest_uid,
)
from usr.plugins.a0_mailmaster.helpers.smtp_client import SmtpConfig, test_smtp
from usr.plugins.a0_mailmaster.helpers import handler as mail_handler


class AgentMail(ApiHandler):

    async def process(self, input: dict, request: Request) -> dict:
        action = str(input.get("action", "")).strip()
        if not action:
            return {"ok": False, "error": "Missing 'action'"}

        ctxid = str(input.get("ctxid") or "").strip()
        if not ctxid:
            return {"ok": False, "error": "Missing 'ctxid'"}

        try:
            method = getattr(self, f"_action_{action}", None)
            if method is None:
                return {"ok": False, "error": f"Unknown action '{action}'"}
            result = await method(ctxid, input)
            if isinstance(result, dict) and "ok" not in result:
                result["ok"] = True
            return result
        except Exception as e:  # noqa: BLE001
            PrintStyle.error(f"MailMaster API error ({action}): {format_error(e)}")
            return {"ok": False, "error": format_error(e)}

    # --------------------------------------------------------------
    # Read actions
    # --------------------------------------------------------------

    async def _action_list(self, ctxid: str, _input: dict) -> dict:
        account = storage.load_account(ctxid)
        return {
            "ctxid": ctxid,
            "account": storage.account_summary(account),
            "state": storage.load_state(ctxid),
            "recent_messages": storage.load_inbox(ctxid)[-50:],
            "superordinates": _list_superordinate_names(),
        }

    async def _action_list_messages(self, ctxid: str, input: dict) -> dict:
        limit_raw = input.get("limit")
        try:
            limit = int(limit_raw) if limit_raw is not None else 50
        except Exception:
            limit = 50
        items = storage.load_inbox(ctxid)
        return {"ctxid": ctxid, "recent_messages": items[-max(1, limit):]}

    async def _action_read_message(self, ctxid: str, input: dict) -> dict:
        message_id = str(input.get("message_id") or "").strip()
        if not message_id:
            return {"ok": False, "error": "Missing 'message_id'"}
        items = storage.load_inbox(ctxid)
        for item in reversed(items):
            if str(item.get("message_id") or "") == message_id:
                return {"ctxid": ctxid, "message": item}
        return {"ok": False, "error": "Message not found in cache"}

    # --------------------------------------------------------------
    # Mutating actions
    # --------------------------------------------------------------

    async def _action_set_account(self, ctxid: str, input: dict) -> dict:
        raw = input.get("account") or {}
        if not isinstance(raw, dict):
            return {"ok": False, "error": "'account' must be an object"}

        # If password is empty in the incoming payload, preserve the existing one.
        existing = storage.load_account(ctxid)
        if existing and not raw.get("password"):
            raw["password"] = existing.password

        # Build a MailAccount from the union of incoming fields and defaults.
        known = {f.name for f in storage.MailAccount.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        clean = {k: v for k, v in raw.items() if k in known}

        # Normalize numeric fields (form posts arrive as strings sometimes).
        for int_field in ("imap_port", "smtp_port", "poll_interval_seconds", "process_unread_days", "inbox_visible_count", "inbox_cache_count"):
            if int_field in clean and clean[int_field] not in (None, ""):
                try:
                    clean[int_field] = int(clean[int_field])
                except Exception:
                    pass
        if isinstance(clean.get("sender_whitelist"), str):
            clean["sender_whitelist"] = [
                s.strip() for s in clean["sender_whitelist"].split(",") if s.strip()
            ]

        account = storage.MailAccount(**clean)
        storage.save_account(ctxid, account)
        return {
            "ctxid": ctxid,
            "account": storage.account_summary(account),
            "state": storage.load_state(ctxid),
            "recent_messages": storage.load_inbox(ctxid)[-50:],
            "superordinates": _list_superordinate_names(),
        }

    async def _action_set_options(self, ctxid: str, input: dict) -> dict:
        existing = storage.load_account(ctxid)
        if existing is None:
            return {"ok": False, "error": "No account configured for this context"}
        options = input.get("options") or {}
        if not isinstance(options, dict):
            return {"ok": False, "error": "'options' must be an object"}
        from dataclasses import asdict
        merged = asdict(existing)
        for key, value in options.items():
            if key in merged:
                merged[key] = value
        # Round-trip via set_account so normalization is shared.
        return await self._action_set_account(ctxid, {"account": merged})

    async def _action_remove_account(self, ctxid: str, _input: dict) -> dict:
        storage.remove_account(ctxid)
        return {"ctxid": ctxid, "account": {}, "recent_messages": []}

    async def _action_test_account(self, ctxid: str, input: dict) -> dict:
        # Allow caller to pass an unsaved candidate account in the request body.
        candidate = input.get("account")
        if isinstance(candidate, dict):
            existing = storage.load_account(ctxid)
            if existing and not candidate.get("password"):
                candidate["password"] = existing.password
            known = {f.name for f in storage.MailAccount.__dataclass_fields__.values()}  # type: ignore[attr-defined]
            account = storage.MailAccount(**{k: v for k, v in candidate.items() if k in known})
        else:
            account = storage.load_account(ctxid)
        if account is None:
            return {"ok": False, "error": "No account configured to test"}

        results: list[dict] = []

        # IMAP probe (skipped for Exchange)
        if account.account_type == "imap":
            try:
                client = await connect_imap(
                    server=account.imap_server,
                    port=int(account.imap_port or 993),
                    username=account.username,
                    password=account.password,
                )
                uid = await get_highest_uid(client)
                await disconnect_imap(client)
                results.append({"test": "IMAP", "ok": True, "message": f"Connected, highest UID: {uid}"})
            except Exception as e:  # noqa: BLE001
                results.append({"test": "IMAP", "ok": False, "message": format_error(e)})

        # SMTP probe
        try:
            smtp_cfg = SmtpConfig(
                server=account.smtp_server or account.imap_server,
                port=int(account.smtp_port or 587),
                username=account.username,
                password=account.password,
            )
            error = await test_smtp(smtp_cfg)
            results.append({
                "test": "SMTP",
                "ok": not error,
                "message": error or "Authenticated successfully",
            })
        except Exception as e:  # noqa: BLE001
            results.append({"test": "SMTP", "ok": False, "message": format_error(e)})

        ok = all(r["ok"] for r in results) if results else False
        return {
            "ctxid": ctxid,
            "results": results,
            "success": ok,
        }

    async def _action_send_test(self, ctxid: str, _input: dict) -> dict:
        account = storage.load_account(ctxid)
        if account is None:
            return {"ok": False, "error": "No account configured"}
        error = await mail_handler.send_test_email(account)
        return {
            "ctxid": ctxid,
            "sent": not error,
            "error": error or "",
            "to": account.username,
        }

    async def _action_refresh(self, ctxid: str, _input: dict) -> dict:
        await mail_handler.poll_mailbox(ctxid)
        return {
            "ctxid": ctxid,
            "state": storage.load_state(ctxid),
            "recent_messages": storage.load_inbox(ctxid)[-50:],
        }

    async def _action_mark_read(self, ctxid: str, input: dict) -> dict:
        message_id = str(input.get("message_id") or "").strip()
        if not message_id:
            return {"ok": False, "error": "Missing 'message_id'"}
        items = storage.load_inbox(ctxid)
        changed = False
        for item in items:
            if str(item.get("message_id") or "") == message_id:
                item["read"] = True
                changed = True
        if changed:
            account = storage.load_account(ctxid)
            cap = int(getattr(account, "inbox_cache_count", 50) or 50) if account else 50
            storage.save_inbox(ctxid, items, cap=cap)
        return {"ctxid": ctxid, "changed": changed, "recent_messages": storage.load_inbox(ctxid)[-50:]}

    async def _action_list_superordinates(self, _ctxid: str, _input: dict) -> dict:
        return {"superordinates": _list_superordinate_names()}


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _list_superordinate_names() -> list[dict]:
    """List visible AgentContext names suitable for the deliver_to dropdown."""
    out: list[dict] = []
    for ctx in AgentContext._contexts.values():  # type: ignore[attr-defined]
        if not isinstance(ctx, AgentContext):
            continue
        name = (ctx.name or "").strip()
        if not name:
            continue
        out.append({"id": ctx.id, "name": name})
    out.sort(key=lambda x: x["name"].lower())
    return out
