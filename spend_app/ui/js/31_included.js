/* ---------- What's included: what a total counts, and what it may be missing ----------
   Each gap has its own section and fix, because closing one says nothing about the others. */
const included = { seq: 0, status: "", freshness: null };
/* A field the server did not send stays null: unknown, never zero. */
function includedNumbers() {
  if (isMoreWindowActive()) {
    const totals = filteredHeroSummary()?.totals;
    if (!totals) return null;
    const models = Array.isArray(totals.unpricedModels) ? totals.unpricedModels.map(m => [m.name || m.modelKey, h9Finite(m.records)]) : [null];
    const sum = models.every(m => m && m[1] !== null) ? models.reduce((n, m) => n + m[1], 0) : null;
    return { long: true, partial: totals.trackedValue == null, events: h9Finite(totals.records), models: models.filter(Boolean),
      unpriced: sum === 0 && h9Finite(totals.unpricedTokens) !== 0 ? null : sum };
  }
  const oneTool = state.tool !== "all";
  const tools = (state.report.tools || []).filter(t => oneTool ? t.key === state.tool : !t.organization);
  const total = oneTool ? tools[0] || { events: 0 } : state.report.total || {};
  const pending = h9Finite(total.pendingRateEvents), incomplete = h9Finite(total.incompleteEvents);
  const split = pending !== null && incomplete !== null;
  const named = count => tools.flatMap(t => (t.models || []).map(m => [[m.name || m.key, oneTool ? "" : t.name].filter(Boolean).join(" · "), count(m)]))
    .filter(m => m[1] > 0).sort((a, b) => b[1] - a[1]);
  const models = named(m => h9Finite(split ? m.pendingRateEvents : m.unpricedEvents));
  const unpriced = h9Finite(total.unpricedEvents);
  // A refresh cannot price these: their token counts are incomplete, and the tool gave no amount of its own.
  const lost = split ? Math.max(0, unpriced - pending) : 0;
  const lostModels = lost ? named(m => h9Finite(m.unpricedEvents) - h9Finite(m.pendingRateEvents)) : [];
  return { split, partial: total.complete === false, events: h9Finite(total.events), priced: h9Finite(total.pricedEvents), unpriced,
    pending, incomplete, lost, lostModels, telemetry: total.telemetryComplete, models };
}

const includedCount = (n, word) => `${h9Num(n)} ${word}${n === 1 ? "" : "s"}`;

/* ---- the checks: a gap, a pass, or something that cannot be said ----
   `fix` is [what, label, busy label]. `more` is extra markup under the line. */
const gapCheck = (title, line = "", fix = null, more = "") => ({ state: "gap", title, line, fix, more });
const passCheck = title => ({ state: "pass", title });
const openCheck = (title, line = "", fix = null) => ({ state: "open", title, line, fix });

function includedPriceChecks(n) {
  if (!n) return [openCheck("Prices are not known yet", "This period has not loaded, or could not be read.")];
  if (n.events === 0) return [openCheck("No usage is recorded for this selection")];
  const can = apiHas("refresh_pricing") && !state.demo;
  const fix = can ? ["prices", "Refresh pricing", state.pricingRefreshBusy && "Refreshing…"] : null;
  // Only an answer from the sync server names this computer, and that server priced it.
  const elsewhere = can && state.report.localMachineId && state.report.scope !== "local-fallback" ? "Your sync server prices these figures, so they can stay the same after a refresh here." : "";
  // The amount is marked as partial, but nothing says by how much.
  if (n.partial && !n.unpriced) return [gapCheck("Some usage has no known price", ["How much is not known.", elsewhere].filter(Boolean).join(" "), fix)];
  if (n.unpriced === null) return [openCheck("How many events have a price is not known")];
  if (n.unpriced === 0) return [passCheck("Every recorded event has a price")];
  const gap = n.split ? n.pending : n.unpriced;
  if (!gap) return [];
  const lines = [includedNames(n.models),
    n.split ? "The API value leaves them out." : "A price or part of the token counts is missing.",
    elsewhere];
  return [gapCheck(`${includedCount(gap, "event")} without a ${n.split ? "price" : "value"}`, lines.filter(Boolean).join(" "),
    fix, includedBarHtml(n) + includedModelsHtml(n.models, "models"))];
}

/* One or two models are named in the line, more go in a list. */
const includedNames = models => models.length > 2 ? "" : models.map(m => m[0] + ".").join(" ");
const includedModelsHtml = (models, fold) => models.length < 3 ? "" : `<details data-fold="${fold}"><summary>Which models</summary><ul class="check-list">${models.map(([name, count]) =>
  `<li><span>${esc(name)}</span><b>${esc(includedCount(count, "event"))}</b></li>`).join("")}</ul></details>`;

function includedTokenChecks(n) {
  if (!n || n.events === 0) return [];
  if (n.long) return [openCheck("Incomplete token counts are not listed for this range", "Choose Today, 7 days, Month or All to see them.")];
  if (n.split ? n.incomplete === 0 : n.telemetry === true) return [passCheck("No incomplete token counts found")];
  if (!n.split && n.telemetry !== false) return [openCheck("Whether token counts are incomplete is not known")];
  const see = includedHere() && apiHas("get_usage_coverage") && !state.demo ? ["counted", "See details"] : null;
  const out = !n.lost ? "" : n.incomplete === 1 ? "It has no value, so the API value leaves it out."
    : `${n.lost >= n.incomplete ? "They have" : `${h9Num(n.lost)} of them ${n.lost === 1 ? "has" : "have"}`} no value, so the API value leaves ${n.lost === 1 ? "it" : "them"} out.`;
  return [gapCheck(n.split ? `${includedCount(n.incomplete, "event")} with incomplete token counts` : "Some token counts are incomplete",
    [n.lost ? includedNames(n.lostModels) : "", out, "Real usage may be higher. A pricing refresh cannot fix this."].filter(Boolean).join(" "), see,
    n.lost ? (n.pending ? "" : includedBarHtml(n)) + includedModelsHtml(n.lostModels, "incomplete") : "")];
}

function includedComputerChecks() {
  const data = state.report;
  const fix = ["computers", "Open computers"];
  if (data.scope === "local-fallback") return [gapCheck("Only this computer is counted", data.warning || "Your other computers could not be read.", fix)];
  const computers = machinesInReport(data);
  if (!computers.length) return [openCheck("Which computers are online is not known")];
  const away = computers.filter(m => m.online !== true);
  if (!away.length) return [passCheck("No computer in this view is offline")];
  return away.map((m, i) => m.online === false
    ? gapCheck(`${m.name || m.id} is offline`, `${m.lastSeenAt ? `Last seen ${fmtDiagTimestamp(m.lastSeenAt)}` : "Never seen"}. Newer usage may be missing.`, i ? null : fix)
    : openCheck(`Whether ${m.name || m.id} is online is not known`));
}

/* Sources and waiting events are read on this computer only. */
function includedHere() {
  return state.machine === "all" || state.report?.scope === "local-fallback" || state.machine === (state.report?.localMachineId || "local");
}

function includedSourceChecks() {
  if (!includedHere()) return [openCheck("Sources and sync are not shown for another computer", "Open myBurnRate there to check them.")];
  if (included.status === "checking") return [{ state: "busy", title: "Checking the tools on this computer…" }];
  if (!included.freshness) return [openCheck("The tools on this computer could not be checked", "", ["check", "Try again"])];
  const issues = included.freshness.issues.filter(i => i.kind === "source" || i.kind === "ingest");
  const bad = issues.filter(i => i.severity !== "info");
  const words = { failed: "could not be read", stale: "has not been read lately", stalled: "stopped" };
  const checks = bad.map(issue => {
    const api = diagApiSourceKey(issue.key);
    const fix = issue.kind === "ingest" ? apiHas("restart_service") ? ["restart", "Restart", state.restartingService && "Restarting…"] : null
      : api && /rejected|did not accept|401|403|auth/i.test(String(issue.detail || "")) ? ["key:" + api, "Update key"] : ["sources", "Open sources"];
    return gapCheck(`${diagDisplayName(issue.short || issue.name || issue.key)} ${words[issue.state] || "needs a look"}`,
      [issue.state === "stale" && h9Finite(issue.ageSeconds) !== null ? "Newer usage may be missing." : issue.detail,
        h9Finite(issue.ageSeconds) === null ? "" : `Last read ${diagAgoText(issue.ageSeconds)} ago.`].filter(Boolean).reverse().join(" "), fix);
  });
  // The first read after a start hides sources that look old, so nothing can be said about them yet.
  if (issues.length > bad.length) checks.push(openCheck("Still reading your tools after the service started", "", ["check", "Check again"]));
  return checks.length ? checks : [passCheck("No tool on this computer failed or is overdue")];
}

function includedSyncChecks() {
  const sync = state.report.sync;
  if (state.demo || (sync && sync.role !== "spoke")) return [];
  const issues = (included.freshness?.issues || []).filter(i => i.kind === "sync");
  const hub = issues.find(i => i.key === "hub");
  const stuck = !!(hub || sync?.failing || sync?.circuitOpen || sync?.lastError);
  if (!includedHere() && !stuck) return [];
  if (!sync) return [openCheck("What waits to sync could not be checked")];
  const waiting = h9Finite(sync.pendingEvents);
  const rejected = sync.lastError === "hub_rejected";
  const count = waiting === null ? "" : h9Num(waiting) + (sync.pendingEventsCapped ? "+" : "") + (waiting === 1 ? " event is" : " events are") + " waiting to sync";
  const where = !(waiting > 0) ? "" : state.report.scope === "local-fallback" ? "These events are in this total, but your other computers do not see them yet." : "These events can be from any date and join the totals after the next sync.";
  const checks = [];
  if (stuck) {
    checks.push(gapCheck(waiting > 0 ? count : "Sync is not working", [hub?.detail || (rejected ? "This computer was signed out of sync. Sign in again to continue."
      : "This computer could not reach your sync server. Your usage is saved here and will sync later."), where].filter(Boolean).join(" "),
      rejected ? ["signin", "Sign in"] : apiHas("trigger_sync") ? ["sync", "Sync now", state.syncTrigger.busy && "Syncing…"] : null));
  } else if (waiting === null) checks.push(openCheck("What waits to sync is not known"));
  else checks.push(waiting ? openCheck(count, where) : passCheck("Nothing found waiting to sync"));
  for (const issue of issues) if (issue.key === "hub-upgrade" || issue.key === "hub-recovery") checks.push(gapCheck("Sync needs attention", issue.detail));
  return checks;
}

/* ---- the card ---- */
const CHECK_ICONS = { gap: "alert", pass: "check", open: "info", busy: "refresh" };

function checkHtml({ state: kind, title, line = "", fix = null, more = "" }) {
  const [what, label, busy] = fix || [];
  return `<li class="check is-${kind}">${icon(CHECK_ICONS[kind], 15)}<div><b>${esc(title)}</b>${line ? `<p>${esc(line)}</p>` : ""}${more}</div>${
    fix ? `<button type="button" class="check-fix" data-do="${esc("included:" + what)}"${busy ? " disabled" : ""}>${esc(busy || label)}</button>` : ""}</li>`;
}

/* How many recorded events have a price. Only shown with that gap, so it is never read as the whole answer. */
function includedBarHtml(n) {
  if (!(n.events > 0) || !(n.unpriced > 0)) return "";
  const priced = n.priced ?? n.events - n.unpriced;
  const rest = n.pending && n.lost ? ` ${h9Num(n.lost)} more ${n.lost === 1 ? "has" : "have"} no value because ${n.lost === 1 ? "its" : "their"} token counts are incomplete.` : "";
  return `<div class="share-bar" aria-hidden="true"><i style="flex-grow:${priced}"></i><u style="flex-grow:${n.unpriced}"></u></div>
    <p>${h9Num(priced)} of ${esc(includedCount(n.events, "recorded event"))} ${priced === 1 ? "has" : "have"} a price.${rest}</p>`;
}

/* Not every gap makes the total low, so this gives no direction. */
function includedVerdict(checks) {
  const gaps = checks.filter(c => c.state === "gap").length;
  return gaps ? `${gaps} ${gaps === 1 ? "thing" : "things"} to check` : checks.some(c => c.state === "busy") ? "Checking…"
    : checks.some(c => c.state === "open") ? "Nothing found, but not all is known" : "Nothing known is missing";
}

function includedView() {
  const data = state.report;
  const put = id => document.getElementById(id).textContent;
  const sub = [put("heroTitle"), data?.scope === "local-fallback" ? "This computer only" : put("scopeLabel"), state.tool === "all" ? "" : reportToolName()].filter(Boolean).join(" · ");
  const lost = data?.scope === "unavailable";
  const numbers = data && !lost ? includedNumbers() : null;
  const checks = !data ? [openCheck("Your usage has not loaded yet")]
    : lost ? [gapCheck("This computer’s usage could not be read", data.warning || ""), ...includedSyncChecks()]
    : [...includedPriceChecks(numbers), ...includedTokenChecks(numbers), ...includedComputerChecks(), ...includedSourceChecks(), ...includedSyncChecks()];
  const order = { gap: 0, busy: 1, open: 2, pass: 3 };
  checks.sort((a, b) => order[a.state] - order[b.state]);
  const age = h9Finite(data?.hubCacheAgeSeconds);
  const notes = [data?.hubCached ? `These figures are a saved copy from your sync server${age === null ? "" : `, read ${diagAgoText(age)} ago`}.` : "",
    state.tool !== "all" && included.freshness ? "Tools on this computer are all listed, not only the selected one." : ""].filter(Boolean);
  return { title: "What’s included?", sub, body: `<h2 class="verdict">${includedVerdict(checks)}</h2>
    <ul class="checks">${checks.map(checkHtml).join("")}</ul>${notes.map(note => `<p class="help">${esc(note)}</p>`).join("")}
    <p class="included-limit">This covers recorded usage only. It cannot show usage that was never read.</p>
    ${cardRow("basis", "About estimates", icon("info"))}` };
}

/* The button beside the amount says so when the report itself shows a gap. An offline computer is not one:
   a closed laptop is normal, and the card lists it. */
function markIncluded(partial, hasValue) {
  const button = document.getElementById("includedBtn");
  const gap = partial || state.report?.scope === "local-fallback";
  button.classList.toggle("has-gap", gap);
  button.textContent = partial && !hasValue ? "Why unpriced?" : gap ? "May be incomplete" : "What’s included?";
}

/* One read each time the card opens. The page's own polling never repeats it. */
async function readIncludedSources() {
  const seq = ++included.seq;
  included.freshness = null;
  included.status = "";
  if (!includedHere() || !apiHas("get_diagnostics_data")) return;
  included.status = "checking";
  let res = null;
  try { res = await window.pywebview.api.get_diagnostics_data(); } catch { res = null; }
  if (seq !== included.seq) return;
  included.status = "";
  included.freshness = res?.ok && Array.isArray(res.freshness?.issues) ? res.freshness : null;
  refreshCard();
  if (card.live === includedView) announce(document.querySelector("#sheet .verdict").textContent);
}

function openIncluded() {
  readIncludedSources();
  showCard(includedView(), includedView);
}

async function fixIncluded(what, button) {
  const [name, key] = what.split(":");
  const here = { check: () => {}, prices: window.triggerRefreshPricing, sync: window.retryHubSyncNow, restart: window.restartLocalService }[name];
  if (!here) {
    // These open their own page, which would sit behind the card.
    closeCard();
    if (name === "signin") window.openRecoverySignIn();
    else if (name === "key") window.openUpdateApiKey(key);
    else if (name === "sources" || name === "computers") openSettings(name);
    else if (name === "counted") window.openDiagnostics({ coverage: true, from: "includedBtn" });
    return;
  }
  await here(button);
  if (card.live !== includedView) return;
  // The button was disabled while it worked, which drops the focus.
  const dropped = () => document.activeElement === document.body || document.activeElement?.id === "cardTitle";
  const refocus = () => dropped() && (Array.from(document.querySelectorAll("#sheet [data-do]")).find(b => b.dataset.do === "included:" + what && !b.disabled) ||
    document.getElementById("cardTitle"))?.focus({ preventScroll: true });
  refocus();
  if (name !== "prices") readIncludedSources();
  refreshCard();
  refocus();
}
document.getElementById("includedBtn").addEventListener("click", openIncluded);
