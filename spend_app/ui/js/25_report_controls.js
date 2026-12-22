/* View-only controls. No bridge traffic for filtering, inspecting an amount or changing chart units. */
function reportToolName() {
  return state.h9KnownTools.find(t => t.key === state.tool)?.name ||
    state.report?.tools?.find(t => t.key === state.tool)?.name || state.tool;
}

function updateToolReset() {
  const control = document.getElementById("heroToolReset");
  const active = state.tool && state.tool !== "all";
  control.hidden = !active;
  if (!active) return;
  const name = reportToolName();
  const label = control.querySelector("span");
  if (label && label.textContent !== name) label.textContent = name;
  control.title = "Clear " + name + " filter";
  control.setAttribute("aria-label", control.title);
}

document.getElementById("heroToolReset").addEventListener("click", () => {
  setH9Tool("all");
  const picker = document.getElementById("toolFilterBtn");
  (picker.hidden ? document.getElementById("scopeBtn") : picker).focus({ preventScroll: true });
  announce("Showing all tools");
});

/* Keep the disclosure tied to the same report as the amount. In particular,
   Today's total is not the rolling 24-hour analysis or the local 7-day audit. */
function updatePriceDisclosure(partial, hasValue) {
  const button = document.getElementById("subtotalPill");
  const panel = document.getElementById("pricingExplanation");
  const scope = h9ScopeKey();
  if (!partial || panel.dataset.scope !== scope) closePriceDisclosure(false);
  button.hidden = !partial;
  button.style.display = partial ? "" : "none";
  if (!partial) return;
  const label = button.querySelector("span");
  const text = hasValue ? "Subtotal" : "Why unpriced?";
  if (label && label.textContent !== text) label.textContent = text;
  button.title = hasValue ? "Why is this a subtotal?" : "Why is there no price?";
  if (!panel.hidden) paintPriceDisclosure();
}

function closePriceDisclosure(restore) {
  const panel = document.getElementById("pricingExplanation");
  if (panel.hidden) return;
  const button = document.getElementById("subtotalPill");
  panel.hidden = true;
  button.setAttribute("aria-expanded", "false");
  if (restore) button.focus({ preventScroll: true });
}

function paintPriceDisclosure() {
  const summary = filteredHeroSummary();
  const report = state.report;
  if (!report) return;
  const totals = summary?.totals;
  const selected = state.tool !== "all" || isMoreWindowActive();
  if (selected && !totals) return;
  const rows = [];
  let events = null;
  let tokens = null;
  if (totals) {
    tokens = h9Finite(totals.unpricedTokens);
    const gaps = Array.isArray(totals.unpricedModels) ? totals.unpricedModels : [];
    if (gaps.length && gaps.every(m => h9Finite(m?.records) != null)) {
      events = gaps.reduce((n, m) => n + Number(m.records), 0);
    }
    for (const model of gaps) {
      const name = model?.name || model?.modelKey || (typeof model === "string" ? model : "");
      if (name) rows.push([name, h9Finite(model?.records)]);
    }
  } else {
    events = h9Finite(report.total?.unpricedEvents);
    // A partially priced model's complete token count would overstate the gap.
    let measured = 0, counted = 0, allKnown = true;
    for (const tool of report.tools || []) {
      if (tool.organization) continue;
      for (const m of tool.models || []) {
        const n = h9Finite(m.unpricedEvents);
        if (!n && m.complete !== false) continue;
        const name = m.name || m.key || "Unknown model";
        rows.push([[name, tool.name || tool.key].filter(Boolean).join(" · "), n]);
        if (!n || m.pricedEvents !== 0 || n !== m.events || h9Finite(m.tokens) == null) allKnown = false;
        measured += Number(m.tokens || 0);
        counted += n || 0;
      }
    }
    if (allKnown && counted > 0 && counted === events) tokens = measured;
    else if (report.total?.pricedEvents === 0) tokens = h9Finite(report.total.tokens);
  }
  // A filtered summary may lack the flag. Never borrow it from a different window.
  const telemetry = (totals || report.total)?.telemetryComplete;
  const incomplete = telemetry === false;
  const missing = [events > 0 ? h9Num(events) + (events === 1 ? " event" : " events") : "",
    tokens > 0 ? fmtTokens(tokens) + " tokens" : ""].filter(Boolean);
  const inWindow = document.getElementById("heroTitle").textContent;
  const scope = [inWindow, document.getElementById("scopeLabel").textContent,
    state.tool !== "all" ? reportToolName() : ""].filter(Boolean);
  document.getElementById("pricingScope").textContent = scope.join(" · ");
  document.getElementById("pricingReason").textContent = missing.length ?
    missing.join(" · ") + (incomplete ? " without a value" : " without a price") :
    (incomplete ? "Incomplete token counts" : "Some usage has no price");
  const list = document.getElementById("pricingGaps");
  list.hidden = !rows.length;
  const markup = rows.map(([name,n]) => `<li><span>${esc(name)}</span>${n > 0 ? `<b>${h9Num(n)} ${n === 1 ? "event" : "events"}</b>` : ""}</li>`).join("");
  if (list._markup !== markup) {
    list.innerHTML = markup;
    list._markup = markup;
  }
  const refresh = document.getElementById("heroRefreshPricing");
  refresh.hidden = !apiHas("refresh_pricing") || !!state.demo;
  document.getElementById("reviewCoverage").hidden = !apiHas("get_usage_coverage") || !!state.demo;
  document.getElementById("pricingHelp").textContent =
    incomplete ?
    "Some token counts are incomplete. Measured tokens are included, but the subtotal leaves out usage we can’t value. Refreshing rates can’t restore missing counts." :
    (telemetry === true ?
      "Measured tokens are included. The subtotal only includes usage with a known price." :
      "Measured tokens are included. A rate or part of the token breakdown may be missing.") +
    (refresh.hidden ? "" : " Refresh pricing downloads the latest rates and applies them to all history.");
}

document.getElementById("subtotalPill").addEventListener("click", e => {
  const panel = document.getElementById("pricingExplanation");
  if (!panel.hidden) return closePriceDisclosure(true);
  endScrub();
  panel.dataset.scope = h9ScopeKey();
  paintPriceDisclosure();
  panel.hidden = false;
  e.currentTarget.setAttribute("aria-expanded", "true");
});
document.getElementById("reviewCoverage").addEventListener("click", () => openDiagnostics({ coverage: true }));

/* Match the roles in the tool and chart controls with one tab stop and native activation. */
function bindRadioKeys(group) {
  group.addEventListener("keydown", e => {
    const choices = Array.from(group.querySelectorAll('[role="radio"]'));
    const at = choices.indexOf(e.target);
    if (at === -1 || e.altKey || e.ctrlKey || e.metaKey) return;
    const n = choices.length;
    const next = { ArrowDown: (at + 1) % n, ArrowRight: (at + 1) % n,
      ArrowUp: (at + n - 1) % n, ArrowLeft: (at + n - 1) % n, Home: 0, End: n - 1 }[e.key];
    if (next == null) return;
    e.preventDefault();
    choices[next].click();
    group.querySelector('[role="radio"][aria-checked="true"]')?.focus({ preventScroll: true });
  });
}
bindRadioKeys(document.getElementById("h9ToolBar"));
bindRadioKeys(document.getElementById("h9ChartMode"));

/* The longer analysis also loads quietly for the tool list. Say so only where its numbers show. */
function analysisShows() {
  if (h9ActiveTab() === "plans" && !viewShown("spend")) return h9NeedsSummary();
  return state.tool !== "all" || isMoreWindowActive() || (viewShown("spend") && state.breakdown === "details");
}

function showAnalysisNotice(status = "") {
  const notice = document.getElementById("analysisNotice");
  const retry = document.getElementById("retryAnalysis");
  const loading = status === "Loading";
  if (!analysisShows()) status = "";
  notice.hidden = !status;
  notice.dataset.loading = String(loading);
  retry.hidden = loading || !status;
  document.getElementById("analysisMessage").textContent = loading
    ? !status ? "" : "Loading " + (viewShown("spend") ? "usage breakdown" : "plans") + "…"
    : status;
}

function showAnalysisFailure(scope, showErrors, detail) {
  if (!h9NeedsSummary() || state.diagnosticsOpen || state.h9View === "detail") return;
  const available = state.h9SummaryScope === scope && state.h9Summary;
  showAnalysisNotice(available
    ? "Couldn’t update this breakdown. Showing the last reading."
    : "Couldn’t load this breakdown.");
  state.h9Deferred = true;
  if (showErrors && detail && analysisShows()) showToast(detail);
}

document.getElementById("retryAnalysis").addEventListener("click", () => {
  const next = document.querySelector("#viewNavBar [aria-current]");
  next?.focus({ preventScroll: true });
  showAnalysisNotice("Loading");
  loadH9Analytics(true);
});

/* Each main view has its own place. Re-selecting the tab jumps to its top.
   Changing the report invalidates an old scroll position. */
const reportPositions = new Map();
function switchReportView(view) {
  const root = document.getElementById("scrollBody");
  const old = h9ActiveTab();
  const inDetail = state.h9View === "detail";
  if (inDetail) closeH9Detail(false);
  const single = panes.count === 1;
  const scope = h9ScopeKey();
  if (single) reportPositions.set(old, { scope, top: root.scrollTop });
  const saved = reportPositions.get(view);
  const beside = !single && viewShown(view);
  setActiveViewTab(view);
  if (state.report && viewShown("spend")) renderChart();
  if (single) h9JumpScroll(root, saved?.scope === scope && (old !== view || inDetail) ? saved.top : 0);
  else if (beside) pointOut(view);
  if (view === "limits" && !h9NeedsSummary()) showAnalysisNotice();
}
