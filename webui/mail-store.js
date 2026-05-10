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
  mailHostEl: null,
  mailLiftEls: [],
  mailOutputEl: null,
  mailResizeHandler: null,
  mailResizeRaf: 0,
  placementCleanupTimer: null,

  init() {},

  async toggle() {
    this.visible = !this.visible;
    if (this.visible) await this.onOpen();
    else this.close();
  },

  close() {
    this.visible = false;
    this.selectedMessage = null;
    this.cleanup();
  },

  async onOpen() {
    this.ctxid = selectedContextId();
    if (!this.ctxid) {
      toast("error", "Could not determine the current chat context.");
      return;
    }
    await this.refresh();
    this.startAutoRefresh();
    this.installMailResizeListener();
    window.requestAnimationFrame(() => this.syncPanelPlacement());
  },

  cleanup() {
    if (this.pollTimer) clearInterval(this.pollTimer);
    this.pollTimer = null;
    this.removeMailResizeListener();
    this.clearPanelPlacement();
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
      window.requestAnimationFrame(() => this.syncPanelPlacement());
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
      window.requestAnimationFrame(() => this.syncPanelPlacement());
    } catch (e) {
      toast("error", e.message || String(e));
    }
  },

  closeMessage() { this.selectedMessage = null; window.requestAnimationFrame(() => this.syncPanelPlacement()); },


  mailAnchor() { return document.querySelector(".a0-mailmaster-anchor"); },
  mailButton() { return document.querySelector(".a0-mailmaster-anchor > .text-button"); },
  mailActionHost() {
    const anchor = this.mailAnchor();
    return anchor?.closest?.(".chat-bottom-actions-bar") || anchor?.parentElement || anchor;
  },
  mailComposerReferenceEl(host) {
    return document.getElementById("chat-input-container") || document.getElementById("input-section") || host;
  },
  mailComposerLiftTargets(host) {
    const targets = [];
    const add = (el) => {
      if (!el || targets.includes(el)) return;
      if (el.closest?.(".chat-bottom-actions-bar") || el.classList?.contains("chat-bottom-actions-bar")) return;
      for (const existing of targets) if (existing && existing.contains?.(el)) return;
      for (let i = targets.length - 1; i >= 0; i -= 1) if (el.contains?.(targets[i])) targets.splice(i, 1);
      targets.push(el);
    };
    try {
      const reference = this.mailComposerReferenceEl(host);
      const progressBox = document.getElementById("progress-bar-box");
      if (progressBox && !(reference && (progressBox === reference || progressBox.contains?.(reference) || reference.contains?.(progressBox)))) add(progressBox);
      add(reference);
    } catch (_e) {}
    return targets;
  },
  liftComposerElements(host, lift) {
    try {
      const targets = this.mailComposerLiftTargets(host);
      for (const previous of this.mailLiftEls || []) {
        if (!targets.includes(previous)) {
          previous.classList.remove("a0-mailmaster-compose-lifted");
          previous.style.removeProperty("--a0-mail-panel-lift");
        }
      }
      this.mailLiftEls = targets;
      for (const el of targets) {
        el.style.setProperty("--a0-mail-panel-lift", `${lift}px`);
        el.classList.add("a0-mailmaster-compose-lifted");
      }
    } catch (_e) {}
  },
  clearComposerLift() {
    try {
      for (const el of this.mailLiftEls || []) {
        el.classList.remove("a0-mailmaster-compose-lifted");
        el.style.removeProperty("--a0-mail-panel-lift");
      }
      this.mailLiftEls = [];
    } catch (_e) {}
  },
  mailOutputHost(host) {
    try {
      const history = document.getElementById("chat-history");
      if (history) return history;
      const hostRect = host?.getBoundingClientRect?.();
      if (!hostRect) return null;
      const candidates = Array.from(document.querySelectorAll('[data-role="messages"], .messages, .message-list, .chat-messages, .monologue, main, section'));
      let best = null, bestScore = -Infinity;
      for (const el of candidates) {
        if (!el || el === host || host.contains(el) || el.contains(host)) continue;
        const rect = el.getBoundingClientRect();
        if (rect.width < 260 || rect.height < 160) continue;
        if (rect.bottom > hostRect.top + 24) continue;
        if (rect.right < hostRect.left + 80 || rect.left > hostRect.right - 80) continue;
        const style = window.getComputedStyle(el);
        const canScroll = /(auto|scroll)/.test(`${style.overflowY} ${style.overflow}`) || el.scrollHeight > el.clientHeight + 24;
        const verticalCloseness = Math.max(0, 420 - Math.abs(hostRect.top - rect.bottom));
        const widthOverlap = Math.min(rect.right, hostRect.right) - Math.max(rect.left, hostRect.left);
        const score = (canScroll ? 1000 : 0) + verticalCloseness + Math.max(0, widthOverlap) - Math.abs(rect.width - hostRect.width) * 0.15;
        if (score > bestScore) { bestScore = score; best = el; }
      }
      return best;
    } catch (_e) { return null; }
  },
  mailLowerChromeTop(host) {
    try {
      const hostRect = host?.getBoundingClientRect?.();
      const inputSection = document.getElementById("input-section");
      const progressBox = document.getElementById("progress-bar-box");
      const candidates = [progressBox, inputSection, host].filter(Boolean);
      let top = Number.POSITIVE_INFINITY;
      for (const el of candidates) {
        const rect = el.getBoundingClientRect();
        if (!rect || rect.height <= 0) continue;
        if (rect.bottom < 0) continue;
        top = Math.min(top, rect.top);
      }
      if (Number.isFinite(top)) return Math.round(top);
      return Math.round(hostRect?.top || 0);
    } catch (_e) { return 0; }
  },
  liftOutputHost(host, lift) {
    try {
      const output = this.mailOutputHost(host);
      if (this.mailOutputEl && this.mailOutputEl !== output) this.clearOutputLift();
      if (!output) return;
      this.mailOutputEl = output;
      output.classList.add("a0-mailmaster-output-lifted");
      if (!output.dataset.a0MailHasOriginals) {
        const computed = window.getComputedStyle(output);
        output.dataset.a0MailHasOriginals = "1";
        output.dataset.a0MailOriginalHeight = output.style.height || "";
        output.dataset.a0MailOriginalMaxHeight = output.style.maxHeight || "";
        output.dataset.a0MailOriginalPaddingBottom = output.style.paddingBottom || "";
        output.dataset.a0MailOriginalMarginBottom = output.style.marginBottom || "";
        output.dataset.a0MailBasePaddingBottom = String(Number.parseFloat(computed.paddingBottom) || 0);
        output.dataset.a0MailBaseHeight = String(output.getBoundingClientRect().height || output.clientHeight || 0);
      }
      const rect = output.getBoundingClientRect();
      const lowerTop = this.mailLowerChromeTop(host);
      const desiredBottom = Math.max(0, lowerTop - 2);
      const targetHeightFromGeometry = Math.max(140, Math.round(desiredBottom - rect.top));
      const baseHeight = Number.parseFloat(output.dataset.a0MailBaseHeight || "0") || rect.height || output.clientHeight || targetHeightFromGeometry;
      const targetHeight = Math.min(Math.round(baseHeight), targetHeightFromGeometry);
      const basePadding = Number.parseFloat(output.dataset.a0MailBasePaddingBottom || "0") || 0;
      output.style.height = `${targetHeight}px`;
      output.style.maxHeight = `${targetHeight}px`;
      output.style.paddingBottom = `${Math.round(basePadding + Math.max(0, lift * 0.25))}px`;
      output.style.marginBottom = "0px";
    } catch (_e) {}
  },
  clearOutputLift() {
    try {
      if (!this.mailOutputEl) return;
      const output = this.mailOutputEl;
      output.classList.remove("a0-mailmaster-output-lifted");
      output.style.height = output.dataset.a0MailOriginalHeight || "";
      output.style.maxHeight = output.dataset.a0MailOriginalMaxHeight || "";
      output.style.paddingBottom = output.dataset.a0MailOriginalPaddingBottom || "";
      output.style.marginBottom = output.dataset.a0MailOriginalMarginBottom || "";
      delete output.dataset.a0MailHasOriginals;
      delete output.dataset.a0MailOriginalHeight;
      delete output.dataset.a0MailOriginalMaxHeight;
      delete output.dataset.a0MailOriginalPaddingBottom;
      delete output.dataset.a0MailOriginalMarginBottom;
      delete output.dataset.a0MailBasePaddingBottom;
      delete output.dataset.a0MailBaseHeight;
      this.mailOutputEl = null;
    } catch (_e) {}
  },
  syncPanelPlacement() {
    try {
      if (this.placementCleanupTimer) { window.clearTimeout(this.placementCleanupTimer); this.placementCleanupTimer = null; }
      const anchor = this.mailAnchor();
      const button = this.mailButton();
      const host = this.mailActionHost();
      if (!anchor || !button || !host) return;
      if (this.mailHostEl && this.mailHostEl !== host) {
        this.mailHostEl.classList.remove("a0-mailmaster-host-lifted");
        this.mailHostEl.style.removeProperty("--a0-mail-panel-lift");
      }
      this.mailHostEl = host;
      const hostRect = host.getBoundingClientRect();
      const buttonRect = button.getBoundingClientRect();
      const viewportHeight = window.innerHeight || document.documentElement.clientHeight || 800;
      const margin = Number.parseFloat(getComputedStyle(anchor).getPropertyValue("--a0-mail-panel-margin")) || 8;
      const anchorRect = anchor.getBoundingClientRect();
      const reference = this.mailComposerReferenceEl(host);
      const referenceRect = reference?.getBoundingClientRect?.();
      const activeReferenceLift = reference ? (Number.parseFloat(reference.style.getPropertyValue("--a0-mail-panel-lift")) || Number.parseFloat(getComputedStyle(reference).getPropertyValue("--a0-mail-panel-lift")) || 0) : 0;
      const panelBottom = Math.round(anchorRect.top || buttonRect.top || hostRect.top);
      const referenceUnliftedBottom = referenceRect ? Math.round(referenceRect.bottom + activeReferenceLift) : null;
      const originalComposerGap = referenceUnliftedBottom !== null ? Math.max(0, Math.round(panelBottom - referenceUnliftedBottom)) : 0;
      const desiredComposerGap = Math.max(2, Math.round(margin * 0.35));
      const panelViewportLimit = Math.max(160, Math.round(Math.min(viewportHeight - (margin * 2), panelBottom - margin)));
      const baseHeight = Math.round(Math.min(330, panelViewportLimit, Math.max(210, viewportHeight * 0.27)));
      const currentDesiredHeight = Math.min(panelViewportLimit, Math.max(baseHeight, originalComposerGap + desiredComposerGap));
      const desiredHeight = Math.min(panelViewportLimit, Math.max(260, Math.round(currentDesiredHeight * 1.6)));
      const lift = Math.max(0, Math.round(desiredHeight - originalComposerGap + desiredComposerGap));
      const boundsCandidates = [referenceRect, document.getElementById("chat-input-container")?.getBoundingClientRect?.(), document.getElementById("input-section")?.getBoundingClientRect?.(), this.mailOutputHost(host)?.getBoundingClientRect?.(), hostRect].filter((rect) => rect && rect.width > 0);
      const contentRect = boundsCandidates.find((rect) => rect.width >= 260) || hostRect;
      const viewportWidth = window.innerWidth || document.documentElement.clientWidth || hostRect.width || 1024;
      const panelLeft = Math.max(margin, Math.round(contentRect.left));
      const panelRight = Math.min(viewportWidth - margin, Math.round(contentRect.right));
      const panelWidth = Math.max(240, panelRight - panelLeft);
      const offsetLeft = Math.round((anchorRect.left || buttonRect.left) - panelLeft);
      const tabLeft = Math.max(0, Math.min(panelWidth - buttonRect.width, Math.round(buttonRect.left - panelLeft)));
      anchor.style.setProperty("--a0-mail-panel-width", `${Math.round(panelWidth)}px`);
      anchor.style.setProperty("--a0-mail-panel-height", `${desiredHeight}px`);
      anchor.style.setProperty("--a0-mail-panel-max-height", `${desiredHeight}px`);
      anchor.style.setProperty("--a0-mail-tab-offset-left", `${offsetLeft}px`);
      anchor.style.setProperty("--a0-mail-tab-width", `${Math.ceil(buttonRect.width)}px`);
      anchor.style.setProperty("--a0-mail-tab-left", `${tabLeft}px`);
      host.classList.add("a0-mailmaster-host-lifted");
      this.liftComposerElements(host, lift);
      this.liftOutputHost(host, lift);
    } catch (_e) {}
  },
  clearPanelPlacement() {
    try {
      const anchor = this.mailAnchor();
      if (this.mailHostEl) {
        this.mailHostEl.classList.remove("a0-mailmaster-host-lifted");
        this.mailHostEl.style.removeProperty("--a0-mail-panel-lift");
        this.mailHostEl = null;
      }
      if (anchor) {
        anchor.style.removeProperty("--a0-mail-panel-width");
        anchor.style.removeProperty("--a0-mail-panel-height");
        anchor.style.removeProperty("--a0-mail-panel-max-height");
        anchor.style.removeProperty("--a0-mail-tab-offset-left");
        anchor.style.removeProperty("--a0-mail-tab-width");
        anchor.style.removeProperty("--a0-mail-tab-left");
      }
      this.clearComposerLift();
      this.clearOutputLift();
    } catch (_e) {}
  },
  schedulePanelPlacement() {
    try {
      if (!this.visible) return;
      if (this.mailResizeRaf) window.cancelAnimationFrame(this.mailResizeRaf);
      this.mailResizeRaf = window.requestAnimationFrame(() => { this.mailResizeRaf = 0; this.syncPanelPlacement(); });
    } catch (_e) {}
  },
  installMailResizeListener() {
    try {
      if (this.mailResizeHandler) return;
      this.mailResizeHandler = () => this.schedulePanelPlacement();
      window.addEventListener("resize", this.mailResizeHandler, { passive: true });
      window.addEventListener("orientationchange", this.mailResizeHandler, { passive: true });
      window.visualViewport?.addEventListener?.("resize", this.mailResizeHandler, { passive: true });
    } catch (_e) {}
  },
  removeMailResizeListener() {
    try {
      if (this.mailResizeHandler) {
        window.removeEventListener("resize", this.mailResizeHandler);
        window.removeEventListener("orientationchange", this.mailResizeHandler);
        window.visualViewport?.removeEventListener?.("resize", this.mailResizeHandler);
        this.mailResizeHandler = null;
      }
      if (this.mailResizeRaf) { window.cancelAnimationFrame(this.mailResizeRaf); this.mailResizeRaf = 0; }
    } catch (_e) {}
  },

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
