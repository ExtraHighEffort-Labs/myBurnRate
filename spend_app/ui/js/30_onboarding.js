/* ---------- Guided first run: what is on this PC, until Done. Afterwards only while there is no usage to show. ---------- */
const ONBOARD_STALE_MS = 8000;
const ONBOARD_RETRY_MS = 30000;
state.onboarding = {
  status: "idle",
  data: null,
  fetching: false,
  fetchPromise: null,
  refetchQueued: false,
  fetchedAt: 0,
  sig: "",
  renderedSig: null,
  renderedUsage: false,
  renderedStatus: "",
  expanded: null,
  pinned: false,
  seenUsage: false,
  open: { tools: false, api: false, sync: false },
  checkedAt: 0,
  sampleBusy: false,
  busy: false,
  connectAllBusy: false,
  connectingSource: "",
  planDrafts: {},
  planErrors: {},
  planBusyKey: "",
  pendingRebuild: false,
  pointerInAccount: false,
  error: "",
  loadError: "",
  loadCode: "",
  draft: { source: "", value: "" }
};

const OB_ACCOUNT_CONTAINER_SEL = '.h5-ob-account, form[data-hub-account-ctx="onboarding"], form[data-cloud-ctx="onboarding"]';
const OB_DRAFTED_INPUT_IDS = new Set([
  "obHubAccountUser",
  "obHubAccountPass",
  "obHubAccountComp",
  "ob_customHubUrlInput",
]);
const OB_UNDRAFTED_INPUT_IDS = [
  "ob_cloudPairCodeInput",
  "ob_cloudVerifyCodeInput",
  "obHubSetupToken",
  "ob_cloudResetEmailInput",
  "ob_cloudResetCode",
  "ob_cloudResetNewPass",
  "ob_cloudResetDisconnect",
];

const reportHasTools = () => !!state.report && getNormalizedProviders(state.report).length > 0;
/* Setup that is being read stays up when the first usage arrives. Only Done closes it. */
const setupShown = () => state.onboarding.pinned || !reportHasTools();

function onboardingSig(data) {
  if (!data || typeof data !== "object") return "";
  if (data.scan && typeof data.scan === "object") {
    const stableScan = Object.assign({}, data.scan);
    delete stableScan.checkedAt;
    delete stableScan.progress;
    return JSON.stringify(Object.assign({}, data, { scan: stableScan }));
  }
  return JSON.stringify(data);
}

function onboardingAccountFormContainer(el) {
  if (!el || typeof el.closest !== "function") return null;
  return el.closest(OB_ACCOUNT_CONTAINER_SEL);
}

function onboardingHasDirtyUndraftedInput(list) {
  if (!list) return false;
  const container = list.querySelector(OB_ACCOUNT_CONTAINER_SEL);
  if (!container) return false;
  const fields = container.querySelectorAll("input, textarea");
  for (const el of fields) {
    if (!el || el.hidden || el.disabled) continue;
    const type = String(el.type || "").toLowerCase();
    if (type === "hidden") continue;
    if (OB_DRAFTED_INPUT_IDS.has(el.id)) continue;
    if (type === "checkbox" || type === "radio") {
      if (el.dataset.obDirty === "1" && el.checked !== !!el.defaultChecked) return true;
      continue;
    }
    const val = String(el.value || "");
    if (el.dataset.obDirty === "1" && val.trim() !== "") return true;
    if (val !== String(el.defaultValue || "") && val.trim() !== "") return true;
  }
  return false;
}

function onboardingAccountFormActive() {
  const list = document.getElementById("providerList");
  if (!list) return false;
  if (state.onboarding.pointerInAccount) return true;
  const active = document.activeElement;
  if (active && list.contains(active) && onboardingAccountFormContainer(active)) return true;
  if ((state.accountBusy || state.cloudResetBusy) && list.querySelector(OB_ACCOUNT_CONTAINER_SEL)) return true;
  if (onboardingHasDirtyUndraftedInput(list)) return true;
  return false;
}

function onboardingFormInputFocused() {
  return onboardingAccountFormActive();
}

function validatePlanPriceInput(inputEl, draftVal = "") {
  if (inputEl && inputEl.validity && inputEl.validity.badInput) {
    return { ok: false, error: "Enter a valid USD amount (e.g. 20 or 19.99)." };
  }
  const raw = String(inputEl ? inputEl.value : (draftVal ?? "")).trim();
  if (!raw) {
    return { ok: false, error: "Enter a monthly price between $0.01 and $1,000,000." };
  }
  const parsed = Number(raw);
  if (!Number.isFinite(parsed) || parsed < 0.01 || parsed > 1000000) {
    return { ok: false, error: "Price must be between $0.01 and $1,000,000." };
  }
  if (Math.round(parsed * 100) / 100 !== parsed) {
    return { ok: false, error: "Enter a price with at most 2 decimal places." };
  }
  return { ok: true, value: parsed };
}

function setOnboardingChrome(on) {
  if (!on && state.onboarding) {
    state.onboarding.expanded = null;
    state.onboarding.error = "";
    state.onboarding.draft = { source: "", value: "" };
  }
  document.getElementById("providersCard").classList.toggle("is-onboarding", on);
  if (!on) return;
  clearForecast();
  sayOverview("", "", "setup");
  document.getElementById("ovAlerts").hidden = true;
  document.getElementById("moreTools").hidden = false;
  document.getElementById("providersTitle").textContent = "Get started";
  document.getElementById("providerList")._limitsMarkup = null;
}

async function loadOnboarding(opts = {}) {
  const ob = state.onboarding;
  const force = !!(opts && opts.force) || ob.status === "idle";
  if (ob.fetching && ob.fetchPromise) {
    if (force) ob.refetchQueued = true;
    try { await ob.fetchPromise; } catch (err) {}
    if (ob.fetching && ob.fetchPromise) {
      try { await ob.fetchPromise; } catch (err) {}
    }
    if (!ob.refetchQueued && ob.status !== "idle") return;
  }
  if (!apiHas("get_onboarding_data")) {
    ob.refetchQueued = false;
    ob.status = "failed";
    ob.fetchedAt = Date.now() + 1e12;
    return;
  }
  ob.refetchQueued = false;
  ob.fetching = true;
  if (ob.status === "idle" || !ob.data) ob.status = "loading";
  const run = (async () => {
    let next = null;
    let scanRes = null;
    let failure = { error: "The background service did not answer." };
    const scanRead = ++state.setupScan.readId;
    const consentRevision = state.setupScan.consentRevision;
    try {
      const [obSettled, scanSettled] = await Promise.allSettled([
        window.pywebview.api.get_onboarding_data(),
        apiHas("get_setup_scan") ? window.pywebview.api.get_setup_scan() : Promise.resolve(null)
      ]);
      const res = obSettled.status === "fulfilled" ? obSettled.value : null;
      if (res && res.ok && (Array.isArray(res.tools) || Array.isArray(res.apiSources))) next = res;
      else if (res && res.error) failure = res;
      scanRes = scanSettled.status === "fulfilled" ? scanSettled.value : null;
    } catch (err) { next = null; }
    if (scanRead !== state.setupScan.readId) {
      if (next && state.setupScan.data) next.scan = state.setupScan.data;
    } else if (scanRes && scanRes.ok) {
      h11PreserveConsent(scanRes, consentRevision);
      state.setupScan.data = scanRes;
      state.setupScan.status = "ready";
      state.setupScan.error = "";
      if (next) next = Object.assign({}, next, { scan: scanRes });
    } else if (scanRes && scanRes.error) {
      state.setupScan.error = String(scanRes.error);
      state.setupScan.status = "failed";
    }
    const invalidatedDuringFetch = ob.status === "idle";
    const needsRefetch = invalidatedDuringFetch || ob.refetchQueued;
    ob.fetching = false;
    ob.fetchPromise = null;
    if (needsRefetch && !next) {
      return loadOnboarding({ force: true });
    }
    ob.fetchedAt = Date.now();
    const sig = onboardingSig(next);
    const loadError = next ? "" : String(failure.error);
    const changed = ob.status !== (next ? "ready" : "failed") || sig !== ob.sig || loadError !== ob.loadError;
    ob.loadError = loadError;
    ob.loadCode = next ? "" : String(failure.code || "");
    ob.data = next;
    ob.sig = sig;
    ob.status = next ? "ready" : "failed";
    if (changed && setupShown()) rebuildOnboarding();
    if (needsRefetch) {
      return loadOnboarding({ force: true });
    }
  })();
  ob.fetchPromise = run;
  return run;
}

function renderOnboarding() {
  const ob = state.onboarding;
  const age = Date.now() - ob.fetchedAt;
  const formTyping = onboardingFormInputFocused();
  if (ob.status === "idle") {
    ob.status = "loading";
    loadOnboarding({ force: true });
  } else if (ob.status === "ready" && !ob.expanded && !ob.busy && !ob.connectAllBusy && !ob.connectingSource && !ob.planBusyKey && !formTyping && age > ONBOARD_STALE_MS) {
    loadOnboarding();
  } else if (ob.status === "failed" && !formTyping && age > ONBOARD_RETRY_MS) {
    loadOnboarding();
  }
  const mounted = !!document.querySelector("#providerList .ob, #providerList .empty-state");
  if (mounted && ob.status === "loading" && (ob.data || ob.loadError)) return;
  if (mounted && (ob.expanded || ob.busy || ob.connectAllBusy || ob.connectingSource || ob.planBusyKey)) return;
  if (mounted && ob.renderedStatus === ob.status && ob.renderedSig === ob.sig && ob.renderedUsage === reportHasTools()) return;
  if (mounted && formTyping) {
    ob.pendingRebuild = true;
    return;
  }
  rebuildOnboarding();
}

const OB_CHEVRON = '<span class="chevron" aria-hidden="true"><svg width="12.5" height="12.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg></span>';

function onboardingFallbackHtml() {
  return `
    <div class="empty-state">
      <div>No AI providers connected yet.</div>
      <button class="btn-secondary" type="button" onclick="openSettings('sources')">Connect a source</button>
    </div>`;
}

function eligibleDetectedProfilesFor(t) {
  if (!t || !Array.isArray(t.detectedProfiles)) return [];
  return t.detectedProfiles.filter(p => p && !p.sameAccountAs && (p.candidateId || p.folder));
}

function onboardingScan() {
  const data = state.onboarding.data;
  return (data && data.scan) || (apiHas("get_setup_scan") ? state.setupScan.data : null);
}

function onboardingFoundTools() {
  const tools = state.onboarding.data && state.onboarding.data.tools;
  return (Array.isArray(tools) ? tools : []).filter(t => t.detected || t.active);
}

/* Which screen: "failed", "loading", "empty" (nothing to read from), "setup" (until Done) or "waiting" (Done, no usage yet). */
function onboardingView() {
  const { data, status, pinned } = state.onboarding;
  if (status === "failed") return "failed";
  if (!data) return "loading";
  const connected = data.hubConnected || (data.apiSources || []).some(a => a.connected);
  if (!connected && !reportHasTools() && !onboardingFoundTools().length) return "empty";
  return data.setupCompleted === true && !pinned ? "waiting" : "setup";
}

/* "first": found, and being read for the first time. "none": read, but it has not been used yet. */
function onboardingHistory(t, scan) {
  if (!scan || !scan.ok) return "";
  // The check can be older than the usage: what is in came from the only tool there is.
  if (reportHasTools() && onboardingFoundTools().filter(tool => tool.active).length === 1) return "";
  const row = [...(scan.lanes || []), ...(scan.usageOnly || [])].find(item => (item.source || item.key) === t.source);
  if (!row || row.usage?.state === "missing") return "none";
  const state = scan.sourceDetails?.[t.source]?.state;
  if (["not_checked", "awaiting_ingest", "reading"].includes(state)) return "first";
  return state === "detected_without_history" || row.usage?.state === "waiting" ? "none" : "";
}

/* When usage will appear. The same sentence before and after Done. */
function onboardingUsageNote(tools, scan) {
  const active = tools.filter(t => t.active);
  if (!active.length) {
    if (tools.length) return "Connect a tool to see its usage here.";
    return "Your numbers appear here within a few minutes.";
  }
  if (active.some(t => onboardingHistory(t, scan) !== "none")) {
    return "Reading your usage now. It appears here in about a minute.";
  }
  const names = active.map(t => t.name || t.source);
  return `Usage appears here after you next use ${names.length > 3 ? "one of these tools" : new Intl.ListFormat("en", { type: "disjunction" }).format(names)}.`;
}

function onboardingToolRowHtml(t) {
  const ob = state.onboarding;
  const scan = onboardingScan();
  const source = scan?.sourceDetails?.[t.source] || {};
  const profilesCount = eligibleDetectedProfilesFor(t).length;
  const canConnectDefault = !!t.canConnect && apiHas("connect_source");
  const canConnectProfiles = !t.canConnect && !t.manualOnly && profilesCount > 0 && apiHas("add_profile");
  const trouble = t.active && ["failed", "stalled", "store_gone"].includes(source.state);
  let badge = ["Found", ""];
  let detail = t.detail || "Found on this PC";
  if (trouble) {
    badge = H11_HEALTH_BADGES[source.state];
    detail = source.nextAction || source.reason || detail;
  } else if (t.active) {
    badge = ["Connected", "ok"];
    const history = onboardingHistory(t, scan);
    if (history === "first") detail = "Reading its usage for the first time";
    else if (history === "none" && detail === "Reading usage") detail = "No usage yet. It appears after you next use it.";
  }
  if (profilesCount) detail += ` · ${profilesCount} more ${profilesCount === 1 ? "profile" : "profiles"} found`;
  const btnLabel = ob.connectingSource === t.source
    ? "Connecting…"
    : (canConnectProfiles && t.active
      ? (profilesCount === 1 ? "Add profile" : `Add ${profilesCount} profiles`)
      : "Connect");
  const showsUsage = row => row.source === t.source && !["missing", "waiting"].includes(row.usage?.state);
  const limits = t.active ? (scan?.lanes || []).filter(showsUsage) : [];
  const limitLines = limits.map(row => {
    const meter = row.meter || {};
    const text = ["ok", "held", "off"].includes(meter.state) ? meter.text : meter.fix || meter.detail || "No reading yet";
    return `<div class="source-meta">${esc(limits.length > 1 ? `${row.name} limit` : "Limit")}: ${esc(text)}</div>`;
  }).join("");
  return `
    <div class="ob-item">
      <div class="ob-row">
        ${logoHtml(t.brand || t.source, "source-logo")}
        <div class="source-info">
          <div class="source-name">${esc(t.name || t.source)}</div>
          <div class="source-meta">${esc(detail)}</div>
          ${limitLines}
        </div>
        <div class="ob-row-right">
          ${t.active || !canConnectDefault ? `<span class="state-badge ${badge[1]}">${badge[0]}</span>` : ""}
          ${canConnectDefault || canConnectProfiles ? `<button class="btn-secondary ob-quick-connect" type="button" data-ob-connect-source="${esc(t.source)}" aria-label="${esc(`${btnLabel} · ${t.name || t.source}`)}" ${ob.connectAllBusy || ob.connectingSource ? "disabled" : ""}>${btnLabel}</button>` : ""}
        </div>
      </div>
    </div>`;
}

function onboardingPlanCardsHtml(scan) {
  const ob = state.onboarding;
  const rawSuggestions = scan && scan.plans && Array.isArray(scan.plans.suggestions) ? scan.plans.suggestions : [];
  if (!rawSuggestions.length) return "";
  const dismissed = new Set(state.dismissedPlans);
  const suggestions = rawSuggestions.filter(item => item && !dismissed.has(String(item.lane || item.tool_key || "")));
  if (!suggestions.length) return "";
  const cards = suggestions.map(sug => {
    const laneKey = String(sug.lane || sug.tool_key || "");
    const defaultAmt = Number(sug.amount_usd || 0);
    const draftVal = Object.hasOwn(ob.planDrafts, laneKey)
      ? ob.planDrafts[laneKey]
      : (defaultAmt > 0 ? String(defaultAmt) : "");
    const planErr = Object.hasOwn(ob.planErrors, laneKey) ? ob.planErrors[laneKey] : "";
    const cadence = String(sug.cadence || "monthly");
    const cadenceShort = cadence === "monthly" ? "mo" : cadence;
    const busy = ob.planBusyKey === laneKey;
    return `
      <div class="ob-plan-card" data-ob-plan-lane="${esc(laneKey)}">
        <div class="ob-plan-head">
          ${logoHtml(sug.tool_key || laneKey, "source-logo")}
          <div class="source-info">
            <div class="source-name">${esc(sug.name || laneKey)}</div>
            ${sug.basis ? `<div class="source-meta">${esc(sug.basis)}</div>` : ""}
          </div>
        </div>
        <div class="ob-plan-controls">
          <label class="ob-plan-price-wrap">
            <span>$</span>
            <input class="text-input ob-plan-price-input" type="number" min="0.01" max="1000000" step="0.01"
              aria-label="${esc(sug.name || laneKey)} monthly price in USD"
              data-ob-plan-price="${esc(laneKey)}" value="${esc(draftVal)}" ${busy ? "disabled" : ""}/>
            <span class="ob-plan-cadence">/${esc(cadenceShort)}</span>
          </label>
          <div class="ob-plan-btns">
            <button class="btn-primary" type="button" data-ob-plan-confirm="${esc(laneKey)}" ${busy ? "disabled" : ""}>${busy ? "Saving…" : "Confirm plan"}</button>
            <button class="btn-ghost" type="button" data-ob-plan-dismiss="${esc(laneKey)}" ${busy ? "disabled" : ""}>Dismiss</button>
          </div>
        </div>
        <div class="ob-error ob-plan-error" data-ob-plan-err="${esc(laneKey)}" role="alert"${planErr ? "" : " hidden"}>${esc(planErr)}</div>
      </div>`;
  }).join("");
  return `
    <div class="ob-group" id="obPlansGroup">
      <div class="ob-label"><span>Confirm detected plans</span><span class="ob-count">${suggestions.length} suggested</span></div>
      <div class="ob-plan-list">${cards}</div>
    </div>`;
}

function onboardingHeroHtml(title, lede, symbol = "search") {
  return `
    <div class="ob-hero">
      <span class="ob-mark" aria-hidden="true">${icon(symbol, 20)}</span>
      <h3 class="ob-title" tabindex="-1">${esc(title)}</h3>
      ${lede ? `<p class="ob-lede">${esc(lede)}</p>` : ""}
    </div>`;
}

function onboardingMoreHtml(key, summary, body) {
  return `
    <details class="ob-more-tools" data-ob-more="${key}"${state.onboarding.open[key] ? " open" : ""}>
      <summary data-ob-more-summary="${key}"><span>${esc(summary)}</span>${OB_CHEVRON}</summary>
      ${body}
    </details>`;
}

function onboardingScanButtonHtml(primary) {
  if (!apiHas("run_setup_scan")) return "";
  const busy = state.setupScan.scanning || state.setupScan.pollTimer;
  // aria-disabled keeps the keyboard focus on the button while the check runs.
  return `<button class="${primary ? "btn-primary" : "btn-secondary"}" type="button" data-ob-scan aria-disabled="${!!busy}">${busy ? "Checking…" : "Check again"}</button>`;
}

const onboardingSampleButtonHtml = () => apiHas("open_sample_data")
  ? `<button class="btn-secondary" type="button" data-do="sample" aria-disabled="${state.onboarding.sampleBusy}">See it with sample data</button>` : "";

const onboardingApiMeta = source => /_admin$/.test(source) ? "Usage and cost" : "Balance";

function onboardingApiRowsHtml(apis) {
  const ob = state.onboarding;
  return apis.map(a => {
    const src = esc(a.source);
    const open = ob.expanded === a.source;
    const draft = ob.draft.source === a.source ? ob.draft.value : "";
    if (a.connected) {
      return `
        <div class="ob-item">
          <div class="ob-row">
            ${logoHtml(a.brand || a.source, "source-logo")}
            <div class="source-info">
              <div class="source-name">${esc(a.name || a.source)}</div>
              <div class="source-meta">${onboardingApiMeta(a.source)}</div>
            </div>
            <span class="state-badge ok">Connected</span>
          </div>
        </div>`;
    }
    return `
      <div class="ob-item ${open ? "open" : ""}">
        <button class="ob-row" type="button" data-ob-toggle="${src}" aria-expanded="${open}" aria-controls="obPanel_${src}">
          ${logoHtml(a.brand || a.source, "source-logo")}
          <div class="source-info">
            <div class="source-name">${esc(a.name || a.source)}</div>
            <div class="source-meta">${onboardingApiMeta(a.source)}</div>
          </div>
          <span class="ob-cta">${open ? "Cancel" : "Add key"}</span>
          ${OB_CHEVRON}
        </button>
        <form class="ob-panel" id="obPanel_${src}" data-ob-form="${src}" autocomplete="off" novalidate ${open ? "" : "hidden"}>
          <div class="ob-help" id="obHelp_${src}">${esc(a.credentialHelp || "Paste an API or management key")}</div>
          <input class="text-input ob-key" id="obKey_${src}" type="password" autocomplete="new-password" spellcheck="false"
            aria-label="${esc(a.name || a.source)} API key" aria-describedby="obHelp_${src}" placeholder="Paste API key" value="${esc(draft)}"/>
          ${open && ob.error ? `<div class="ob-error" role="alert">${esc(ob.error)}</div>` : ""}
          <div class="ob-actions">
            <button class="btn-primary" type="submit" data-ob-connect="${src}" ${ob.busy ? "disabled" : ""}>${ob.busy ? "Testing…" : "Test &amp; connect"}</button>
          </div>
        </form>
      </div>`;
  }).join("");
}

/* The optional parts, folded away: other tools, API accounts, more computers. */
function onboardingExtrasHtml(scan) {
  const { data } = state.onboarding;
  const apis = Array.isArray(data.apiSources) ? data.apiSources : [];
  const others = (Array.isArray(data.tools) ? data.tools : []).filter(t => !t.detected && !t.active);
  const directory = directoryHtml("setup", data.directory);
  const hub = data.hubConnected
    ? `This PC is connected to your sync server. <button class="ob-link" type="button" data-ob-hub>Manage</button>`
    : `Using myBurnRate on another computer? <button class="ob-link" type="button" data-ob-hub>Connect this one</button>`;
  return `
    <div class="ob-extras">
      ${apis.length ? onboardingMoreHtml("api", "Add an API account", `<div class="ob-list">${onboardingApiRowsHtml(apis)}</div>`) : ""}
      ${scan && scan.ok ? onboardingMoreHtml("sync", data.hubConnected ? "Your other computers" : "Use more than one computer",
        `<div class="h11-ob-account h5-ob-account">${h5HubAccountHtml("onboarding")}</div>`) : ""}
      ${others.length ? onboardingMoreHtml("tools", onboardingFoundTools().length ? "Other tools it can read" : "Tools it can read",
        directory ? `<p class="ob-help">A tool is added to Your tools by itself once you have used it on this PC.</p>${directory}`
          : `<p class="ob-help">${esc(new Intl.ListFormat("en").format(others.map(t => t.name || t.source)))}. A tool shows up here by itself once you have used it on this PC.</p>`) : ""}
    </div>
    ${scan && scan.ok ? "" : `<div class="ob-foot">${hub}</div>`}`;
}

function onboardingEmptyHtml(scan) {
  const ss = state.setupScan;
  const { checkedAt } = state.onboarding;
  const at = checkedAt && new Date(checkedAt).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const busy = ss.scanning || ss.pollTimer;
  const status = ss.error || (busy ? "Checking this PC…" : at ? `Checked at ${at}. Nothing found yet.` : "");
  return `
    <div class="ob is-centered" data-ob-view="empty">
      ${onboardingHeroHtml("No supported AI tool found on this PC",
        "myBurnRate reads usage from Claude Code, Codex, OpenCode, Grok Build and others. Install one and use it once, then check again.")}
      <div class="ob-choices">
        ${onboardingScanButtonHtml(true)}
        <button class="btn-secondary" type="button" data-ob-folder>Choose a folder</button>
        ${onboardingSampleButtonHtml()}
      </div>
      ${status ? `<div class="h11-status-line ${ss.error ? "err" : ""}" id="obScanStatus">${esc(status)}</div>` : ""}
      ${onboardingUnanswered(scan).length ? onboardingQuestionHtml(scan) : ""}
      ${onboardingExtrasHtml(scan)}
    </div>`;
}

function onboardingFailedHtml() {
  const { loadError, loadCode } = state.onboarding;
  const restart = loadCode === "APP-901" && apiHas("restart_service");
  return `
    <div class="ob is-centered" data-ob-view="failed">
      ${onboardingHeroHtml("Could not check your tools", "", "info")}
      <p class="ob-error" role="alert">${esc(loadError)}</p>
      <div class="ob-choices">
        ${restart ? '<button class="btn-primary" type="button" data-recovery-action="restart_service">Restart service</button>' : ""}
        <button class="${restart ? "btn-secondary" : "btn-primary"}" type="button" data-ob-retry>Try again</button>
        ${logsButtonHtml()}
      </div>
    </div>`;
}

/* The checks that use another tool's sign-in or command. Only those of a tool that is here. */
const onboardingConsent = scan => scan?.ok ? h11VisibleConsent(scan).filter(item => item.found) : [];
/* A new installation asks before it uses one of them. These have no answer yet. */
const onboardingUnanswered = scan => onboardingConsent(scan).filter(item => item.waiting);

function onboardingQuestionHtml(scan) {
  const all = onboardingConsent(scan);
  const open = onboardingUnanswered(scan).length;
  const some = open < all.length;
  const [yes, no] = open === 1 ? (some ? ["Turn the other one on", "Keep it off"] : ["Turn it on", "Keep it off"])
    : some ? [`Turn on the other ${open}`, "Keep them off"] : [`Turn on all ${open}`, "Keep them off"];
  return `
    <section class="ob-ask" aria-labelledby="obAskTitle">
      <h4 class="ob-ask-title" id="obAskTitle">Show how much is left of ${all.length === 1 ? "this plan" : "these plans"} too?</h4>
      <p class="ob-note">For this, myBurnRate uses a sign-in or command that another tool already has on this PC, and asks the plan\u2019s provider. ${some
        ? "What is off stays unused."
        : "It has not done that yet."} You can change this at any time in Settings \u2192 Sources.</p>
      <div class="ob-ask-answers">
        <button class="btn-secondary" type="button" data-ob-answer="on">${yes}</button>
        <button class="btn-secondary" type="button" data-ob-answer="off">${no}</button>
      </div>
      ${all.map(info => h11ConsentSwitchHtml({ ...info, waiting: false }, "ob")).join("")}
    </section>`;
}

async function answerOnboardingQuestion(enabled) {
  const keys = onboardingUnanswered(onboardingScan()).map(item => item.key);
  if (!keys.length || !apiHas("set_setup_consents")) return;
  const saved = await h11SaveConsent(keys, enabled);
  announce(!saved ? state.setupScan.error
    : enabled ? "Turned on. The first readings take a moment." : "Kept off. You can turn them on later in Settings, Sources.");
}

/* Usage can be in before setup is on screen: files are quick to read. Setup that is not done and still
   has its question comes first all the same, so the question is not lost behind Overview. */
async function askBeforeOverview() {
  const ob = state.onboarding;
  await loadOnboarding();
  if (!ob.data || !onboardingScan()?.ok) return;
  state.setupOpen = false;
  if (ob.data.setupCompleted !== false || !onboardingUnanswered(onboardingScan()).length) return;
  ob.pinned = true;
  if (state.report) renderReport(state.report);
}

/* What Setup says under its title. "Nothing else to set up" only when every tool is being read. */
function onboardingReadingText(tools, scan) {
  const read = tools.filter(t => t.active && !["failed", "stalled", "store_gone"].includes(scan?.sourceDetails?.[t.source]?.state)).length;
  if (read === tools.length) return `myBurnRate reads ${read === 1 ? "its" : "their"} usage from files on this PC. ${onboardingUnanswered(scan).length
    ? "There is one question below." : "There is nothing else to set up."}`;
  if (!read) return `myBurnRate is not reading ${tools.length === 1 ? "it" : "them"} yet. See below what to do.`;
  const left = tools.length - read;
  return `myBurnRate reads usage from files on this PC. ${left} of these tools ${left === 1 ? "is" : "are"} not being read yet. See below what to do.`;
}

function onboardingHtml() {
  const ob = state.onboarding;
  const view = onboardingView();
  if (view === "loading") {
    return `<div class="ob is-centered">${onboardingHeroHtml("Looking for your AI tools", "")}<div class="ob-loading" role="status">Checking this PC…</div></div>`;
  }
  if (view === "failed") return ob.loadError ? onboardingFailedHtml() : onboardingFallbackHtml();
  const scan = onboardingScan();
  if (view === "empty") return onboardingEmptyHtml(scan);

  const ss = state.setupScan;
  const tools = onboardingFoundTools();
  const connectAllCount = tools.reduce(
    (sum, t) => sum + (t.canConnect ? 1 : 0) + (t.manualOnly ? 0 : eligibleDetectedProfilesFor(t).length),
    0
  );
  const connectAll = connectAllCount > 1 && apiHas("connect_all_detected")
    ? `<button class="btn-secondary" id="obConnectAllBtn" type="button" data-ob-connect-all ${ob.connectAllBusy || ob.connectingSource ? "disabled" : ""}>${ob.connectAllBusy ? "Connecting…" : `Connect all (${connectAllCount})`}</button>`
    : "";
  const consent = onboardingConsent(scan);
  const status = ss.error || ss.progressText || "";
  const note = onboardingUsageNote(tools, scan);
  const found = tools.length
    ? `
      <div class="ob-group">
        <div class="ob-label">
          <span>Your tools</span>
          <div class="ob-row-right">${connectAll}${onboardingScanButtonHtml(false)}</div>
        </div>
        ${status ? `<div class="h11-status-line ${ss.error ? "err" : ""}" id="obScanStatus">${esc(status)}</div>` : ""}
        <div class="ob-list">${tools.map(onboardingToolRowHtml).join("")}</div>
      </div>`
    : status ? `<div class="h11-status-line ${ss.error ? "err" : ""}" id="obScanStatus">${esc(status)}</div>` : "";
  const asks = view === "setup" && onboardingUnanswered(scan).length > 0;
  const consentHtml = asks ? onboardingQuestionHtml(scan) : consent.length
    ? `<div class="ob-group"><div class="ob-label"><span tabindex="-1" data-ob-consent>Read limits with a saved sign-in</span></div>${consent.map(info => h11ConsentSwitchHtml(info, "ob")).join("")}</div>`
    : "";

  if (view === "waiting") {
    const connect = tools.length && !tools.some(t => t.active);
    return `
      <div class="ob" data-ob-view="waiting">
        ${onboardingHeroHtml(connect ? "No tool is connected yet" : "You\u2019re all set", note, connect ? "search" : "check")}
        ${found}
        ${onboardingSampleButtonHtml() ? `<div class="ob-choices">${onboardingSampleButtonHtml()}</div>` : ""}
        ${consentHtml}
        ${onboardingPlanCardsHtml(scan)}
        ${onboardingExtrasHtml(scan)}
      </div>`;
  }
  const count = tools.length;
  return `
    <div class="ob" data-ob-view="setup">
      ${onboardingHeroHtml(
        count ? `${count} AI ${count === 1 ? "tool" : "tools"} found on this PC` : "Your account is connected",
        count ? onboardingReadingText(tools, scan) : "",
        "check"
      )}
      ${found}
      ${consentHtml}
      ${apiHas("complete_onboarding") ? `
        <div class="ob-done">
          <p class="ob-note" id="obDoneNote">${esc([reportHasTools() ? "Your usage is in. Select Done to see it." : note,
            asks ? "What you have not turned on above stays off." : ""].filter(Boolean).join(" "))}</p>
          <button class="btn-primary" type="button" data-ob-complete aria-describedby="obDoneNote" aria-disabled="${!!ss.completeBusy}">${ss.completeBusy ? "Saving…" : "Done"}</button>
        </div>` : ""}
      ${onboardingPlanCardsHtml(scan)}
      ${onboardingExtrasHtml(scan)}
    </div>`;
}

function rebuildOnboarding(opts = {}) {
  const ob = state.onboarding;
  const list = document.getElementById("providerList");
  if (!list) return;
  const force = !!(opts && opts.force);
  if (!force && onboardingFormInputFocused()) {
    ob.pendingRebuild = true;
    return;
  }
  ob.pendingRebuild = false;
  const active = document.activeElement;
  let refocus = null;
  let activeSelStart = null;
  let activeSelEnd = null;
  if (list.contains(active)) {
    if (active.dataset.obToggle) refocus = `[data-ob-toggle="${CSS.escape(active.dataset.obToggle)}"]`;
    else if (active.dataset.obConnect) refocus = `[data-ob-connect="${CSS.escape(active.dataset.obConnect)}"]`;
    else if (active.dataset.obConnectSource) refocus = `[data-ob-connect-source="${CSS.escape(active.dataset.obConnectSource)}"]`;
    else if (active.dataset.obConnectAll !== undefined) refocus = "[data-ob-connect-all]";
    else if (active.dataset.obMoreSummary) refocus = `[data-ob-more-summary="${active.dataset.obMoreSummary}"]`;
    else if (active.dataset.obPlanPrice) refocus = `[data-ob-plan-price="${CSS.escape(active.dataset.obPlanPrice)}"]`;
    else if (active.dataset.obPlanConfirm) refocus = `[data-ob-plan-confirm="${CSS.escape(active.dataset.obPlanConfirm)}"]`;
    else if (active.dataset.obPlanDismiss) refocus = `[data-ob-plan-dismiss="${CSS.escape(active.dataset.obPlanDismiss)}"]`;
    else if (active.dataset.consentKey) refocus = `[data-consent-key="${CSS.escape(active.dataset.consentKey)}"]`;
    else if (active.dataset.obAnswer) refocus = `[data-ob-answer="${active.dataset.obAnswer}"], [data-ob-consent]`;
    else if (active.dataset.obConsent !== undefined) refocus = "[data-ob-consent], [data-ob-answer]";
    else if (active.dataset.obScan !== undefined) refocus = "[data-ob-scan]";
    else if (active.dataset.obComplete !== undefined) refocus = "[data-ob-complete]";
    else if (active.dataset.obRetry !== undefined) refocus = "[data-ob-retry]";
    else if (active.dataset.obFolder !== undefined) refocus = "[data-ob-folder]";
    else if (active.dataset.do) refocus = `[data-do="${CSS.escape(active.dataset.do)}"]`;
    else if (active.dataset.obHub !== undefined) refocus = "[data-ob-hub]";
    else if (active.id) refocus = "#" + CSS.escape(active.id);
    try {
      if (typeof active.selectionStart === "number" && typeof active.selectionEnd === "number") {
        activeSelStart = active.selectionStart;
        activeSelEnd = active.selectionEnd;
      }
    } catch (err) {}
  }
  const clearAccountInputs = !!(opts && opts.clearAccountInputs);
  const savedAccountInputs = new Map();
  if (!clearAccountInputs) {
    for (const id of OB_UNDRAFTED_INPUT_IDS) {
      const el = list.querySelector("#" + CSS.escape(id));
      if (!el) continue;
      const type = String(el.type || "").toLowerCase();
      if (type === "checkbox" || type === "radio") {
        if (el.dataset.obDirty === "1" || el.checked !== !!el.defaultChecked) {
          savedAccountInputs.set(id, {
            isCheck: true,
            checked: !!el.checked,
            dirty: el.dataset.obDirty === "1" || el.checked !== !!el.defaultChecked,
          });
        }
      } else {
        const val = String(el.value || "");
        if (el.dataset.obDirty === "1" || val !== String(el.defaultValue || "")) {
          savedAccountInputs.set(id, {
            isCheck: false,
            value: val,
            dirty: el.dataset.obDirty === "1" || val.trim() !== "",
          });
        }
      }
    }
  }
  const typing = list.querySelector(".ob-key");
  if (typing && ob.expanded && typing.id === "obKey_" + ob.expanded) ob.draft = { source: ob.expanded, value: typing.value };
  if (ob.status !== "ready" && ob.status !== "failed" && !ob.data && !ob.fetching && list.querySelector(".h5-ob-account")) {
    return;
  }
  // Someone who is setting up keeps this screen, also when their first usage arrives meanwhile.
  if (ob.data && ob.data.setupCompleted === false && !ob.seenUsage && onboardingView() === "setup") {
    ob.pinned = true;
    state.setupOpen = false;
  }
  const hadFocus = list.contains(active);
  list.innerHTML = onboardingHtml();
  if (savedAccountInputs.size > 0) {
    for (const [id, snap] of savedAccountInputs.entries()) {
      const nextEl = list.querySelector("#" + CSS.escape(id));
      if (!nextEl) continue;
      if (snap.isCheck) {
        nextEl.checked = snap.checked;
      } else {
        nextEl.value = snap.value;
      }
      if (snap.dirty) nextEl.dataset.obDirty = "1";
    }
  }
  ob.renderedSig = ob.sig;
  ob.renderedStatus = ob.status;
  ob.renderedUsage = reportHasTools();
  const obAcct = list.querySelector(".h5-ob-account");
  if (obAcct) h5SyncSegThumbs(obAcct, false);
  list.querySelectorAll("[data-ob-more]").forEach(more => {
    more.addEventListener("toggle", () => {
      ob.open[more.dataset.obMore] = more.open;
      if (more.open && more.dataset.obMore === "sync") h5SyncSegThumbs(more, false);
    });
  });
  if (hadFocus) {
    const el = (refocus && list.querySelector(refocus)) || list.querySelector(".ob-title");
    if (el && !el.disabled) {
      el.focus();
      if (el.classList.contains("ob-key")) {
        el.setSelectionRange(el.value.length, el.value.length);
      } else if (activeSelStart !== null && activeSelEnd !== null) {
        try { el.setSelectionRange(activeSelStart, activeSelEnd); } catch (err) {}
      }
    }
  }
}

async function retryOnboarding() {
  if (state.onboarding.fetching) return;
  const pending = loadOnboarding({ force: true });
  rebuildOnboarding({ force: true });
  await pending;
  rebuildOnboarding({ force: true });
  announce(state.onboarding.loadError || "Your tools were checked.");
}

/* The app's own sample data, in a second window. This window and its database stay as they are. */
async function openSampleData() {
  const ob = state.onboarding;
  if (ob.sampleBusy || !apiHas("open_sample_data")) return;
  ob.sampleBusy = true;
  showToast("Opening a window with sample data…");
  let res = null;
  try { res = await window.pywebview.api.open_sample_data(); } catch (err) { res = null; }
  ob.sampleBusy = false;
  const said = !res?.ok ? res?.error || "Could not open the sample data window. Try again."
    : res.alreadyOpen ? "The sample data window is already open." : "Sample data opened in its own window.";
  showToast(said);
  announce(said);
}

const logsButtonHtml = () => apiHas("open_logs_folder")
  ? '<button class="btn-secondary recovery-btn" type="button" data-do="logs">Open logs folder</button>' : "";

async function openLogsFolder() {
  let res = null;
  try { res = await window.pywebview.api.open_logs_folder(); } catch (err) { res = null; }
  if (!res?.ok) showToast(res?.error || "Could not open the logs folder.");
}

function toggleOnboardingSource(source) {
  const ob = state.onboarding;
  ob.expanded = ob.expanded === source ? null : source;
  ob.open.api = true;
  ob.error = "";
  ob.draft = { source: "", value: "" };
  rebuildOnboarding({ force: true });
  if (ob.expanded) document.getElementById("obKey_" + ob.expanded)?.focus();
  else focusOnboardingToggle(source);
}

function focusOnboardingToggle(source) {
  document.querySelector(`#providerList [data-ob-toggle="${CSS.escape(source)}"]`)?.focus();
}

async function connectOnboardingSource(source) {
  const ob = state.onboarding;
  if (ob.busy || !ob.data) return;
  const input = document.getElementById("obKey_" + source);
  const key = input ? input.value.trim() : "";
  const entry = (ob.data.apiSources || []).find(a => a.source === source) || {};
  if (!key) {
    ob.error = "Paste your key first.";
    rebuildOnboarding({ force: true });
    document.getElementById("obKey_" + source)?.focus();
    return;
  }
  ob.busy = true;
  ob.error = "";
  ob.draft = { source, value: key };
  rebuildOnboarding({ force: true });
  let res = null;
  try {
    res = await window.pywebview.api.connect_source(source, true, key, entry.revision ?? 0);
  } catch (err) {
    res = { ok: false, error: "The background service did not answer. Try again in a few seconds." };
  }
  ob.busy = false;
  if (res && res.ok) {
    ob.expanded = null;
    ob.error = "";
    ob.draft = { source: "", value: "" };
    ob.status = "idle";
    showToast(`${entry.name || "Source"} connected`);
    announce(`${entry.name || "Source"} connected`);
    await loadUsage(true);
    if (setupShown()) {
      if (ob.fetching || ob.status !== "ready") await loadOnboarding();
      if (setupShown() && (ob.status === "ready" || ob.status === "failed")) {
        rebuildOnboarding({ force: true });
      }
    }
  } else {
    ob.error = (res && res.error) || "That key was not accepted.";
    rebuildOnboarding({ force: true });
    const field = document.getElementById("obKey_" + source);
    if (field) field.focus();
  }
}

async function connectAllDetectedTools() {
  const ob = state.onboarding;
  if (ob.connectAllBusy || ob.connectingSource || !apiHas("connect_all_detected")) return;
  ob.connectAllBusy = true;
  rebuildOnboarding({ force: true });
  let res = null;
  try {
    try {
      res = await window.pywebview.api.connect_all_detected();
    } catch (err) {
      res = { ok: false, error: "Could not connect detected tools." };
    }
    if (res && res.ok) {
      const connected = Array.isArray(res.connected) ? res.connected : [];
      const failed = Array.isArray(res.failed) ? res.failed : [];
      let msg = "";
      if (connected.length > 0 && failed.length > 0) {
        msg = `Connected ${connected.length} ${connected.length === 1 ? "tool" : "tools"}; ${failed.length} failed`;
      } else if (connected.length > 0) {
        msg = `Connected ${connected.length} detected ${connected.length === 1 ? "tool" : "tools"}`;
      } else if (failed.length > 0) {
        msg = `Could not connect ${failed.length} ${failed.length === 1 ? "tool" : "tools"}`;
      } else {
        msg = "All detected tools are already connected";
      }
      showToast(msg);
      announce(msg);
      ob.status = "idle";
      await loadOnboarding();
      if (connected.length > 0) await loadUsage(true);
    } else {
      const firstFailedErr = res && Array.isArray(res.failed) && res.failed[0] && res.failed[0].error;
      showToast((res && res.error) || firstFailedErr || "Could not connect detected tools");
    }
  } finally {
    ob.connectAllBusy = false;
    if (setupShown() && (ob.status === "ready" || ob.status === "failed")) {
      rebuildOnboarding({ force: true });
    }
  }
}

async function connectDetectedLocalTool(source) {
  const ob = state.onboarding;
  if (!source || ob.connectAllBusy || ob.connectingSource) return;
  const entry = ((ob.data && ob.data.tools) || []).find(t => t.source === source) || {};
  const eligibleProfiles = eligibleDetectedProfilesFor(entry);
  const useProfiles = !entry.canConnect && !entry.manualOnly && eligibleProfiles.length > 0;
  if (useProfiles) {
    if (!apiHas("add_profile")) return;
  } else if (!entry.canConnect || !apiHas("connect_source")) {
    return;
  }
  ob.connectingSource = source;
  rebuildOnboarding({ force: true });
  try {
    if (useProfiles) {
      let addedCount = 0;
      let failedCount = 0;
      let firstErr = "";
      for (const prof of eligibleProfiles) {
        const candId = String(prof.candidateId || "").trim();
        const candFolder = String(prof.folder || prof.location || "").trim();
        const candName = String(prof.name || "").trim();
        let pres = null;
        try {
          pres = await window.pywebview.api.add_profile(source, candId, candFolder, candName);
        } catch (err) {
          pres = { ok: false, error: "Could not add profile." };
        }
        if (pres && pres.ok) {
          addedCount += 1;
        } else {
          failedCount += 1;
          if (!firstErr) firstErr = (pres && pres.error) || "Could not add profile.";
        }
      }
      if (addedCount > 0) {
        const label = entry.name || source;
        const msg = failedCount > 0
          ? `Connected ${addedCount} ${label} ${addedCount === 1 ? "profile" : "profiles"}; ${failedCount} failed`
          : (addedCount === 1 ? `${label} connected` : `Connected ${addedCount} ${label} profiles`);
        showToast(msg);
        announce(msg);
        ob.status = "idle";
        await loadOnboarding();
        await loadUsage(true);
      } else {
        showToast(firstErr || "Could not connect tool");
      }
      return;
    }
    let res = null;
    try {
      res = await window.pywebview.api.connect_source(
        source,
        false,
        entry.location || "",
        Number(entry.revision || 0),
        "default"
      );
    } catch (err) {
      res = { ok: false, error: "Could not connect tool." };
    }
    if (res && res.ok) {
      const msg = `${entry.name || source} connected`;
      showToast(msg);
      announce(msg);
      ob.status = "idle";
      await loadOnboarding();
      await loadUsage(true);
    } else {
      showToast((res && res.error) || "Could not connect tool");
    }
  } finally {
    ob.connectingSource = "";
    if (setupShown() && (ob.status === "ready" || ob.status === "failed")) {
      rebuildOnboarding({ force: true });
    }
  }
}

async function confirmOnboardingPlan(laneKey) {
  const ob = state.onboarding;
  if (!laneKey || ob.planBusyKey) return;
  if (!apiHas("confirm_suggested_plan")) {
    showToast("Plan saving unavailable");
    return;
  }
  const scan = (ob.data && ob.data.scan) || state.setupScan.data;
  const suggestions = (scan && scan.plans && Array.isArray(scan.plans.suggestions)) ? scan.plans.suggestions : [];
  const sug = suggestions.find(item => item && String(item.lane || item.tool_key || "") === laneKey);
  if (!sug) return;
  const input = document.querySelector(`#providerList [data-ob-plan-price="${CSS.escape(laneKey)}"]`);
  const errEl = document.querySelector(`#providerList [data-ob-plan-err="${CSS.escape(laneKey)}"]`);
  const check = validatePlanPriceInput(input, Object.hasOwn(ob.planDrafts, laneKey) ? ob.planDrafts[laneKey] : "");
  if (!check.ok) {
    ob.planErrors[laneKey] = check.error;
    if (errEl) {
      errEl.textContent = check.error;
      errEl.hidden = false;
    }
    showToast(check.error);
    if (input) input.focus();
    return;
  }
  delete ob.planErrors[laneKey];
  if (errEl) {
    errEl.textContent = "";
    errEl.hidden = true;
  }
  ob.planBusyKey = laneKey;
  rebuildOnboarding({ force: true });
  let res = null;
  try {
    try {
      res = await window.pywebview.api.confirm_suggested_plan(Object.assign({}, sug, { amount_usd: check.value }));
    } catch (err) {
      res = { ok: false, error: "Could not save plan." };
    }
    if (res && res.ok) {
      delete ob.planDrafts[laneKey];
      showToast(`Added ${sug.name || "plan"}`);
      announce(`Added ${sug.name || "plan"}`);
      invalidatePlanSuggestion(sug.tool_key);
      markPlanReportPending();
      await h11RefreshSetupScan(true);
      await checkSuggestedPlan(true);
      await loadUsage(true);
    } else {
      const errMsg = (res && res.error) || "Could not save plan";
      ob.planErrors[laneKey] = errMsg;
      showToast(errMsg);
    }
  } finally {
    ob.planBusyKey = "";
    if (setupShown() && (ob.status === "ready" || ob.status === "failed")) {
      rebuildOnboarding({ force: true });
    }
  }
}

function dismissOnboardingPlan(laneKey) {
  if (!laneKey) return;
  rememberDismissedPlan(laneKey);
  delete state.onboarding.planDrafts[laneKey];
  delete state.onboarding.planErrors[laneKey];
  const qp = document.getElementById("hudQuickPlan");
  if (qp && qp.dataset.planKey === laneKey) {
    qp.hidden = true;
    qp.innerHTML = "";
    delete qp.dataset.planKey;
  }
  state.lastPlanCheckAt = 0;
  checkSuggestedPlan(true);
  rebuildOnboarding({ force: true });
}

function bindOnboarding() {
  const list = document.getElementById("providerList");
  let pointerClearTimer = null;
  const releasePointerBeforeAction = () => {
    if (pointerClearTimer !== null) {
      clearTimeout(pointerClearTimer);
      pointerClearTimer = null;
    }
    state.onboarding.pointerInAccount = false;
  };
  list.addEventListener("click", (e) => {
    const toggle = e.target.closest("[data-ob-toggle]");
    if (toggle) { releasePointerBeforeAction(); toggleOnboardingSource(toggle.dataset.obToggle); return; }
    if (e.target.closest("[data-ob-connect-all]")) { releasePointerBeforeAction(); connectAllDetectedTools(); return; }
    const quickConnect = e.target.closest("[data-ob-connect-source]");
    if (quickConnect) { releasePointerBeforeAction(); connectDetectedLocalTool(quickConnect.dataset.obConnectSource); return; }
    const planConfirm = e.target.closest("[data-ob-plan-confirm]");
    if (planConfirm) { releasePointerBeforeAction(); confirmOnboardingPlan(planConfirm.dataset.obPlanConfirm); return; }
    const planDismiss = e.target.closest("[data-ob-plan-dismiss]");
    if (planDismiss) { releasePointerBeforeAction(); dismissOnboardingPlan(planDismiss.dataset.obPlanDismiss); return; }
    if (e.target.closest("[data-ob-scan]")) { releasePointerBeforeAction(); h11RunSetupScan(); return; }
    const answer = e.target.closest("[data-ob-answer]");
    if (answer) { releasePointerBeforeAction(); answerOnboardingQuestion(answer.dataset.obAnswer === "on"); return; }
    if (e.target.closest("[data-ob-complete]")) { releasePointerBeforeAction(); h11CompleteOnboarding(); return; }
    if (e.target.closest("[data-ob-retry]")) { releasePointerBeforeAction(); retryOnboarding(); return; }
    if (e.target.closest("[data-ob-folder]")) { releasePointerBeforeAction(); openSettings("sources"); return; }
    if (e.target.closest("[data-ob-hub]")) openSettings("computers");
  });
  const markAccountFieldDirty = (target) => {
    const field = target && target.closest ? target.closest("input, textarea") : null;
    if (!field || !onboardingAccountFormContainer(field)) return;
    const type = String(field.type || "").toLowerCase();
    const dirty = (type === "checkbox" || type === "radio")
      ? field.checked !== !!field.defaultChecked
      : String(field.value || "").trim() !== "";
    if (dirty) field.dataset.obDirty = "1";
    else delete field.dataset.obDirty;
  };
  const flushPendingRebuildIfSafe = () => {
    if (!state.onboarding.pendingRebuild) return;
    if (onboardingAccountFormActive()) return;
    if (setupShown()) rebuildOnboarding();
    else state.onboarding.pendingRebuild = false;
  };
  const markPointerInOnboarding = (e) => {
    if (e && typeof e.button === "number" && e.button !== 0) return;
    const target = e && e.target;
    const onboardingMounted = !!list.querySelector(".ob, .ob-wrap, .empty-state, " + OB_ACCOUNT_CONTAINER_SEL);
    if (!onboardingMounted) return;
    if (
      onboardingAccountFormContainer(target)
      || (target && typeof target.closest === "function" && target.closest(".ob, .ob-wrap, .empty-state"))
      || (target && list.contains(target))
    ) {
      if (pointerClearTimer !== null) {
        clearTimeout(pointerClearTimer);
        pointerClearTimer = null;
      }
      state.onboarding.pointerInAccount = true;
    }
  };
  const clearPointerInOnboarding = () => {
    if (!state.onboarding.pointerInAccount) return;
    if (pointerClearTimer !== null) {
      clearTimeout(pointerClearTimer);
      pointerClearTimer = null;
    }
    pointerClearTimer = setTimeout(() => {
      pointerClearTimer = null;
      state.onboarding.pointerInAccount = false;
      flushPendingRebuildIfSafe();
    }, 0);
  };
  list.addEventListener("pointerdown", markPointerInOnboarding, true);
  list.addEventListener("mousedown", markPointerInOnboarding, true);
  window.addEventListener("pointerup", clearPointerInOnboarding, true);
  window.addEventListener("mouseup", clearPointerInOnboarding, true);
  window.addEventListener("pointercancel", clearPointerInOnboarding, true);
  window.addEventListener("contextmenu", clearPointerInOnboarding, true);
  window.addEventListener("dragend", clearPointerInOnboarding, true);
  window.addEventListener("blur", clearPointerInOnboarding);
  list.addEventListener("input", (e) => {
    markAccountFieldDirty(e.target);
    const priceInput = e.target.closest("[data-ob-plan-price]");
    if (priceInput) {
      const laneKey = priceInput.dataset.obPlanPrice;
      state.onboarding.planDrafts[laneKey] = priceInput.value;
      delete state.onboarding.planErrors[laneKey];
      const errEl = list.querySelector(`[data-ob-plan-err="${CSS.escape(laneKey)}"]`);
      if (errEl) {
        errEl.textContent = "";
        errEl.hidden = true;
      }
    }
  });
  list.addEventListener("change", (e) => {
    markAccountFieldDirty(e.target);
  });
  list.addEventListener("reset", (e) => {
    const container = onboardingAccountFormContainer(e.target);
    if (!container) return;
    container.querySelectorAll("input, textarea").forEach((el) => {
      delete el.dataset.obDirty;
    });
  });
  list.addEventListener("focusout", (e) => {
    if (!state.onboarding.pendingRebuild) return;
    if (e.relatedTarget && onboardingAccountFormContainer(e.relatedTarget)) return;
    if (state.onboarding.pointerInAccount) return;
    setTimeout(() => {
      flushPendingRebuildIfSafe();
    }, 0);
  });
  list.addEventListener("submit", (e) => {
    const form = e.target.closest("[data-ob-form]");
    if (!form) return;
    e.preventDefault();
    releasePointerBeforeAction();
    connectOnboardingSource(form.dataset.obForm);
  });
}
