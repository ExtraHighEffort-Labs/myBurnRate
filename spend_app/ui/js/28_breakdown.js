/* ---------- What the amount went on: models, projects, tools, and the runs behind them ----------
   Models and tools come from the report behind the amount. Projects and runs come with the run history. */
const RUNS_FRESH_MS = 30000;
const RUNS_PAGE = 10;
const RUNS_MOST = 200;
const ENTITY_PARTS = 5;
const runsBook = { key: "", at: 0, report: null, loading: "", failed: "" };
const runsList = { request: 0, title: "", note: "", query: null, report: null, page: 0, failed: "" };

/* One shape for usage from any report. `split` stays null when part of it has no price or no category. */
function usageRow(m, toolKey, toolName) {
  const split = [m.input, m.cached, m.writes, m.output].map(h9Finite);
  const used = h9Finite(m.valueUsd);
  const tokens = h9Finite(m.tokens) || 0;
  const complete = m.complete !== false;
  const prompt = (split[0] || 0) + (split[1] || 0) + (split[2] || 0);
  return { key: String(m.key || ""), name: m.name || m.key || "Unknown model", toolKey, toolName: toolName || toolKey, tokens, used, complete,
    loose: h9Finite(m.unclassified) || 0, counts: split.every(n => n !== null) ? split : null, credits: h9Finite(m.credits),
    cachePct: prompt > 0 ? split[1] / prompt * 100 : null, runs: h9Finite(m.runs), mark: complete ? "" : "+",
    split: used !== null && complete && m.telemetryComplete !== false && tokens > 0 &&
      !(m.unclassified > 0) && split.every(n => n !== null) ? split : null };
}

/* Older hubs only send models with the longer analysis. */
function usageModels() {
  const report = state.report;
  if (!report || report.scope === "unavailable") return [];
  if (!isMoreWindowActive()) {
    const tools = (report.tools || []).filter(t => !t.organization && (state.tool === "all" || t.key === state.tool));
    if (tools.some(t => t.models?.length)) return tools.flatMap(t => (t.models || []).map(m => usageRow(m, t.key, t.name)));
  }
  const summary = state.h9SummaryScope === h9ScopeKey() ? state.h9Summary : null;
  const names = new Map((summary?.tools || []).map(t => [t.key, t.name || t.key]));
  return (summary?.models || []).map(m => ({ key: String(m.key || ""), name: m.name || m.key || "Unknown model", toolKey: m.toolKey || "",
    toolName: names.get(m.toolKey) || m.toolKey || "", tokens: h9Finite(m.tokens) || 0, used: h9Finite(m.value), complete: m.isExact !== false,
    loose: 0, counts: null, credits: null, cachePct: h9Finite(m.cachePct), runs: h9Finite(m.runs), mark: "", split: null }));
}

/* By model, with the replay applied. `was` is there once an amount changed. */
function reportModels() {
  const view = whatIfView();
  const counted = new Map((runsReport()?.models || []).map(m => [m.tool + ":" + m.key, m.runs]));
  return usageModels().map(row => priced(row, view, counted.get(usageId(row)) ?? row.runs));
}

function priced(row, view, runs = row.runs) {
  const value = view ? replayed(row, view) : row.used;
  const moved = value !== null && Math.abs(value - row.used) >= 0.005;
  return { ...row, value, was: moved ? row.used : undefined, runs };
}

/* A project or a tool is the sum of its models. */
function pricedGroup(total, rows, view) {
  const used = h9Finite(total.valueUsd);
  const change = view ? rows.reduce((n, row) => n + (row.used === null ? 0 : replayed(row, view) - row.used), 0) : 0;
  const moved = used !== null && Math.abs(change) >= 0.005;
  return { tokens: h9Finite(total.tokens) || 0, used, value: used === null ? null : Math.max(0, used + change), was: moved ? used : undefined,
    mark: total.complete === false ? "+" : "", runs: h9Finite(total.runs) };
}

const projectRows = (p, view) => pricedGroup(p, (p.models || []).map(m => ({
  ...usageRow(m, m.tool), projectPart: true, changeUsd: h9Finite(m.changeUsd)
})), view);

function toolRows() {
  const view = whatIfView();
  const counted = new Map((runsReport()?.tools || []).map(t => [t.key, t.runs]));
  if (!isMoreWindowActive()) {
    const tools = (state.report?.tools || []).filter(t => !t.organization && (state.tool === "all" || t.key === state.tool) &&
      (t.tokens > 0 || t.valueUsd > 0 || t.creditEvents > 0));
    if (tools.length || state.tool === "all") {
      return tools.map(t => ({ ...pricedGroup(t, (t.models || []).map(m => usageRow(m, t.key, t.name)), view), key: t.key, name: t.name || t.key, credits: h9Finite(t.credits), count: (t.models || []).length }));
    }
  }
  const summary = state.h9SummaryScope === h9ScopeKey() ? state.h9Summary : null;
  return (summary?.tools || []).filter(t => t.tokens > 0).map(t => {
    const rows = usageModels().filter(row => row.toolKey === t.key);
    const known = rows.map(row => row.used).filter(n => n !== null);
    return { key: t.key, name: t.name || t.key, tokens: h9Finite(t.tokens) || 0, credits: null, count: rows.length, runs: null, was: undefined,
      value: known.length ? known.reduce((a, b) => a + b, 0) : null, mark: known.length < rows.length ? "+" : "" };
  });
}

/* ---- one line of any list ---- */
const moneyText = row => row.value === null ? row.credits != null ? formatUnits(row.credits) + " credits" : "Unpriced" : h9Usd(row.value) + (row.mark || "");
const runsText = n => n === null || n === undefined ? "" : h9Num(n) + (n === 1 ? " run" : " runs");

function entryHtml(row, high, { lead, name, note = "", todo, extra = "" }) {
  const usd = spendUnit() === "usd";
  const small = usd ? row.tokens > 0 ? fmtTokens(row.tokens) : "" : runsText(row.runs);
  const main = usd ? moneyText(row) : fmtTokens(row.tokens);
  const was = usd && row.was !== undefined ? h9Usd(row.was) : "";
  const size = usd ? row.value : row.tokens;
  const label = [name, note, usd ? main + (was ? ` instead of ${was}` : "") : "", fmtTokens(row.tokens) + " tokens", runsText(row.runs)].filter(Boolean).join(", ");
  return `<button type="button" class="entry${extra ? " " + extra : ""}" data-do="${esc(todo)}" aria-haspopup="dialog" aria-label="${esc(label)}">
    <span class="entry-top">${lead}<b>${esc(name)}</b><small>${esc([note, small].filter(Boolean).join(" · "))}</small><span class="cost${usd && row.value === null ? " is-unpriced" : ""}">${was ? `<s>${esc(was)}</s>` : ""}${esc(main)}</span></span>
    <span class="bar"><i style="width:${high > 0 && size > 0 ? Math.min(100, 100 * size / high).toFixed(2) : 0}%"></i></span></button>`;
}

/* A replay keeps the scale and the order of what was really used. */
const entryBase = row => spendUnit() === "usd" ? row.was ?? row.value ?? 0 : row.tokens;
const entryHigh = rows => rows.reduce((n, row) => Math.max(n, entryBase(row), spendUnit() === "usd" ? row.value || 0 : 0), 0);

/* ---- the tabs ---- */
function renderBreakdown() {
  const box = document.getElementById("breakdown");
  const facts = heroFacts();
  const group = state.breakdown;
  // The report already lists one tool's models while its longer analysis loads.
  const used = facts ? !facts.unavailable && facts.used : usageModels().length > 0;
  box.hidden = !used;
  paintChangesLine();
  document.querySelectorAll("#breakdownTabs button").forEach(b => {
    b.setAttribute("aria-pressed", String(b.dataset.group === group));
    b.hidden = b.dataset.group === "project" ? !apiHas("fetch_runs") : b.dataset.group === "details" && !apiHas("fetch_analytics_summary");
  });
  document.getElementById("h9ModelsCard").hidden = group !== "model";
  document.getElementById("breakdownList").hidden = group !== "project" && group !== "tool";
  document.getElementById("h9AnalyticsSection").hidden = group !== "details" || state.h9SummaryScope !== h9ScopeKey() || !state.h9Summary;
  const count = runsReport()?.runCount;
  document.getElementById("runsBtn").hidden = !(count > 0);
  document.getElementById("runsCount").textContent = runsText(count ?? 0);
  if (!used) return;
  if (group === "model") updateModelResults();
  else if (group !== "details") paintGroups(group);
}

function paintGroups(group) {
  const list = document.getElementById("breakdownList");
  const view = whatIfView();
  let markup;
  if (group === "tool") {
    const rows = toolRows().sort((a, b) => entryBase(b) - entryBase(a) || b.tokens - a.tokens);
    const high = entryHigh(rows);
    markup = rows.map(row => entryHtml(row, high, { lead: sizedLogo(row.key, 19), name: row.name, todo: `entity:tool:${row.key}:` })).join("") ||
      '<p class="entries-empty">No tools in this period.</p>';
  } else {
    const report = view?.report || runsReport();
    if (!report) {
      markup = runsBook.failed === runsKey() ? '<p class="entries-empty">Projects could not be loaded. <button type="button" class="link-btn" data-do="runs-retry">Try again</button></p>'
        : `<p class="entries-empty" role="status">${runsQuery() ? "Loading projects…" : "Projects appear once this range has loaded."}</p>`;
    } else {
      const rows = report.projects.map(p => ({ ...projectRows(p, view), project: p.project })).sort((a, b) => entryBase(b) - entryBase(a) || b.tokens - a.tokens);
      const high = entryHigh(rows);
      const rest = report.otherProjects;
      markup = (runsAreLocal(report) ? '<p class="help">Only this computer’s projects. Update your sync server to see every computer.</p>' : "") +
        rows.map(row => entryHtml(row, high, { lead: `<span class="repo">${icon("projects", 17)}</span>`, name: row.project || "No project", todo: "entity:project::" + (row.project || "") })).join("") +
        (rest ? `<p class="entries-empty">${rest.count} more ${rest.count === 1 ? "project" : "projects"} · ${esc(fmtMoney(projectRows(rest, view).value))}</p>` : "") ||
        '<p class="entries-empty">No projects recorded in this period.</p>';
      markup += otherTargetsHtml(new Set(rows.map(row => row.project)));
    }
  }
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.do : null;
  if (putHtml(list, markup) && focused) {
    Array.from(list.querySelectorAll("[data-do]")).find(el => el.dataset.do === focused)?.focus({ preventScroll: true });
  }
}

document.getElementById("breakdownTabs").addEventListener("click", e => {
  const group = e.target.closest("[data-group]")?.dataset.group;
  if (!group || group === state.breakdown) return;
  state.breakdown = group;
  const keep = keepScroll();
  renderBreakdown();
  if (group === "details") {
    h9Painted = {};
    if (state.h9Summary && state.h9SummaryScope === h9ScopeKey()) renderH9Summary(state.h9Summary);
    if (h9NeedsSummary()) h9EnterView();
  } else {
    showAnalysisNotice();
    loadRuns();
  }
  keep();
});

/* ---- run history ---- */
function runsQuery() {
  if (!apiHas("fetch_runs") || !state.report || state.report.scope === "unavailable") return null;
  const query = { machine: state.machine || "all", limit: RUNS_MOST };
  if (state.tool !== "all") query.tool = state.tool;
  if (!isMoreWindowActive()) return { ...query, period: state.period };
  const span = state.h9SummaryScope === h9ScopeKey() ? state.h9Summary?.window : null;
  return span?.from && span?.to ? { ...query, period: "all", start: span.from, end: span.to } : null;
}

const runsKey = () => h9ScopeKey();
const runsReport = () => runsBook.key === runsKey() ? runsBook.report : null;
/* A hub without run history leaves only this computer's. */
const runsAreLocal = report => report.scope === "local-fallback" && state.report?.scope !== "local-fallback";

/* An answer for another account never replaces this one's. */
const runsBelongHere = res => !!res?.ok && Array.isArray(res.report?.runs) && (res.viewEpoch ?? null) === usageViewEpoch;

/* The account changed, or the server came or went: its runs leave the lists, an open card and any answer still on its way. */
function dropRuns(accountChanged = true) {
  Object.assign(runsBook, { key: "", at: 0, report: null, failed: "" });
  previews.clear();
  runsList.request++;
  runsList.report = null;
  dropTargets(accountChanged);
  if (cardOpen() && document.getElementById("runRows")) closeCard();
  dropChanges();
}

async function loadRuns(force = false) {
  const key = runsKey();
  const query = runsQuery();
  const account = usageViewEpoch;
  if (!query || runsBook.loading === key || (!force && runsBook.key === key && Date.now() - runsBook.at < RUNS_FRESH_MS)) return loadChanges();
  runsBook.loading = key;
  runsBook.failed = "";
  let res = null;
  try { res = await window.pywebview.api.fetch_runs(query); } catch { res = null; }
  if (runsBook.loading === key) runsBook.loading = "";
  if (key !== runsKey()) return;
  if (account !== usageViewEpoch) return loadRuns(true);
  if (runsBelongHere(res)) {
    Object.assign(runsBook, { key, at: Date.now(), report: res.report });
  } else {
    runsBook.failed = key;
    if (runsBook.key !== key) runsBook.report = null;
  }
  if (viewShown("spend")) renderBreakdown();
  refreshCard();
  loadChanges();
}

/* The rows behind one figure: everything, a model, a project, a tool or one interval of the chart. */
function runsFor(arg) {
  const base = runsQuery();
  if (!base) return null;
  const [kind, tool, key] = entityParts(arg);
  if (kind === "model") return { title: "Run history", note: usageModels().find(row => usageId(row) === `${tool}:${key}`)?.name || key, query: { ...base, tool, model: key } };
  if (kind === "project") return { title: "Run history", note: key || "No project", query: { ...base, project: key } };
  if (kind === "tool") return { title: "Run history", note: toolLabel(tool), query: { ...base, tool } };
  if (kind === "interval") {
    const span = chartInterval(Number(tool));
    return span && { title: "Run history", note: span.label, query: { ...base, start: span.from, end: span.to } };
  }
  return { title: "Run history", note: "", query: base };
}

async function openRuns(arg = "") {
  const asked = runsFor(arg);
  if (!asked) return;
  const request = ++runsList.request;
  Object.assign(runsList, asked, { report: arg ? null : runsReport(), page: 0, failed: "" });
  showCard(runsView());
  if (runsList.report) return;
  let res = null;
  try { res = await window.pywebview.api.fetch_runs(asked.query); } catch { res = null; }
  if (request !== runsList.request || !cardOpen() || !document.getElementById("runRows")) return;
  if (runsBelongHere(res)) runsList.report = res.report;
  else runsList.failed = res?.error || "Could not load run history.";
  showCard(runsView());
}

function runHtml(run) {
  const from = Date.parse(run.startedAt), to = Date.parse(run.endedAt);
  const minutes = Math.round((to - from) / 60000);
  const day = new Date(to).toLocaleDateString("en-US", { month: "short", day: "numeric" });
  const value = fmtMoney(run.valueUsd) + (run.complete === false && run.valueUsd !== null ? "+" : "");
  return `<details class="run"><summary>${sizedLogo(run.tool, 19)}<span>${esc(run.modelName || run.model)}${run.otherModels > 0 ? ` +${run.otherModels}` : ""}<small>${esc(day)} · ${esc(hzClock(to))}</small></span><b>${esc(value)}</b></summary>
    ${datum("Tool", run.toolName || run.tool)}${datum("Project", run.project || "Not recorded")}${run.computer ? datum("Computer", run.computer) : ""}
    ${minutes > 0 ? datum("Length", hzSpan(to - from)) : ""}${datum("Input", h9Num(run.input))}${datum("Cache reads", h9Num(run.cached))}
    ${run.writes > 0 ? datum("Cache writes", h9Num(run.writes)) : ""}${datum("Output", h9Num(run.output))}${run.unclassified > 0 ? datum("Without a category", h9Num(run.unclassified)) : ""}</details>`;
}

function runsView() {
  const { report, page, note, failed } = runsList;
  if (!report) {
    return { title: runsList.title, sub: note, body: `<div id="runRows"><p role="status">${esc(failed || "Loading runs…")}</p></div>${cardActions(cardAction("close", "Close", "quiet"))}` };
  }
  const { runs, total, runCount } = report;
  const from = page * RUNS_PAGE;
  const lines = [`${runsText(runCount)} · ${fmtMoney(total.valueUsd ?? (total.tokens > 0 ? null : 0))}${total.complete === false && total.valueUsd !== null ? "+" : ""} at API rates`,
    runCount > runs.length ? `Showing the latest ${runs.length}. The CSV file has more.` : "", runsAreLocal(report) ? "Only this computer’s runs. Update your sync server to see every computer." : ""].filter(Boolean);
  const pages = runs.length > RUNS_PAGE ? `<p class="help">${from + 1}–${Math.min(from + RUNS_PAGE, runs.length)} of ${runs.length}</p>` : "";
  const actions = (page ? cardAction("runs-page:" + (page - 1), "Previous", "quiet") : "") +
    (runs.length > from + RUNS_PAGE ? cardAction("runs-page:" + (page + 1), "Next", "quiet") : "") +
    (apiHas("save_runs") && runs.length ? cardAction("runs-save", "Save CSV") : cardAction("close", "Done"));
  return { title: runsList.title, sub: note, body: `<p>${lines.map(esc).join("<br>")}</p><div id="runRows">${
    runs.slice(from, from + RUNS_PAGE).map(runHtml).join("") || "<p>No runs during this interval.</p>"}</div>${pages}${cardActions(actions)}` };
}

function paintRuns(page) {
  if (!runsList.report) return;
  const step = page > runsList.page ? 1 : -1;
  runsList.page = page;
  showCard(runsView());
  const next = document.querySelector(`#sheet [data-do="runs-page:${page + step}"]`) || document.querySelector("#runRows summary");
  next?.focus({ preventScroll: true });
}

async function saveRuns(_arg, button) {
  button.disabled = true;
  let res = null;
  try { res = await window.pywebview.api.save_runs(runsList.query); } catch { res = null; }
  button.disabled = false;
  if (res?.ok) showToast(`Saved ${runsText(res.saved)}${res.total > res.saved ? ` of ${h9Num(res.total)}` : ""}.`);
  else if (!res?.cancelled) showToast(res?.error || "Could not save the file.");
}
document.getElementById("runsBtn").addEventListener("click", () => openRuns());

/* ---- one model, project or tool ---- */
/* "model:codex:gpt-6.2-sol", "project::name", "tool:codex:". Only the last part may hold a colon itself. */
function entityParts(arg) {
  const [, kind = "", tool = "", key = ""] = String(arg).match(/^([^:]*):?([^:]*):?([\s\S]*)$/);
  return [kind, tool, key];
}

const toolLabel = key => (state.report?.tools || []).find(t => t.key === key)?.name || state.h9KnownTools.find(t => t.key === key)?.name || key;

function entityView(arg) {
  const [kind, tool, key] = entityParts(arg);
  const view = whatIfView();
  const runs = view?.report || runsReport();
  let row, counts, title, logo, parts, partsTitle, sub = "";
  const sum = list => list.every(c => c) ? [0, 1, 2, 3].map(i => list.reduce((n, c) => n + c[i], 0)) : null;
  if (kind === "model") {
    row = reportModels().find(r => r.toolKey === tool && r.key === key);
    if (!row) return null;
    title = row.name;
    sub = row.toolName;
    logo = sizedLogo(tool, 27);
    counts = row.counts;
    partsTitle = "By project";
    parts = (runs?.projects || []).flatMap(p => p.models.filter(m => m.tool === tool && m.key === key).map(m => ({ name: p.project || "No project", value: h9Finite(m.valueUsd), mark: m.complete === false ? "+" : "" })));
  } else if (kind === "project") {
    const found = runs?.projects.find(p => (p.project || "") === key);
    if (!found) return targetOnlyView(key);
    row = projectRows(found, view);
    title = found.project || "No project";
    logo = `<span class="repo">${icon("projects", 22)}</span>`;
    counts = [found.input, found.cached, found.writes, found.output];
    partsTitle = "By model";
    parts = found.models.map(m => ({ name: m.name, value: h9Finite(m.valueUsd), mark: m.complete === false ? "+" : "" }));
  } else {
    row = toolRows().find(r => r.key === tool);
    if (!row) return null;
    title = row.name;
    logo = sizedLogo(tool, 27);
    const models = usageModels().filter(r => r.toolKey === tool);
    counts = sum(models.map(r => r.counts));
    partsTitle = "By model";
    parts = models.map(r => ({ name: r.name, value: r.used, mark: r.mark }));
  }
  parts.sort((a, b) => (b.value ?? -1) - (a.value ?? -1));
  const used = row.used === undefined ? row.value : row.used;
  const money = { value: used, mark: row.mark, credits: row.credits };
  const heading = document.getElementById("heroTitle").textContent;
  const countRows = counts ? datum("Uncached input", h9Num(counts[0])) + datum("Cache reads", h9Num(counts[1])) +
    (counts[2] > 0 ? datum("Cache writes", h9Num(counts[2])) : "") + datum("Output", h9Num(counts[3])) + (row.loose > 0 ? datum("Without a category", h9Num(row.loose)) : "")
    : datum("Tokens", h9Num(row.tokens));
  const detail = kind !== "project" && apiHas("fetch_entity_detail") ? cardRow(`detail:${kind}:${tool}:${key}`, "Timeline, sessions and quotas", icon("usage")) : "";
  const actions = (apiHas("fetch_runs") ? cardAction("runs:" + arg, "View runs", "quiet") : "") +
    (kind === "model" ? row.split && whatIf.rates.length ? cardAction(`replay:model:${tool}:${key}`, "Try another model") : ""
      : kind === "tool" && state.tool !== tool ? cardAction("usage:" + tool, "Show only this") : "");
  const high = Math.max(0, ...parts.map(p => p.value || 0));
  const part = p => `<li><span>${esc(p.name)}</span><strong>${esc(p.value === null ? "Unpriced" : h9Usd(p.value) + p.mark)}</strong><span class="bar" aria-hidden="true"><i style="width:${high > 0 ? ((p.value || 0) / high * 100).toFixed(1) : 0}%"></i></span></li>`;
  const rest = parts.slice(ENTITY_PARTS);
  return { title, sub, logo, body: `<div class="headline"${moneyText(money).length > 9 ? ' data-long="true"' : ""}>${esc(moneyText(money))}</div>
    <p>${esc([used === null ? "No known price for this usage" : row.mark ? "Estimated API value. Some usage has no price" : "Estimated API value", heading, runsText(row.runs)].filter(Boolean).join(" · "))}</p>
    ${row.was !== undefined ? datum("Replayed on " + view.rate.name, fmtMoney(row.value), "t-accent") : ""}
    ${kind === "project" && key ? targetBlock(key) : ""}
    ${parts.length ? `<h3>${partsTitle}</h3><ul class="parts">${parts.slice(0, ENTITY_PARTS).map(part).join("")}</ul>${
      rest.length ? `<details class="later" data-fold="parts"><summary>${rest.length} more</summary><ul class="parts">${rest.map(part).join("")}</ul></details>` : ""}` : ""}
    <details class="later" data-fold="tokens"><summary>Token counts</summary>${countRows}
    ${used > 0 && row.tokens > 0 && !row.mark ? datum("Average per million tokens", fmtMoney(used / row.tokens * 1e6)) : ""}</details>
    ${detail}${cardActions(actions || cardAction("close", "Done"))}` };
}

function openEntityCard(arg) {
  const view = entityView(arg);
  if (view) return showCard(view, () => entityView(arg));
  closeCard();
  switchReportView("spend");
}

function openEntityDetail(arg) {
  const [kind, tool, key] = entityParts(arg);
  closeCard();
  switchReportView("spend");
  const row = Array.from(document.querySelectorAll("#breakdown .entry")).find(el => el.dataset.do === "entity:" + arg);
  openH9Detail(kind, kind === "tool" ? tool : key, { triggerEl: row, tool: kind === "model" ? tool : null });
}

/* From a tool's card or a list: Spend, showing only that tool. */
function showUsageOf(toolKey) {
  setH9Tool(toolKey);
  switchReportView("spend");
  document.getElementById("heroToolReset").focus({ preventScroll: true });
}

/* The amount, the chart, the replay and the list all follow the same choice. */
function repaintSpend(animate = false) {
  h9SyncHeroFromFilter(true, animate);
  renderBreakdown();
  refreshCard();
}
