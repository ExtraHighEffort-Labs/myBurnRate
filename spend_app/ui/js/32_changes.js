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
  const text = changesLine(changesReport());
  const button = document.getElementById("changesBtn");
  button.hidden = !text;
  if (text) document.getElementById("changesText").textContent = text;
}

/* ---- the card ---- */
function changeRow(name, row) {
  const [now, was] = [row.current, row.baseline].map(side => side && (side.valueUsd === null ? "Unpriced" : fmtMoney(side.valueUsd) + (side.complete ? "" : "+")));
  // A side without any price is not a zero, so the difference to it says nothing.
  const text = row.changeUsd === null || [row.current, row.baseline].some(side => side?.valueUsd === null) ? "Not known" : signedUsd(row.changeUsd);
  return `<div class="datum change-row"><span>${esc(name)}${now ? `<small>${esc(was)} to ${esc(now)}</small>` : ""}</span><strong>${esc(text)}</strong></div>`;
}

function changeRanking(report, by) {
  const { rest } = report[by];
  const rows = report[by].rows.filter(row => row.changeUsd === null || Math.abs(row.changeUsd) >= 0.005);
  const names = { projects: row => row.project || "No project", tools: row => row.name, models: row => row.name };
  const shown = rows.slice(0, CHANGE_ROWS);
  const hidden = rows.slice(CHANGE_ROWS);
  const more = hidden.length + (rest?.count || 0);
  const known = [...hidden, ...(rest ? [rest] : [])].map(row => row.changeUsd).filter(n => n !== null);
  return shown.map(row => changeRow(names[by](row), row)).join("") +
    (more ? changeRow(`${more} more`, { changeUsd: known.length ? known.reduce((a, b) => a + b, 0) : null }) : "") || "<p>No difference to show.</p>";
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
  if (report.newTools?.length) notes.push(`First recorded in this period: ${names(report.newTools)}.`);
  if (report.newComputers?.length) notes.push(`Added in this period: ${names(report.newComputers)}. Usage from before that counts on the day it was used.`);
  for (const row of report.delayed || []) {
    for (const [side, where] of [[row.current, "this period"], [row.baseline, "the earlier period"]]) {
      if (side) notes.push(`${row.name || "A removed computer"} sent ${side.partial ? "up to " : ""}${h9Num(side.events)} ${side.events === 1 ? "request" : "requests"} ${span(side)} more than a day late. ${side.events === 1 ? "It counts on the day it was" : "They count on the day they were"} used, in ${where}.`);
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
  const amount = side => side.valueUsd === null ? "Unpriced" : fmtMoney(side.valueUsd) + (side.complete ? "" : "+");
  const pct = h9Finite(change.pct);
  const split = change.split;
  const notes = changeNotes(report, day);
  const help = [changeGap(report, day),
    baseline.capped ? `${report.period === "month" ? "Last month" : "Yesterday"} was shorter, so this compares with ${base}.` : "",
    ...(report.behind || []).map(row => `${row.name} last synced ${day(row.lastSeenAt)}, ${hzClock(Date.parse(row.lastSeenAt))}. Newer usage from it is not in these numbers yet.`)].filter(Boolean);
  const say = value === null ? `Compared with ${base}` : Math.abs(value) < 0.005 ? `No change in API value from ${base}` :
    `${value > 0 ? "More" : "Less"} API value than ${base}${pct === null ? "" : `, ${Math.abs(pct) < 1 ? "under 1" : signedText(pct, n => h9Num(Math.round(n)))}%`}`;
  return { title: "What changed", sub: [document.getElementById("heroTitle").textContent, report.tool ? toolLabel(report.tool) : ""].filter(Boolean).join(" · "), body: `
    <div class="headline">${esc(value === null ? "—" : signedUsd(value))}</div><p>${esc(say)}</p>
    ${report.scope === "local-fallback" ? '<p class="help">Only this computer’s usage. Other computers are missing here, so a lower number does not mean less use. Update your sync server or check its connection to see every computer.</p>' : ""}
    ${help.map(text => `<p class="help">${esc(text)}</p>`).join("")}
    ${datum("This period", amount(current))}${datum("Period before", amount(baseline))}
    <h3 id="changesWhere">Where it changed</h3>
    <div class="picks changes-by" role="group" aria-labelledby="changesWhere">${CHANGE_GROUPS.map(([by, name]) =>
      `<button type="button" data-do="changes-by:${by}" aria-pressed="${by === changesBook.by}">${name}</button>`).join("")}</div>
    ${changeRanking(report, changesBook.by)}
    ${split ? `<h3>Why it changed</h3>${datum("Usage", signedUsd(split.usageUsd))}${datum("Price changes", signedUsd(split.rateUsd))}${
      Math.abs(split.unsplitUsd) >= 0.005 ? datum("Cannot be split", signedUsd(split.unsplitUsd)) + '<p class="help">The provider reported the amount, or the model was used before its price was known.</p>' : ""}${
      change.complete ? "" : '<p class="help">Only usage with a known price is split. The rest can hide more or less work.</p>'}` : ""}
    ${notes.length ? `<h3>Included in these numbers</h3>${notes.map(note => `<p>${esc(note)}</p>`).join("")}` : ""}
    ${cardActions(cardAction("close", "Done"))}` };
}

const openChanges = () => showCard(changesView(), changesView);

function rankChangesBy(by) {
  changesBook.by = by;
  refreshCard();
}
document.getElementById("changesBtn").addEventListener("click", openChanges);
