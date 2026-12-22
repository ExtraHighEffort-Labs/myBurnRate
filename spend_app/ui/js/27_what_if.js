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

function atRate(row, rate) {
  const [input, cached, writes, output] = row.split;
  return (input * rate.input + cached * rate.cached + writes * rate.write + output * rate.output) / 1e6;
}

/* What one model's usage costs in a replay. Usage the replay leaves alone keeps its own amount. */
function replayed(row, { rate, from, share }) {
  if (!rate || row.used === null) return row.used;
  return movable(row) && (!from || from === usageId(row)) ? row.used + (atRate(row, rate) - row.used) * share / 100 : row.used;
}

/* The replay on screen, or null while there is none to show. */
function whatIfView(plan = { rate: whatIfRate(), from: whatIf.from, share: whatIf.share }) {
  const facts = heroFacts();
  if (!plan.rate || !(facts?.value > 0)) return null;
  const rows = usageModels();
  if (!rows.some(movable)) return null;
  const change = rows.reduce((n, row) => n + (row.used === null ? 0 : replayed(row, plan) - row.used), 0);
  return { ...plan, used: facts.value, value: Math.max(0, facts.value + change),
    moved: rows.some(row => movable(row) && (!plan.from || plan.from === usageId(row))),
    left: plan.from ? 0 : rows.filter(row => !row.split && (row.tokens > 0 || row.used > 0)).length };
}

/* How the amount changes overall. The report has no token split per interval, so every bar follows this. */
function whatIfRatio() {
  const view = whatIfView();
  return view ? view.value / view.used : null;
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
  const quick = whatIf.rates.slice(0, WHAT_IF_QUICK);
  if (view && !quick.includes(view.rate)) quick[WHAT_IF_QUICK - 1] = view.rate;
  const custom = document.getElementById("whatIfCustom");
  custom.className = view ? "link-btn" : "text-btn";
  putHtml(custom, view ? "Reset" : icon("filter", 14) + "Customize");
  const list = document.getElementById("whatIfModels");
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.whatIf : null;
  putHtml(list, quick.map(rate =>
    `<button type="button" class="choice" data-what-if="${esc(rate.key)}" aria-pressed="${rate === view?.rate}">${esc(rate.name)}</button>`).join("") +
    `<button type="button" class="choice is-more" data-what-if="" aria-label="Choose model and workload" title="Choose model and workload" aria-haspopup="dialog">${icon(view ? "filter" : "more")}</button>`);
  if (focused !== null && !list.contains(document.activeElement)) {
    Array.from(list.children).find(b => b.dataset.whatIf === focused)?.focus({ preventScroll: true });
  }
  const from = view?.from && usageModels().find(row => usageId(row) === view.from);
  document.getElementById("whatIfNote").textContent = !view ? "Same tokens, different API rates."
    : !view.moved ? "That model has no usage to replay in this period."
    : `${view.share}% of ${from ? from.name : view.left ? "priced runs" : "all runs"} · Outline shows original value`;
}

/* `plan` is { key, from, share }. An empty key ends the replay. Nothing recorded changes. */
function setReplay(plan) {
  Object.assign(whatIf, { key: "", from: "", share: 100 }, plan);
  if (whatIf.key) state.chartUnit = "usd";
  repaintSpend(true);
  const view = whatIfView();
  announce(view ? `${fmtMoney(view.value)} on ${view.rate.name}, ${whatIfChange(view.used, view.value)}` : "Showing the original value");
}

document.getElementById("whatIfModels").addEventListener("click", e => {
  const key = e.target.closest("[data-what-if]")?.dataset.whatIf;
  if (key === undefined) return;
  if (!key) openReplay();
  else setReplay({ key: key === whatIf.key && whatIfView() ? "" : key });
});
document.getElementById("whatIfCustom").addEventListener("click", () => {
  if (whatIfView()) setReplay({});
  else openReplay();
});

/* ---- choosing the workload, the model and how much of it to move ---- */
function openReplay(arg = "") {
  if (!whatIf.rates.length) return showToast("Prices for a comparison are not available yet.");
  const rows = usageModels().filter(movable);
  if (!rows.length) return showToast("Nothing in this period has a price and a token split to replay.");
  const from = arg.startsWith("model:") ? arg.slice(6) : whatIfView()?.from || "";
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
    <p class="disclaimer">Same token counts at list prices. A different model may need more or fewer tokens.</p>
    ${cardActions(cardAction("close", "Cancel", "quiet") + cardAction("apply-replay", "Apply preview"))}` });
  paintReplayResult();
}

const replayDraft = () => ({ key: document.getElementById("replayTo").value, from: document.getElementById("replayFrom").value,
  share: Number(document.getElementById("replayShare").value) });

function paintReplayResult() {
  const draft = replayDraft();
  const view = whatIfView({ rate: whatIfRate(draft.key), from: draft.from, share: draft.share });
  document.getElementById("replayPart").textContent = draft.share + "%";
  document.getElementById("replayShare").setAttribute("aria-valuetext", draft.share + "% of these tokens");
  putHtml(document.getElementById("replayResult"), !view ? "<p>Nothing to compare in this period.</p>"
    : datum("Original", fmtMoney(view.used)) + datum("Simulated", fmtMoney(view.value)) +
      datum("Change", whatIfChange(view.used, view.value), "t-accent") +
      (view.left ? `<p class="help">${view.left === 1 ? "1 model has" : view.left + " models have"} no price or token split and ${view.left === 1 ? "keeps its" : "keep their"} amount.</p>` : ""));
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
