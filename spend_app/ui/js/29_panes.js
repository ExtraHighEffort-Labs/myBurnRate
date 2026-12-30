/* ---------- One, two or three views side by side, by window width ---------- */
const VIEWS = ["limits", "spend", "plans"];
const VIEW_NAMES = { limits: "Overview", spend: "Spend", plans: "Plans" };
const VIEW_ICONS = { limits: "diagnostics", spend: "usage", plans: "plans" };
const panes = { count: 1, focus: false, partner: "spend" };
const paneOf = view => document.querySelector(`#workspace > [data-pane="${view}"]`);

function paneCount() {
  const width = window.innerWidth;
  return panes.focus ? 1 : width >= 1110 ? 3 : width >= 686 ? 2 : 1;
}

function shownViews() {
  const active = h9ActiveTab();
  if (panes.count === 3) return VIEWS;
  if (panes.count === 1) return [active];
  return [active, active === "limits" ? panes.partner : "limits"];
}

/* On screen now, beside the active view or as it. */
const viewShown = view => shownViews().includes(view);

/* One view scrolls the page. Side by side, each scrolls itself. */
const scrollRoot = view => panes.count === 1 ? document.getElementById("scrollBody") : paneOf(view);

function keepScroll() {
  const roots = [document.getElementById("scrollBody"), ...VIEWS.map(paneOf)].map(el => [el, el.scrollTop]);
  return () => roots.forEach(([el, top]) => { if (el.scrollTop !== top) h9JumpScroll(el, top); });
}

/* Returns true when a different set of views is on screen. */
function layoutPanes() {
  const shell = document.getElementById("appShell");
  const workspace = document.getElementById("workspace");
  const before = VIEWS.filter(view => !paneOf(view).hidden).join();
  const active = h9ActiveTab();
  panes.count = paneCount();
  if (active !== "limits") panes.partner = active;
  shell.dataset.panes = String(panes.count);
  const shown = shownViews();
  const tops = new Map(VIEWS.map(view => [view, paneOf(view).scrollTop]));
  [...shown, ...VIEWS.filter(view => !shown.includes(view))].forEach((view, i) => {
    const pane = paneOf(view);
    pane.hidden = !shown.includes(view);
    pane.classList.toggle("is-first", i === 0);
    const at = workspace.children[i];
    if (at === pane) return;
    if (workspace.moveBefore) workspace.moveBefore(pane, at);
    else workspace.insertBefore(pane, at);
    pane.scrollTop = tops.get(view);
  });
  const button = document.getElementById("focusBtn");
  const label = panes.focus ? "Show all views" : "Focus one view";
  button.setAttribute("aria-pressed", String(panes.focus));
  button.setAttribute("aria-label", label);
  button.title = label;
  putHtml(button, icon(panes.focus ? "expand" : "panel"));
  return before !== VIEWS.filter(view => shown.includes(view)).join();
}

/* A view that comes on screen reads what it needs. */
function enterShownViews() {
  if (viewShown("spend")) {
    loadWhatIfRates();
    loadRuns();
  }
  if (viewShown("plans")) loadPlanReport();
  if (!h9NeedsSummary()) showAnalysisNotice();
  else if (!usageScopeChanging) {
    h9EnterView();
    // A cached summary has no fetch completion to warm the newly visible ranges.
    if (!state.h9InFlight) scheduleRangePreviews();
  }
}

function refitPanes() {
  if (layoutPanes()) enterShownViews();
  if (state.report && viewShown("spend")) renderChart();
}

function toggleFocusView() {
  panes.focus = !panes.focus;
  refitPanes();
  announce(panes.focus ? `Showing ${VIEW_NAMES[h9ActiveTab()]} only` : "Showing the views side by side");
}

function pointOut(view) {
  const pane = paneOf(view);
  pane.classList.remove("point-out");
  void pane.offsetWidth;
  pane.classList.add("point-out");
  pane.addEventListener("animationend", () => pane.classList.remove("point-out"), { once: true });
}

document.getElementById("focusBtn").addEventListener("click", toggleFocusView);
layoutPanes();
