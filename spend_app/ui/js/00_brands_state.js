/* Per brand: its symbol and its colour, on a light and on a dark background. */
const MONO = ["#22304a", "#e0e4ee"];
const BLUE = ["#265fc4", "#83b8ff"];
const VIOLET = ["#5a50aa", "#b8b1f6"];
const GREEN = ["#067855", "#69d9b3"];
const CLAY = ["#c54c13", "#ff9767"];
const BRAND_STYLES = {
  "claude": ["claude", CLAY],
  "claude-code": ["claude", CLAY],
  "claude_local": ["claude", CLAY],
  "anthropic": ["anthropic", ["#5b4a37", "#ece4da"]],
  "codex": ["codex", ["#22304a", "#d0d4ff"]],
  "codex_local": ["codex", ["#22304a", "#d0d4ff"]],
  "openai": ["openai", ["#0a7a5f", "#4fd0ab"]],
  "opencode-go": ["opencode", GREEN],
  "opencode": ["zai", VIOLET],
  "muse": ["meta", BLUE],
  "grok": ["grok", MONO],
  "xai": ["xai", MONO],
  "zcode": ["zai", VIOLET],
  "zai": ["zai", VIOLET],
  "antigravity": ["antigravity", BLUE],
  "cursor": ["cursor", MONO],
  "traycer": ["traycer", ["#4840bb", "#a9a4ff"]],
  "gemini": ["gemini", ["#4f46e5", "#9aa0ff"]],
  "openrouter": ["openrouter", VIOLET],
  "deepseek": ["deepseek", BLUE],
  "copilot": ["copilot", MONO],
  "copilot_local": ["copilot", MONO],
  "qoder": ["qoder", VIOLET],
  "qoder_local": ["qoder", VIOLET],
  "minimax": ["minimax", ["#be123c", "#fda4af"]],
  "minimax_local": ["minimax", ["#be123c", "#fda4af"]],
  "custom": ["custom", ["#5d687c", "#a6b0c2"]]
};

function resolveBrand(rawKey) {
  const k = String(rawKey || "").toLowerCase().trim();
  if (Object.hasOwn(BRAND_STYLES, k)) return BRAND_STYLES[k];
  if (k.startsWith("opencode-go")) return BRAND_STYLES["opencode-go"];
  if (k.includes("deepseek")) return BRAND_STYLES["deepseek"];
  if (k.includes("anthropic")) return BRAND_STYLES["anthropic"];
  if (k.includes("claude")) return BRAND_STYLES["claude"];
  if (k.includes("openai")) return BRAND_STYLES["openai"];
  if (k.includes("codex")) return BRAND_STYLES["codex"];
  if (k.includes("opencode")) return BRAND_STYLES["opencode-go"];
  if (k.includes("muse") || k.includes("meta")) return BRAND_STYLES["muse"];
  if (k.includes("grok")) return BRAND_STYLES["grok"];
  if (k.includes("xai")) return BRAND_STYLES["xai"];
  if (k.includes("zcode") || k.includes("zai")) return BRAND_STYLES["zcode"];
  if (k.includes("antigravity")) return BRAND_STYLES["antigravity"];
  if (k.includes("cursor")) return BRAND_STYLES["cursor"];
  if (k.includes("traycer")) return BRAND_STYLES["traycer"];
  if (k.includes("gemini")) return BRAND_STYLES["gemini"];
  if (k.includes("openrouter")) return BRAND_STYLES["openrouter"];
  if (k.includes("copilot")) return BRAND_STYLES["copilot"];
  if (k.includes("qoder")) return BRAND_STYLES["qoder"];
  if (k.includes("minimax")) return BRAND_STYLES["minimax"];
  return BRAND_STYLES["custom"];
}

function logoHtml(key, cls = "logo-badge", inUse = false) {
  const [symbol, [light, dark]] = resolveBrand(key);
  const pip = inUse ? '<span class="live-pip"></span>' : "";
  return `<span class="${cls} brand-chip" style="--bl:${light};--bd:${dark}" aria-hidden="true"><svg><use href="#${symbol}"/></svg>${pip}</span>`;
}

function fmtTokens(val) {
  if (val === null || val === undefined || val === "") return "\u2014";
  const n = Number(val);
  if (!Number.isFinite(n)) return "—";
  // The unit is chosen after rounding: 999,950 reads 1.0M, not 1000.0K.
  if (Math.abs(n) >= 999.95e6) return (n / 1e9).toFixed(2) + "B";
  if (Math.abs(n) >= 999.95e3) return (n / 1e6).toFixed(1) + "M";
  if (Math.abs(n) >= 1e3) return (n / 1e3).toFixed(1) + "K";
  return Math.round(n).toLocaleString();
}

function formatUnits(value) {
  const n = finiteOrNull(value);
  return n == null ? "—" : n.toLocaleString("en-US", { maximumFractionDigits: 6 });
}

function creditReading(row) {
  if (!row?.creditEvents) return "";
  const billed = row.billedCredits == null ? "Billed amount unknown" : formatUnits(row.billedCredits) + " billed credits";
  return formatUnits(row.credits) + " list credits · " + billed;
}

function fmtCredits(val) {
  const n = finiteOrNull(val);
  if (n == null) return "—";
  if (Math.abs(n) >= 999.95e3) return (n / 1e6).toFixed(1) + "M";
  if (Math.abs(n) >= 1e3) return (n / 1e3).toFixed(1) + "K";
  return formatUnits(n);
}

// Keep formatters, never report values. A webview can change language without reloading.
let localFormats = {};
window.addEventListener?.("languagechange", () => { localFormats = {}; });

function fmtMoney(val) {
  if (val === null || val === undefined) return "Unpriced";
  const n = Number(val);
  if (!Number.isFinite(n) || n < 0) return "Unpriced";
  if (n > 0 && n < 0.005) return "<$0.01";
  localFormats.money ??= new Intl.NumberFormat(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return "$" + localFormats.money.format(n);
}

function fmtCountdown(iso) {
  if (!iso) return "";
  const ms = Date.parse(iso) - Date.now();
  if (!Number.isFinite(ms)) return "";
  if (ms <= 0) return "resets soon";
  const mins = Math.floor(ms / 60000);
  if (mins < 60) return `${Math.max(1, mins)}m`;
  const hrs = Math.floor(mins / 60);
  const remMins = mins % 60;
  if (hrs < 24) return remMins >= 10 ? `${hrs}h ${remMins}m` : `${hrs}h`;
  const days = Math.floor(hrs / 24);
  const remHrs = hrs % 24;
  return remHrs > 0 ? `${days}d ${remHrs}h` : `${days}d`;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>'"]/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
}

const state = {
  analyticsWindow: "1d",
  tool: "all",
  h9KnownTools: [],
  h9Mode: "stacked",
  h9Hover: null,
  h9Pinned: null,
  h9View: "overview",
  h9Entity: null,
  h9Summary: null,
  h9SummaryScope: null,
  h9Deferred: true,
  h9EntityData: null,
  h9SortKey: "value",
  h9SortDir: -1,
  h9OnlyUnpriced: false,
  h9ModelsExpanded: false,
  chartUnit: "usd",
  breakdown: "model",
  planPeriod: "month",
  primaryTool: "",
  h9MixOpen: true,
  h9HeatFocus: 0,
  h9HeatCell: null,
  h9HeatShort: false,
  h9DetailHover: null,
  h9DetailPinned: null,
  h9Request: 0,
  h9DetailRequest: 0,
  h9DetailReturnFocus: null,
  h9RangeAnchorId: null,
  h9RangeIncludeMain: false,
  period: "today",
  machine: "all",
  topmost: false,
  autoFade: true,
  glass: { enabled: false, supported: false, active: false, reason: "" },
  glassRev: null,
  idleOpacity: 0.38,
  pillLimit: null,
  providerOrder: [],
  dismissedPlans: [],
  demo: false,
  setupOpen: false,
  report: null,
  displayedUsd: 0,
  suppressNextClick: false,
  settingsOpen: false,
  settingsTab: "sources",
  settingsTrigger: null,
  planSettings: { data: null, loading: false, saving: false, editor: null, error: "" },
  theme: window.burnrateTheme ? window.burnrateTheme.pref() : "system",
  closeToTray: false,
  closeToTab: true,
  hideFromTaskbar: false,
  lowQuotaAlerts: false,
  trayAvailable: false,
  version: "",
  update: null,
  /* H10 ops/hud */
  diagnosticsOpen: false,
  diagnosticsData: null,
  lastPlanCheckAt: 0,
  savingQuickPlan: false,
  updateInfo: null,
  updateCheck: { status: "idle", error: "" },
  settingsData: { connections: [], machines: [], setup: {}, hubAvailable: false },
  editingSource: null,
  editingProfile: null,
  addingProvider: null,
  addDraft: null,
  accountAuthMode: "login",
  accountBusy: false,
  // H5 + Cloud
  accountError: null,
  accountDraft: { email: "", password: "", computerName: "" },
  cloudTarget: "auto",
  customHubUrl: "",
  cloudOtpPending: false,
  cloudOtpEmail: "",
  cloudPairCodeIssued: null,
  cloudPairCopied: false,
  cloudPairBusy: false,
  cloudResetOpen: false,
  cloudResetStep: "request",
  cloudResetEmail: "",
  cloudResetBusy: false,
  cloudResetError: null,
  cloudEmailOpen: false,
  cloudEmailStep: "request",
  cloudEmailTarget: "",
  cloudEmailBusy: false,
  cloudEmailError: null,
  cloudDeleteOpen: false,
  cloudDeleteBusy: false,
  cloudDeleteError: null,
  changePwOpen: false,
  changePwBusy: false,
  changePwError: null,
  removeConfirmId: null,
  removeBusyId: null,
  signOutBusy: false,
  /* H11 settings */
  setupScan: {
    status: "idle", data: null, readId: 0, scanning: false, startedAt: "",
    pollTimer: 0, pollStarted: 0, pollId: 0, appliedPoll: 0, progressText: "",
    pendingConsent: [], consentRevision: 0, error: "", completeBusy: false, deferBusy: false
  },
  notifications: { status: "idle", available: true, kinds: [], pending: [], servicePending: false, testing: false, testStatus: "", testError: false },
  diagnostics: { busy: false, text: "", status: "", showBox: false, isError: false },
  syncTrigger: { busy: false, status: "", code: "", isError: false },
  forceReauthSignIn: false,
  restartingService: false,
  pricingRefreshBusy: false,
  quickPeekHotkey: {
    loaded: false,
    supported: true,
    enabled: false,
    shortcut: "off",
    registered: false,
    conflict: false,
    error: "",
    busy: false,
    presets: [
      { id: "off", label: "Off" },
      { id: "ctrl+alt+b", label: "Ctrl+Alt+B" },
      { id: "ctrl+shift+b", label: "Ctrl+Shift+B" },
      { id: "win+alt+b", label: "Win+Alt+B" }
    ]
  },
  diagHealth: {
    busy: false,
    repairBusy: false,
    exportBusy: false,
    data: null,
    error: "",
    lastActions: [],
    exportStatus: "",
    exportError: false
  }
};

function syncUiBusy() {
  if (!apiAvailable() || !window.pywebview.api.set_ui_busy) return;
  const scopeOpen = document.getElementById("scopePopover")?.classList.contains("open");
  const rangeOpen = document.getElementById("h9RangePopover")?.classList.contains("open");
  window.pywebview.api.set_ui_busy(!!(state.settingsOpen || scopeOpen || rangeOpen || document.querySelector(".pop-menu:popover-open, dialog[open]")));
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  if (cardOpen()) announce(msg);
  // A popover joins the top layer last, so a message is never hidden behind an open card.
  if (el.showPopover) {
    if (el.matches(":popover-open")) el.hidePopover();
    el.showPopover();
  }
  el.classList.add("show");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => {
    el.classList.remove("show");
    if (el.hidePopover) showToast._t = setTimeout(() => el.hidePopover(), 240);
  }, 2600);
}

function announce(msg) {
  // Chosen when it speaks: a card may open or close right after the message.
  const region = () => cardOpen() ? cardLive : document.getElementById("liveRegion");
  if (region()) region().textContent = "";
  setTimeout(() => { if (region()) region().textContent = msg; }, 30);
}

function apiAvailable() {
  return window.pywebview && window.pywebview.api;
}

function apiHas(name) {
  return !!(apiAvailable() && typeof window.pywebview.api[name] === "function");
}

function prefersReducedMotion() {
  try { return window.matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (e) { return false; }
}
