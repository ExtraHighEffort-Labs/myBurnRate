/* ---------- What changed: this period against the same stretch before it ---------- */
const CHANGE_BASES = { today: "yesterday by this time", week: "the 7 days before", month: "the same part of last month" };
const CHANGE_GROUPS = [["projects", "Projects"], ["tools", "Tools"], ["models", "Models"]];
const CHANGE_ROWS = 8;
const changesBook = { key: "", at: 0, report: null, loading: "", by: "projects" };

/* `end` is where the report on screen stops, so both show the same total. */
function changesQuery() {
  const report = state.report;
  const period = report?.period || state.period;
  if (!apiHas("fetch_changes") || !report || report.scope === "unavailable" || isMoreWindowActive() ||
    period !== state.period || !Object.hasOwn(CHANGE_BASES, period)) return null;
  return { period, machine: state.machine || "all", ...(state.tool !== "all" ? { tool: state.tool } : {}), ...(report.to ? { end: report.to } : {}) };
}

const changesReport = () => changesQuery() && changesBook.key === runsKey() ? changesBook.report : null;

/* The account changed: its comparison leaves the line and an open card. */
function dropChanges() {
  Object.assign(changesBook, { key: "", at: 0, report: null });
  if (cardOpen() && card.live === changesView) closeCard();
}

/* Runs after the run history, never beside it: the service reads one long report at a time. */
async function loadChanges() {
  const key = runsKey();
  const query = changesQuery();
  const account = usageViewEpoch;
  if (!query || !viewShown("spend") || runsBook.loading || changesBook.loading === key ||
    (changesBook.key === key && Date.now() - changesBook.at < RUNS_FRESH_MS)) return;
  changesBook.loading = key;
  let res = null;
  try { res = await window.pywebview.api.fetch_changes(query); } catch { res = null; }
  if (changesBook.loading === key) changesBook.loading = "";
  if (key !== runsKey()) return;
  if (account !== usageViewEpoch) return loadChanges();
  if (res?.ok && res.report?.change && (res.viewEpoch ?? null) === usageViewEpoch) Object.assign(changesBook, { key, at: Date.now(), report: res.report });
  else if (changesBook.key !== key) changesBook.report = null;
  paintChangesLine();
  refreshCard();
}

/* ---- words ---- */
const changeBase = report => report.baseline?.capped ? report.period === "month" ? "all of last month" : "all of yesterday" : CHANGE_BASES[report.period];
const signedText = (n, format) => (n > 0 ? "+" : "−") + format(Math.abs(n));
const signedUsd = n => Math.abs(n) < 0.005 ? "$0.00" : signedText(n, h9Usd);

/* Empty when nothing is known about the time before. */
function changesLine(report) {
  const change = report?.change;
  if (!change || !report.baseline) return "";
  if (report.scope === "local-fallback") return "Compared on this computer only";
  if (change.pctReason === "no-history") return "Not enough history for a full comparison";
  const tokens = spendUnit() === "tokens" || h9Finite(change.valueUsd) === null;
  const moved = h9Finite(tokens ? change.tokens : change.valueUsd);
  if (moved === null) return "";
  const base = changeBase(report);
  const partial = !tokens && !change.complete ? ", where prices are known" : "";
  if (Math.abs(moved) < (tokens ? 1 : 0.005)) return "No change from " + base + partial;
  const amount = tokens ? fmtTokens(Math.abs(moved)) + (moved > 0 ? " more tokens" : " fewer tokens") : h9Usd(Math.abs(moved)) + (moved > 0 ? " more" : " less");
  const behind = moved < 0 && report.behind?.length;
  return `${amount} than ${base}${partial}` +
    (behind ? ` · ${behind} ${behind === 1 ? "computer" : "computers"} not synced` : "");
}

function paintChangesLine() {
  const report = changesReport();
  const text = changesLine(report);
  const button = document.getElementById("changesBtn");
  button.hidden = !text;
  if (!text) return;
  // The amount leads; the period it is measured against stays quiet.
  putHtml(document.getElementById("changesText"), esc(text).replace(/^\S+ (?:more tokens|fewer tokens|more|less)(?= than )/, "<strong>$&</strong>"));
  // An arrow only where the words name a direction.
  putHtml(document.getElementById("changesIcon"), icon(/ (?:more|more tokens) than /.test(text) ? "rise" : / (?:less|fewer tokens) than /.test(text) ? "fall" : "info", 16));
}

/* ---- the card ---- */
const sideText = side => side.valueUsd === null ? "Unpriced" : fmtMoney(side.valueUsd) + (side.complete ? "" : "+");
/* A side without any price is not a zero, so the difference to it says nothing. */
const changeOf = row => row.changeUsd === null || [row.current, row.baseline].some(side => side?.valueUsd === null) ? null : row.changeUsd;

/* With both directions in a list, more grows to the right of the middle and less to the left. */
function changeRow(name, row, high, full) {
  const change = changeOf(row);
  const size = !change || !(high > 0) ? 0 : Math.max(1, Math.min(1, Math.abs(change) / high) * full);
  return `<li class="change-row${change < 0 ? " is-less" : ""}"><span class="change-name">${esc(name)}</span><strong>${change === null ? "Not known" : esc(signedUsd(change))}</strong>
    <span class="change-bar" aria-hidden="true">${size ? `<i style="width:${size.toFixed(1)}%"></i>` : ""}</span>${row.current ? `<small>Was ${esc(sideText(row.baseline))}, now ${esc(sideText(row.current))}</small>` : ""}</li>`;
}

function changeRanking(report, by) {
  const { rest } = report[by];
  const rows = report[by].rows.filter(row => row.changeUsd === null || Math.abs(row.changeUsd) >= 0.005);
  const names = { projects: row => row.project || "No project", tools: row => row.name, models: row => row.name };
  const shown = rows.slice(0, CHANGE_ROWS);
  const hidden = rows.slice(CHANGE_ROWS);
  const more = hidden.length + (rest?.count || 0);
  const known = [...hidden, ...(rest ? [rest] : [])].map(row => row.changeUsd).filter(n => n !== null);
  const last = more ? { changeUsd: known.length ? known.reduce((a, b) => a + b, 0) : null } : null;
  const moves = [...shown, ...(last ? [last] : [])].map(row => changeOf(row) || 0);
  const high = Math.max(0, ...moves.map(Math.abs));
  const oneWay = !(moves.some(n => n > 0) && moves.some(n => n < 0));
  const full = oneWay ? 100 : 50;
  return shown.length || more ? `<ul class="change-rows${oneWay ? " is-one-way" : ""}">${shown.map(row => changeRow(names[by](row), row, high, full)).join("")}${more ? changeRow(`${more} more`, last, high, full) : ""}</ul>` : "<p>No difference to show.</p>";
}

/* Two or three amounts on one scale. */
function versusHtml(rows) {
  const high = Math.max(0, ...rows.map(row => row.value || 0));
  return `<div class="versus">${rows.map(row => `<span>${esc(row.name)}</span><i class="${row.kind || ""}" aria-hidden="true"><i style="width:${high > 0 ? Math.max(row.value > 0 ? 1 : 0, (row.value || 0) / high * 100).toFixed(1) : 0}%"></i></i><strong>${esc(row.text)}</strong>`).join("")}</div>`;
}

/* One sentence when there is nothing to split, the amounts when there is. */
function changeSplitHtml({ split, complete }) {
  if (!split) return "";
  const parts = [["Usage", split.usageUsd], ["Price changes", split.rateUsd], ["Cannot be split", split.unsplitUsd]];
  const only = Math.abs(split.rateUsd) < 0.005 && Math.abs(split.unsplitUsd) < 0.005;
  if (only && Math.abs(split.usageUsd) < 0.005) return "";
  return `<h3>Why it changed</h3>${only ? `<p>${split.usageUsd > 0 ? "You used more" : "You used less"}. No price changed.</p>`
    : parts.filter(([name, n]) => name === "Usage" || Math.abs(n) >= 0.005).map(([name, n]) => datum(name, signedUsd(n))).join("")}${
    Math.abs(split.unsplitUsd) >= 0.005 ? '<p class="help">The provider reported the amount, or the model was used before its price was known.</p>' : ""}${
    complete ? "" : '<p class="help">Only usage with a known price is split. The rest can hide more or less work.</p>'}`;
}

/* Why there is no percentage. */
function changeGap(report, day) {
  const base = changeBase(report);
  return {
    "no-history": report.historyFrom ? `Your records start ${day(report.historyFrom)}, partway through ${{ today: "yesterday", week: "the 7 days before", month: "last month" }[report.period]}. There is no percentage.` : "",
    "zero-baseline": `There was no API value ${report.period === "today" ? "" : "in "}${base}, so there is no percentage.`,
    partial: "Some usage has no known price. This is the change in the known part, without a percentage.",
    unpriced: "One of the two periods has no known price, so the change in API value is not known."
  }[report.change.pctReason] || "";
}

function changeNotes(report, day) {
  const names = rows => rows.map(row => row.name).join(", ");
  const span = side => day(side.from) === day(side.to) ? `from ${day(side.from)}` : `from ${day(side.from)} to ${day(side.to)}`;
  const notes = [];
  if (report.newTools?.length) notes.push(["sources", `First recorded in this period: ${names(report.newTools)}.`]);
  if (report.newComputers?.length) notes.push(["devices", `Added in this period: ${names(report.newComputers)}. Their older usage counts too.`]);
  for (const row of report.delayed || []) {
    for (const [side, late] of [[row.current, ""], [row.baseline, " That is in the earlier period."]]) {
      if (side) notes.push(["clock", `${side.partial ? "Up to " : ""}${h9Num(side.events)} ${side.events === 1 ? "request" : "requests"} ${span(side)} arrived from ${row.name || "a removed computer"} more than a day late.${late}`]);
    }
  }
  return notes;
}

function changesView() {
  const report = changesReport();
  if (!report?.baseline) return null;
  const { change, current, baseline } = report;
  const day = iso => new Date(iso).toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: report.timezone || undefined });
  const base = changeBase(report);
  const value = h9Finite(change.valueUsd);
  const pct = h9Finite(change.pct);
  const notes = changeNotes(report, day);
  const local = report.scope === "local-fallback";
  const help = [local ? "Only this computer’s usage. Other computers are missing here, so a lower number does not mean less use. Update your sync server or check its connection to see every computer." : "",
    changeGap(report, day),
    baseline.capped ? `${report.period === "month" ? "Last month" : "Yesterday"} was shorter, so this compares with ${base}.` : "",
    ...(report.behind || []).map(row => `${row.name} last synced ${day(row.lastSeenAt)}, ${hzClock(Date.parse(row.lastSeenAt))}. Newer usage from it is not in these numbers yet.`)].filter(Boolean);
  const say = value === null ? `Compared with ${base}` : Math.abs(value) < 0.005 ? `No change in API value from ${base}` : `${value > 0 ? "More" : "Less"} API value than ${base}`;
  const chip = pct === null || Math.abs(value) < 0.005 ? "" : `<span class="chip">${Math.abs(pct) < 1 ? "under 1" : esc(signedText(pct, n => h9Num(Math.round(n))))}%</span>`;
  return { title: "What changed", sub: [document.getElementById("heroTitle").textContent, report.tool ? toolLabel(report.tool) : ""].filter(Boolean).join(" · "), body: `
    <div class="answer"><div class="headline">${esc(value === null ? "—" : signedUsd(value))}</div>${chip}</div><p>${esc(say)}</p>
    ${help.map(text => `<p class="notice-line">${icon("info", 14)}<span>${esc(text)}</span></p>`).join("")}
    ${versusHtml([{ name: document.getElementById("heroTitle").textContent || "This period", value: current.valueUsd, text: sideText(current) }, { name: baseline.capped ? { today: "Yesterday", month: "Last month" }[report.period] : { today: "Yesterday by now", week: "7 days before", month: "Last month by now" }[report.period], value: baseline.valueUsd, text: sideText(baseline), kind: "is-before" }])}
    ${changeSplitHtml(change)}
    <div class="between change-head"><h3 id="changesWhere">Where it changed</h3>
    <div class="picks changes-by" role="group" aria-labelledby="changesWhere">${CHANGE_GROUPS.map(([by, name]) =>
      `<button type="button" data-do="changes-by:${by}" aria-pressed="${by === changesBook.by}">${name}</button>`).join("")}</div></div>
    ${changeRanking(report, changesBook.by)}
    ${notes.length ? `<h3>Good to know</h3>${notes.map(([mark, note]) => `<p class="notice-line">${icon(mark, 14)}<span>${esc(note)}</span></p>`).join("")}<p class="help">These are already in the numbers above, on the day they were used.</p>` : ""}` };
}

const openChanges = () => showCard(changesView(), changesView);

function rankChangesBy(by) {
  changesBook.by = by;
  refreshCard();
}
document.getElementById("changesBtn").addEventListener("click", openChanges);
