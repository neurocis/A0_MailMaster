# A0 MailMaster

Per-agent email integration for Agent Zero. Each chat context owns its own IMAP/Exchange inbox and SMTP sender, configured from a bottom-tab pop-up panel like A0 Scheduler.

## Runtime plugin name

```text
a0_mailmaster
```

## Repository name

```text
A0_MailMaster
```

## Highlights

- **Per-context mailbox.** No global handler registry. Configure mail directly on the chat that should own it.
- **Bottom-tab UI.** Inline pop-up above the composer with the most recent inbound messages and an Account form for credentials.
- **IMAP + Exchange polling.** UID-tracked incremental fetch with first-run options for unread backfill.
- **SMTP replies with markdown→HTML.** Threaded with `[a0-<thread_id>]` subject markers and `In-Reply-To` / `References`.
- **Inline progress updates.** When the agent calls `response` with `break_loop=false`, MailMaster sends an interim email and keeps the loop running.
- **Optional persistent superordinate routing.** Pin a mailbox to a named superordinate so all inbound mail is delivered into that persistent agent context instead of the configuring chat.

## Storage layout

All state for a given chat lives under that chat's directory:

```text
/a0/usr/chats/<contextid>/mail/
├── account.json     # Per-context account configuration
├── state.json       # IMAP UID cursor and last-poll timestamps
├── inbox.json       # Cached metadata for the most recent inbound messages
├── attachments/     # Downloaded attachments scoped per message
└── outbox.log       # Sent-reply audit trail
```

Deleting the chat removes the mail account with it. Mail data never leaks into a global namespace.

## API

```text
POST /api/plugins/a0_mailmaster/agent_mail
```

Supported actions:

- `list`
- `set_account`
- `test_account`
- `remove_account`
- `send_test`
- `refresh`
- `list_messages`
- `read_message`
- `mark_read`
- `set_options`

## Configuration scope

- **Settings section**: none (configuration lives entirely in the bottom-tab UI)
- **Per-project config**: `false`
- **Per-agent config**: `false`

## Plugin metadata

- **Name**: `a0_mailmaster`
- **Title**: `A0 MailMaster`
- **Description**: Per-agent email integration. Each chat owns its own IMAP/Exchange inbox and SMTP sender, configured from a bottom-tab panel like A0 Scheduler.
