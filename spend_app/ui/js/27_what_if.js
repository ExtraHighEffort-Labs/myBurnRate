/* ---------- "What if one model did it all?" ----------
   The same tokens at another model's list price, for all of the selection or for part of one model. Only usage whose
   token split and price are both known is moved. Everything else keeps its amount, so the total stays comparable. */
const WHAT_IF_FRESH_MS = 6 * 3600000;
const WHAT_IF_QUICK = 3;
const whatIf = { rates: [], at: 0, loading: false, key: "", from: "", share: 100 };

async function loadWhatIfRates() {
  if (whatIf.loading || !apiHas("get_comparison_rates") || Date.now() - whatIf.at < WHAT_IF_FRESH_MS) return;
  whatIf.loading = true;
  try {
    const res = await window.pywebview.api.get_comparison_rates();
    if (!res?.ok || !Array.isArray(res.models)) return;
    previews.clear();
    whatIf.rates = res.models;
    whatIf.at = Date.now();
    if (state.report) repaintSpend();
  } catch (err) {
    // The section stays away until the next visit to Spend.
  } finally {
    whatIf.loading = false;
  }
}

const whatIfRate = (key = whatIf.key) => whatIf.rates.find(r => r.key === key) || null;
const usageId = row => row.toolKey + ":" + row.key;
const movable = row => !!row.split && (row.used || 0) > 0;
const selectedForReplay = (row, from) => movable(row) && (!from || from === usageId(row));

/* Only the built-in sample has invented totals and no individual requests. */
function demoAtRate(row, rate) {
  const [input, cached, writes, output] = row.split;
  return (input * rate.input + cached * rate.cached + writes * rate.write + output * rate.output) / 1e6;
}

/* One comparison per target and report. Changing the share or source is local.
   Never apply an old account's result or replace missing request prices with a flat rate. */
const previews = new Map();
const replayScope = () => JSON.stringify([usageViewEpoch, h9ScopeKey(), state.period, state.report?.to,
  state.report?.total?.tokens, state.report?.total?.valueUsd, filteredHeroSummary()?.window?.to]);
const replayEntry = key => previews.get(key)?.scope === replayScope() ? previews.get(key) : null;
const replayMessage = key => replayEntry(key)?.failed
  ? "Request prices unavailable. Refresh or update your sync server." : "Pricing each request…";

async function loadReplay(key) {
  if (!key || state.demo || replayEntry(key)) return;
  const entry = { scope: replayScope() };
  previews.set(key, entry);
  const query = runsQuery();
  const report = state.report;
  const end = state.tool === "all" ? report?.to : filteredHeroSummary()?.window?.to;
  let result;
  if (query && end && !isMoreWindowActive() && report?.period === state.period) {
    if (state.period === "all" && state.tool === "all") query.start = report.seriesFrom;
    try {
      result = await window.pywebview.api.fetch_runs({ ...query, end, compare: key, limit: 1 });
    } catch { /* Leave the recorded amounts visible. */ }
  }
  if (replayEntry(key) !== entry) return;
  const data = result?.report;
  if (query && runsBelongHere(result) && data.comparison === key && data.period === query.period &&
      data.machine === query.machine && data.scope === report.scope && Date.parse(data.to) === Date.parse(end) &&
      Array.isArray(data.models) && Array.isArray(data.projects)) {
    const models = new Map(data.models.map(m => [m.tool + ":" + m.key, m]));
    // Usage may have been corrected or synced between the two reads.
    const matches = usageModels().filter(movable).every(row => {
      const model = models.get(usageId(row));
      return model?.tokens === row.tokens && h9Finite(model.valueUsd) !== null &&
        Math.abs(model.valueUsd - row.used) < 1e-7 && Object.hasOwn(model, "changeUsd") &&
        row.split.every((n, i) => n === [model.input, model.cached, model.writes, model.output][i]);
    });
    if (matches) Object.assign(entry, { report: data, models });
  }
  entry.failed = !entry.report;
  if (whatIf.key === key) {
    repaintSpend(true);
    const view = whatIfView();
    announce(view ? replayAnnouncement(view) : replayMessage(key));
  }
  if (cardOpen() && document.getElementById("replayTo")?.value === key) paintReplayResult();
}

/* A project uses its own part of the source model's change. */
function replayed(row, { rate, share, changes }) {
  const item = changes.get(usageId(row));
  if (!item || row.used === null || row.key === rate.key) return row.used;
  const delta = state.demo ? (movable(row) ? demoAtRate(row, rate) - row.used : 0)
    : row.projectPart ? row.changeUsd : item.changeUsd;
  return Math.max(0, row.used + (delta ?? 0) * share / 100);
}

/* The replay on screen, or null while there is none to show. */
function whatIfView(plan = { rate: whatIfRate(), from: whatIf.from, share: whatIf.share }) {
  const facts = heroFacts();
  if (!plan.rate || !(facts?.value > 0)) return null;
  const rows = usageModels();
  if (!rows.some(movable)) return null;
  const selected = rows.filter(row => selectedForReplay(row, plan.from));
  const switched = selected.filter(row => row.key !== plan.rate.key);
  const entry = replayEntry(plan.rate.key);
  if (switched.length && !state.demo && !entry?.report) return null;
  const changes = new Map();
  let change = 0;
  for (const row of switched) {
    const item = state.demo ? { changeUsd: demoAtRate(row, plan.rate) - row.used } : entry.models.get(usageId(row));
    if (!Number.isFinite(item?.changeUsd)) continue;
    changes.set(usageId(row), item);
    change += item.changeUsd * plan.share / 100;
  }
  return { ...plan, used: facts.value, value: Math.max(0, facts.value + change),
    changes, report: entry?.report, moved: selected.length > 0,
    left: switched.length - changes.size + (plan.from ? 0 : rows.filter(row => !row.split && (row.tokens > 0 || row.used > 0)).length) };
}

/* Each bar gets only the changes from requests in that interval. */
function replayAmounts(series) {
  const view = whatIfView();
  if (!view || !view.changes.size) return null;
  const amounts = series.map(p => h9Finite(p.bucketUsd));
  for (const { intervalChanges } of view.changes.values()) {
    if (!Array.isArray(intervalChanges) || intervalChanges.length !== series.length || !intervalChanges.every(Number.isFinite)) return null;
    for (let i = 0; i < amounts.length; i++) {
      if (amounts[i] !== null) amounts[i] += intervalChanges[i] * view.share / 100;
    }
  }
  return amounts.map(n => n === null ? null : Math.max(0, n));
}

/* "$12.40 lower". Cents stop mattering at a hundred dollars. */
function whatIfChange(used, value) {
  const gap = value - used;
  if (Math.abs(gap) < 0.005) return "Same value";
  return `${Math.abs(gap) >= 100 ? "$" + Math.round(Math.abs(gap)).toLocaleString() : fmtMoney(Math.abs(gap))} ${gap > 0 ? "higher" : "lower"}`;
}

function paintWhatIf() {
  const card = document.getElementById("whatIfCard");
  const able = whatIf.rates.length > 0 && heroFacts()?.value > 0 && usageModels().some(movable);
  card.hidden = !able;
  if (!able) return;
  const view = whatIfView();
  const active = whatIfRate();
  if (active && !view) loadReplay(active.key);
  if (cardOpen() && document.getElementById("replayTo")) paintReplayResult();
  const quick = whatIf.rates.slice(0, WHAT_IF_QUICK);
  if (active && !quick.includes(active)) quick[WHAT_IF_QUICK - 1] = active;
  const custom = document.getElementById("whatIfCustom");
  custom.className = active ? "link-btn" : "text-btn";
  putHtml(custom, active ? "Reset" : icon("filter", 14) + "Customize");
  const list = document.getElementById("whatIfModels");
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.whatIf : null;
  putHtml(list, quick.map(rate =>
    `<button type="button" class="choice" data-what-if="${esc(rate.key)}" aria-pressed="${rate === active}">${esc(rate.name)}</button>`).join("") +
    `<button type="button" class="choice is-more" data-what-if="" aria-label="Choose model and workload" title="Choose model and workload" aria-haspopup="dialog">${icon(active ? "filter" : "more")}</button>`);
  if (focused !== null && !list.contains(document.activeElement)) {
    Array.from(list.children).find(b => b.dataset.whatIf === focused)?.focus({ preventScroll: true });
  }
  const from = view?.from && usageModels().find(row => usageId(row) === view.from);
  document.getElementById("whatIfNote").textContent = !active ? "Same tokens, different API rates."
    : !view ? replayMessage(active.key)
    : !view.moved ? "That model has no usage to replay in this period."
    : !view.changes.size ? (view.left ? "No comparable requests. Original values shown." : "Already on this model. Same value.")
    : `${view.share}% of ${from ? from.name : view.left ? "priced runs" : "all runs"} · ${state.demo ? "Chart shows original value" : "Outline shows original value"}`;
}

const replayAnnouncement = view => `${fmtMoney(view.value)} on ${view.rate.name}, ${whatIfChange(view.used, view.value)}`;

/* `plan` is { key, from, share }. An empty key ends the replay. Nothing recorded changes. */
function setReplay(plan) {
  Object.assign(whatIf, { key: "", from: "", share: 100 }, plan);
  if (whatIf.key) state.chartUnit = "usd";
  if (replayEntry(whatIf.key)?.failed) previews.delete(whatIf.key);
  repaintSpend(true);
  const view = whatIfView();
  announce(view ? replayAnnouncement(view) : whatIf.key ? replayMessage(whatIf.key) : "Showing the original value");
}

document.getElementById("whatIfModels").addEventListener("click", e => {
  const key = e.target.closest("[data-what-if]")?.dataset.whatIf;
  if (key === undefined) return;
  if (!key) openReplay();
  else setReplay({ key: key === whatIf.key ? "" : key });
});
document.getElementById("whatIfCustom").addEventListener("click", () => {
  if (whatIf.key) setReplay({});
  else openReplay();
});

/* ---- choosing the workload, the model and how much of it to move ---- */
function openReplay(arg = "") {
  if (!whatIf.rates.length) return showToast("Prices for a comparison are not available yet.");
  const rows = usageModels().filter(movable);
  if (!rows.length) return showToast("Nothing in this period has a price and a token split to replay.");
  const from = arg.startsWith("model:") ? arg.slice(6) : whatIf.from;
  const same = new Map();
  for (const row of rows) same.set(row.name, (same.get(row.name) || 0) + 1);
  const option = (value, text, on) => `<option value="${esc(value)}"${on ? " selected" : ""}>${esc(text)}</option>`;
  const chosen = whatIfView()?.rate.key || whatIf.key || whatIf.rates[0].key;
  showCard({ title: "Replay your usage", body: `<p>Choose a workload, then change the model or the share of tokens you’d move.</p>
    <label for="replayFrom">Workload</label><select id="replayFrom">${option("", "All models", !from)}${rows.map(row =>
      option(usageId(row), same.get(row.name) > 1 ? `${row.name} · ${row.toolName}` : row.name, usageId(row) === from)).join("")}</select>
    <label for="replayTo">Reprice using</label><select id="replayTo">${whatIf.rates.map(r => option(r.key, r.name, r.key === chosen)).join("")}</select>
    <label for="replayShare">Share to move <output id="replayPart" for="replayShare"></output></label>
    <input type="range" id="replayShare" min="5" max="100" step="5" value="${whatIf.share}">
    <div class="comparison" id="replayResult" aria-live="polite"></div>
    <p class="disclaimer">Switched requests use current API rates. Requests already on this model keep their value. A different model may use more or fewer tokens.</p>
    ${cardActions(cardAction("close", "Cancel", "quiet") + cardAction("apply-replay", "Apply preview"))}` });
  paintReplayResult();
}

const replayDraft = () => ({ key: document.getElementById("replayTo").value, from: document.getElementById("replayFrom").value,
  share: Number(document.getElementById("replayShare").value) });

function paintReplayResult() {
  const draft = replayDraft();
  const view = whatIfView({ rate: whatIfRate(draft.key), from: draft.from, share: draft.share });
  if (!view && draft.key) loadReplay(draft.key);
  const apply = document.querySelector('[data-do="apply-replay"]');
  if (apply) apply.disabled = !view;
  document.getElementById("replayPart").textContent = draft.share + "%";
  document.getElementById("replayShare").setAttribute("aria-valuetext", draft.share + "% of these tokens");
  putHtml(document.getElementById("replayResult"), !view ? `<p>${esc(replayMessage(draft.key))}</p>`
    : datum("Original", fmtMoney(view.used)) + datum("Simulated", fmtMoney(view.value)) +
      datum("Change", whatIfChange(view.used, view.value), "t-accent") +
      (view.left ? `<p class="help">${view.left === 1 ? "1 model keeps its" : view.left + " models keep their"} original value because pricing or token details are incomplete.</p>` : ""));
}
document.getElementById("sheet").addEventListener("input", e => {
  if (["replayFrom", "replayTo", "replayShare"].includes(e.target.id)) paintReplayResult();
});

function applyReplay() {
  const draft = replayDraft();
  closeCard();
  switchReportView("spend");
  setReplay(draft);
}
