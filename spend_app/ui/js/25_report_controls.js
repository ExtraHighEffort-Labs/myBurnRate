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
