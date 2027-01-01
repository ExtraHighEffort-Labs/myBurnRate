/* ---------- "What if you used another model?" ----------
   The same tokens at another model's list price, for all of the selection or for part of one model. Only usage whose
   token split and price are both known is moved. Everything else keeps its amount, so the total stays comparable. */
const WHAT_IF_FRESH_MS = 6 * 3600000;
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
/* The view and its usage, without the time of reading: a refresh that brings nothing new keeps every result. */
const replayScope = () => JSON.stringify([usageViewEpoch, h9ScopeKey(), state.period,
  state.report?.total?.tokens, state.report?.total?.valueUsd, usageModels().map(row => [usageId(row), row.tokens, row.used])]);
const replayEntry = key => previews.get(key)?.scope === replayScope() ? previews.get(key) : null;
const replayMessage = key => replayEntry(key)?.failed
  ? "Request prices unavailable. Refresh or update your sync server." : "Pricing each request…";

const replayEnd = () => state.tool === "all" ? state.report?.to : filteredHeroSummary()?.window?.to;
const barsKey = series => JSON.stringify(series.map(p => [p.tokens, p.bucketUsd]));

/* A result whose bars no longer match the chart: "loading" until they are priced again, "failed" when that did not work. */
function replayBarsMoved(series) {
  const entry = state.demo ? null : replayEntry(whatIf.key);
  const now = entry?.report ? barsKey(series) : "";
  return !now || entry.bars === now ? "" : entry.triedBars === now ? "failed" : "loading";
}

/* Price a model once. Later reads only renew the bars, or try a failed one again, and leave what is on screen. */
function keepReplay(key, view) {
  const entry = replayEntry(key);
  if (!entry) {
    if (!view) loadReplay(key);
    return;
  }
  const bars = key === whatIf.key ? replayBarsMoved(chartSeries()) : "";
  // A failure of either kind waits for the next refresh, so one reading is never asked for twice.
  const failed = entry.failed || bars === "failed";
  if (bars === "loading" || (failed && entry.end !== replayEnd())) loadReplay(key, true);
}

async function loadReplay(key, again = false) {
  const known = replayEntry(key);
  if (!key || state.demo || known?.busy || (known && !again)) return;
  const entry = known || { scope: replayScope() };
  previews.set(key, entry);
  const bars = barsKey(chartSeries());
  Object.assign(entry, { busy: true, end: replayEnd() });
  const query = runsQuery();
  const report = state.report;
  const end = entry.end;
  let result;
  if (query && end && !isMoreWindowActive() && report?.period === state.period) {
    if (state.period === "all" && state.tool === "all") query.start = report.seriesFrom;
    try {
      result = await window.pywebview.api.fetch_runs({ ...query, end, compare: key, limit: 1 });
    } catch { /* Leave the recorded amounts visible. */ }
  }
  entry.busy = false;
  if (replayEntry(key) !== entry) return;
  entry.triedBars = bars;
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
    if (matches) Object.assign(entry, { report: data, models, bars });
  }
  const was = entry.failed;
  entry.failed = !entry.report;
  if (whatIf.key === key) {
    repaintSpend(true);
    const view = whatIfView();
    if (!again || was !== entry.failed) announce(view ? replayAnnouncement(view) : replayMessage(key));
  }
  if (cardOpen() && document.getElementById("replayTo")?.dataset.value === key) paintReplayResult();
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
  const kept = [...switched.filter(row => !changes.has(usageId(row))),
    ...(plan.from ? [] : rows.filter(row => !row.split && (row.tokens > 0 || row.used > 0)))];
  return { ...plan, used: facts.value, value: Math.max(0, facts.value + change), mark: facts.complete === false ? "+" : "",
    changes, report: entry?.report, moved: selected.length > 0,
    already: selected.length > switched.length, missed: switched.length > changes.size, left: kept.length, kept: kept.map(row => row.name) };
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

/* ---- the picker: every model with its rate, and a result where one was already priced ---- */
const rateText = n => "$" + (Number.isInteger(n) ? n : n > 0 && n < 0.01 ? n.toPrecision(1) : n.toFixed(2));
const ratePair = rate => `${rateText(rate.input)} / ${rateText(rate.output)}`;
const replayMoney = (view, amount) => heroMoney(amount) + view.mark;

/* Only comparisons already made for this view. A blank row is never filled from the flat rates. */
function triedResult(rate, from, share) {
  const entry = replayEntry(rate.key);
  const view = entry && (state.demo || entry.report) ? whatIfView({ rate, from, share }) : null;
  return view?.changes.size ? `${replayMoney(view, view.value)} · ${whatIfChange(view.used, view.value)}` : "";
}

const modelPicker = ({ key, from, share }, extra) => ({ value: key, placeholder: "Choose a model", columns: ["Model", "Input / output per 1M"],
  options: whatIf.rates.map(rate => ({ value: rate.key, label: rate.name, figure: ratePair(rate), sub: triedResult(rate, from, share) })), ...extra });

const workloadPicker = (from, extra) => {
  const facts = heroFacts();
  return { value: from, columns: ["Workload", "Original value"], ...extra,
    options: [{ value: "", label: "All models", figure: heroMoney(facts.value) + (facts.complete === false ? "+" : "") },
      ...usageModels().filter(movable).map(row => ({ value: usageId(row), label: row.name, figure: moneyText({ ...row, value: row.used }), sub: row.toolName }))] };
};

/* Original, simulated, change: always in this order, under the control that caused it. */
function replayResultHtml(view) {
  const gap = view.value - view.used;
  const tone = Math.abs(gap) < 0.005 ? "" : gap > 0 ? " is-higher" : " is-lower";
  return `<div class="replay-result"><span class="is-original"><small>Original</small><b>${esc(replayMoney(view, view.used))}</b></span>
    <span><small>Simulated</small><b>${esc(replayMoney(view, view.value))}</b></span><span class="replay-change${tone}">${esc(whatIfChange(view.used, view.value))}</span></div>`;
}

const replayNote = (text, { warn = false, mark = "info", action = "" } = {}) =>
  `<div class="replay-note${warn ? " is-warn" : ""}">${icon(mark, 14)}<span>${esc(text)}</span>${action}</div>`;
const replayWaiting = '<div class="replay-wait"><i class="replay-spin" aria-hidden="true"></i>Pricing each request…</div>';
const replayRetry = '<button type="button" class="link-btn" data-do="replay-retry">Try again</button>';

function keptNote(view) {
  const named = view.kept.length <= 2 ? ": " + view.kept.join(", ") : "";
  return replayNote(view.left === 1 ? `1 model keeps its original value because its price or token details are incomplete${named}.`
    : `${view.left} models keep their original values because their prices or token details are incomplete${named}.`, { warn: true });
}

/* What stands under the picker for a chosen model. */
function replayStateHtml(view, rate) {
  if (!view) {
    return replayEntry(rate.key)?.failed
      ? replayNote("Request prices couldn’t be loaded. Original values shown. If this continues, update your sync server.", { warn: true, action: replayRetry })
      : replayWaiting;
  }
  if (!view.moved) return replayNote("The workload you chose has no usage in this period. Original values shown.");
  if (!view.changes.size) {
    // Usage on the chosen model is compared: it keeps its value. Other usage that cannot be priced is a separate matter.
    if (view.already) {
      const same = view.missed ? `Usage already on ${rate.name} keeps its value.`
        : `${view.left ? "The priced usage" : "This usage"} is already on ${rate.name}, so its value stays the same.`;
      return replayNote(same, { mark: "check" }) + (view.left ? keptNote(view) : "");
    }
    return replayNote("These requests lack the price or token details needed to compare. Original values shown.", { warn: true });
  }
  return replayResultHtml(view) + (view.left ? keptNote(view) : "");
}

function replayHelp(view) {
  if (view && !view.moved) return "Choose another workload.";
  if (view && !view.changes.size && !view.already) return "Try another workload.";
  const from = whatIf.from && usageModels().find(row => usageId(row) === whatIf.from);
  const moves = `Moves ${whatIf.share}% of ${from ? from.name : whatIf.from ? "one model" : view?.left ? "priced usage" : "all usage"}.`;
  return view?.changes.size ? `${moves} Estimate, not your bill.${state.demo ? " The chart stays original." : ""}` : moves;
}

function paintWhatIf() {
  const card = document.getElementById("whatIfCard");
  const able = whatIf.rates.length > 0 && heroFacts()?.value > 0 && usageModels().some(movable);
  card.hidden = !able;
  if (!able) return;
  const view = whatIfView();
  const active = whatIfRate();
  if (active) keepReplay(active.key, view);
  if (cardOpen() && document.getElementById("replayTo")) paintReplayResult();
  document.getElementById("whatIfReset").hidden = !active;
  putCpSelect(document.getElementById("whatIfModels"), modelPicker(whatIf, { id: "whatIfModel", labelledBy: "whatIfTitle", onSelectAction: "whatIfModel" }));
  putHtml(document.getElementById("whatIfResult"), active ? replayStateHtml(view, active) : "");
  document.getElementById("whatIfNote").textContent = active ? replayHelp(view) : "Same tokens at another model’s API rates.";
}

const replayAnnouncement = view => `${fmtMoney(view.value)} on ${view.rate.name}, ${whatIfChange(view.used, view.value)}`;

/* The sample needs no request, so this alone records that a model was tried. */
function markTried(key) {
  if (state.demo && key && !replayEntry(key)) previews.set(key, { scope: replayScope() });
}

/* `plan` is { key, from, share }. An empty key ends the replay. Nothing recorded changes. */
function setReplay(plan) {
  const { key = "", from = "", share = 100 } = plan;
  Object.assign(whatIf, { key, from, share });
  if (whatIf.key) state.chartUnit = "usd";
  if (replayEntry(whatIf.key)?.failed) previews.delete(whatIf.key);
  markTried(whatIf.key);
  repaintSpend(true);
  const view = whatIfView();
  announce(view ? replayAnnouncement(view) : whatIf.key ? replayMessage(whatIf.key) : "Showing the original value");
}

const focusPicker = () => document.querySelector("#whatIfModels .cp-select-btn")?.focus({ preventScroll: true });
document.getElementById("whatIfReset").addEventListener("click", () => {
  setReplay({});
  // The button leaves with the comparison.
  focusPicker();
});
document.getElementById("whatIfCustom").addEventListener("click", () => openReplay());

/* A failed comparison is asked for again, from the card on Spend or from the open sheet. */
function retryReplay() {
  const inSheet = cardOpen() && document.getElementById("replayTo");
  const key = inSheet ? replayDraft().key : whatIf.key;
  if (replayEntry(key)?.failed) previews.delete(key);
  if (!inSheet) {
    setReplay({ ...whatIf });
    return focusPicker();
  }
  paintReplayResult();
  document.getElementById("replayTo").focus({ preventScroll: true });
}

/* ---- choosing the workload, the model and how much of it to move ---- */
function openReplay(arg = "") {
  if (!whatIf.rates.length) return showToast("Prices for a comparison are not available yet.");
  const rows = usageModels().filter(movable);
  if (!rows.length) return showToast("Nothing in this period has a price and a token split to replay.");
  const wanted = arg.startsWith("model:") ? arg.slice(6) : whatIf.from;
  const from = rows.some(row => usageId(row) === wanted) ? wanted : "";
  showCard({ title: "Adjust the comparison", body: `<label id="replayFromLabel" for="replayFrom">Workload</label><div id="replayFromSlot"></div>
    <label id="replayToLabel" for="replayTo">Model</label><div id="replayToSlot"></div>
    <label for="replayShare">Share to move <output id="replayPart" for="replayShare"></output></label>
    <input type="range" id="replayShare" min="5" max="100" step="5" value="${whatIf.share}">
    <div class="comparison" id="replayResult" aria-live="polite"></div>
    <p class="help">An estimate at current API rates, not your bill. Another model may use more or fewer tokens.</p>
    ${cardActions(cardAction("close", "Cancel", "quiet") + cardAction("apply-replay", "Show on Spend"))}` });
  paintReplayPickers({ key: whatIf.key, from, share: whatIf.share });
  paintReplayResult();
}

function paintReplayPickers(draft) {
  putCpSelect(document.getElementById("replayFromSlot"), workloadPicker(draft.from, { id: "replayFrom", labelledBy: "replayFromLabel", onSelectAction: "replayFrom" }));
  putCpSelect(document.getElementById("replayToSlot"), modelPicker(draft, { id: "replayTo", labelledBy: "replayToLabel", onSelectAction: "replayTo" }));
}

const replayDraft = () => ({ key: document.getElementById("replayTo").dataset.value, from: document.getElementById("replayFrom").dataset.value,
  share: Number(document.getElementById("replayShare").value) });

function paintReplayResult() {
  const draft = replayDraft();
  const rate = whatIfRate(draft.key);
  markTried(draft.key);
  const view = whatIfView({ rate, from: draft.from, share: draft.share });
  if (!view && rate) keepReplay(draft.key, view);
  const apply = document.querySelector('[data-do="apply-replay"]');
  if (apply) apply.disabled = !view;
  document.getElementById("replayPart").textContent = draft.share + "%";
  document.getElementById("replayShare").setAttribute("aria-valuetext", draft.share + "% of these tokens");
  putHtml(document.getElementById("replayResult"), rate ? replayStateHtml(view, rate) : "<p>Choose a model to see what would change.</p>");
  paintReplayPickers(draft);
}
document.getElementById("sheet").addEventListener("input", e => {
  if (e.target.id === "replayShare") paintReplayResult();
});

function applyReplay() {
  const draft = replayDraft();
  closeCard();
  switchReportView("spend");
  setReplay(draft);
}
