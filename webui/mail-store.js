import { createStore } from "/js/AlpineStore.js";
import * as API from "/js/api.js";

function toast(kind, message) {
  const store = window.Alpine?.store?.("notificationStore");
  const title = "A0 MailMaster";
  const method = kind === "success" ? "frontendSuccess" : kind === "warning" ? "frontendWarning" : kind === "info" ? "frontendInfo" : "frontendError";
  if (store && typeof store[method] === "function") store[method](message, title);
  else console[kind === "error" ? "error" : "log"](`[${title}] ${message}`);
}

function selectedContextId() {
  const stores = window.Alpine?.stores || {};
  const candidates = [
    stores.chat?.context?.id,
    stores.chat?.ctxid,
    stores.chat?.selectedContextId,
    stores.context?.id,
    stores.input?.context,
    stores.chatStore?.context?.id,
  ];
  for (const value of candidates) {
    if (value && typeof value === "string") return value;
  }
  const match = String(window.location.pathname || "").match(/\/chat\/([^/]+)/);
  if (match) return decodeURIComponent(match[1]);
  const params = new URLSearchParams(window.location.search);
  return params.get("ctxid") || params.get("context") || "";
}

function emptyAccount() {
  return {
    enabled: false,
    account_type: "imap",
    provider: "custom",
    imap_server: "",
    imap_port: 993,
    smtp_server: "",
    smtp_port: 587,
    username: "",
    password: "",
    poll_mode: "seconds",
    poll_interval_seconds: 60,
    poll_interval_cron: "*/2 * * * *",
    process_unread_days: 0,
    sender_whitelist: [],
    agent_instructions: "",
    deliver_to: "",
    inbox_visible_count: 10,
    inbox_cache_count: 50,
  };
}

function applyProviderDefaults(account) {
  const p = account.provider;
  if (p === "gmail") {
    account.imap_server = "imap.gmail.com"; account.imap_port = 993;
    account.smtp_server = "smtp.gmail.com"; account.smtp_port = 587;
  } else if (p === "icloud") {
    account.imap_server = "imap.mail.me.com"; account.imap_port = 993;
    account.smtp_server = "smtp.mail.me.com"; account.smtp_port = 587;
  } else if (p === "yahoo") {
    account.imap_server = "imap.mail.yahoo.com"; account.imap_port = 993;
    account.smtp_server = "smtp.mail.yahoo.com"; account.smtp_port = 587;
  } else if (p === "microsoft365") {
    account.imap_server = "outlook.office365.com"; account.imap_port = 993;
    account.smtp_server = "smtp.office365.com"; account.smtp_port = 587;
  } else if (p === "exchange") {
    account.account_type = "exchange";
  }
}

export const store = createStore("mailMaster", {
  visible: false,
  loading: false,
  ctxid: "",
  account: emptyAccount(),
  state: {},
  recent_messages: [],
  superordinates: [],
  selectedMessage: null,
  pollTimer: null,

  init() {},

  async toggle() {
    this.visible = !this.visible;
    if (this.visible) await this.onOpen();
  },

  async onOpen() {
    this.ctxid = selectedContextId();
    if (!this.ctxid) {
      toast("error", "Could not determine the current chat context.");
      return;
    }
    await this.refresh();
    this.startAutoRefresh();
  },

  cleanup() {
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.pollTimer = null;
  },

  startAutoRefresh() {
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.pollTimer = setInterval(() => this.refresh(false), 15000);
  },

  async call(action, payload = {}) {
    const body = { action, ctxid: this.ctxid || selectedContextId(), ...payload };
    const result = await API.callJsonApi("plugins/a0_mailmaster/agent_mail", body);
    if (!result?.ok) throw new Error(result?.error || `${action} failed`);
    return result;
  },

  hydrate(result) {
    if (result.account) this.account = { ...emptyAccount(), ...result.account, password: "" };
    if (result.state) this.state = result.state || {};
    if (Array.isArray(result.recent_messages)) this.recent_messages = result.recent_messages.slice().reverse();
    if (Array.isArray(result.superordinates)) this.superordinates = result.superordinates;
  },

  async refresh(showToast = false) {
    this.loading = true;
    try {
      const result = await this.call("list");
      this.hydrate(result);
      if (showToast) toast("success", "Mail status refreshed.");
    } catch (e) {
      toast("error", e.message || String(e));
    } finally {
      this.loading = false;
    }
  },

  async saveAccount() {
    this.loading = true;
    try {
      const account = { ...this.account };
      if (typeof account.sender_whitelist === "string") account.sender_whitelist = account.sender_whitelist.split(",").map(x => x.trim()).filter(Boolean);
      const result = await this.call("set_account", { account });
      this.hydrate(result);
      toast("success", "Mailbox settings saved.");
    } catch (e) {
      toast("error", e.message || String(e));
    } finally {
      this.loading = false;
    }
  },

  async testAccount() {
    this.loading = true;
    try {
      const result = await this.call("test_account", { account: this.account });
      const summary = (result.results || []).map(r => `${r.test}: ${r.ok ? "OK" : r.message}`).join("; ");
      toast(result.success ? "success" : "error", summary || "No test results returned.");
    } catch (e) {
      toast("error", e.message || String(e));
    } finally {
      this.loading = false;
    }
  },

  async sendTest() {
    this.loading = true;
    try {
      const result = await this.call("send_test");
      if (result.sent) toast("success", `Test email sent to ${result.to}.`);
      else toast("error", result.error || "Test email failed.");
    } catch (e) {
      toast("error", e.message || String(e));
    } finally {
      this.loading = false;
    }
  },

  async forceRefresh() {
    this.loading = true;
    try {
      const result = await this.call("refresh");
      this.hydrate(result);
      toast("success", "Mailbox poll completed.");
    } catch (e) {
      toast("error", e.message || String(e));
    } finally {
      this.loading = false;
    }
  },

  async removeAccount() {
    if (!window.confirm("Remove MailMaster configuration and cached messages for this chat?")) return;
    this.loading = true;
    try {
      const result = await this.call("remove_account");
      this.hydrate(result);
      this.account = emptyAccount();
      this.recent_messages = [];
      toast("success", "Mailbox removed.");
    } catch (e) {
      toast("error", e.message || String(e));
    } finally {
      this.loading = false;
    }
  },

  providerChanged() { applyProviderDefaults(this.account); },

  async openMessage(msg) {
    this.selectedMessage = msg;
    if (!msg?.message_id) return;
    try {
      const result = await this.call("read_message", { message_id: msg.message_id });
      this.selectedMessage = result.message || msg;
    } catch (e) {
      toast("error", e.message || String(e));
    }
  },

  closeMessage() { this.selectedMessage = null; },

  formatDate(ts) {
    if (!ts) return "";
    try { return new Date(Number(ts) * 1000).toLocaleString(); } catch { return ""; }
  },

  statusLabel() {
    if (!this.account?.username) return "Needs setup";
    if (this.state?.last_error) return "Error";
    return this.account.enabled ? "Live" : "Disabled";
  },

  statusClass() {
    const s = this.statusLabel();
    return s === "Live" ? "ok" : s === "Error" ? "bad" : "warn";
  },
});
