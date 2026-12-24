/* ---------- What's included: what a total counts, and what it may be missing ----------
   Each gap has its own section and fix, because closing one says nothing about the others. */
const included = { seq: 0, status: "", freshness: null };
const includedPart = (title, body) => `<section class="included-part"><h3>${title}</h3>${body}</section>`;
const includedCount = (n, word) => `${h9Num(n)} ${word}${n === 1 ? "" : "s"}`;
const includedFix = (what, label, busy = "") => cardActions(cardAction("included:" + what, busy || label, "quiet", busy ? "disabled" : ""));

/* A field the server did not send stays null: unknown, never zero. */
function includedNumbers() {
  if (isMoreWindowActive()) {
    const totals = filteredHeroSummary()?.totals;
    if (!totals) return null;
    const models = Array.isArray(totals.unpricedModels) ? totals.unpricedModels.map(m => [m.name || m.modelKey, h9Finite(m.records)]) : [null];
    const sum = models.every(m => m && m[1] !== null) ? models.reduce((n, m) => n + m[1], 0) : null;
    return { long: true, events: h9Finite(totals.records), models: models.filter(Boolean),
      unpriced: sum === 0 && h9Finite(totals.unpricedTokens) !== 0 ? null : sum };
  }
  const oneTool = state.tool !== "all";
  const tools = (state.report.tools || []).filter(t => oneTool ? t.key === state.tool : !t.organization);
  const total = oneTool ? tools[0] || { events: 0 } : state.report.total || {};
  const pending = h9Finite(total.pendingRateEvents), incomplete = h9Finite(total.incompleteEvents);
  const split = pending !== null && incomplete !== null;
  const models = tools.flatMap(t => (t.models || []).map(m =>
    [[m.name || m.key, oneTool ? "" : t.name].filter(Boolean).join(" · "), h9Finite(split ? m.pendingRateEvents : m.unpricedEvents)]))
    .filter(m => m[1] > 0).sort((a, b) => b[1] - a[1]);
  return { split, events: h9Finite(total.events), priced: h9Finite(total.pricedEvents), unpriced: h9Finite(total.unpricedEvents),
    pending, incomplete, telemetry: total.telemetryComplete, models };
}

function includedEventsHtml(n) {
  if (!n) return includedPart("Recorded events", "<p>The breakdown for this period has not loaded yet, or could not be read.</p>");
  if (n.events === 0) return includedPart("Recorded events", "<p>No usage is recorded for this selection.</p>");
  const parts = [datum("Recorded", h9Num(n.events))];
  if (n.priced != null) parts.push(datum("With a price", h9Num(n.priced)));
  const gap = n.split ? n.pending : n.unpriced;
  if (n.unpriced === 0) {
    parts.push("<p>Every recorded event has a price.</p>");
  } else if (n.unpriced === null) {
    parts.push("<p>How many of them have a price is not known.</p>");
  } else if (gap > 0) {
    parts.push(datum(n.split ? "No price for the model" : "Without a value", h9Num(gap), "t-warn"));
    if (n.models.length) parts.push(`<ul class="included-models">${n.models.map(([name, count]) => `<li><span>${esc(name)}</span><b>${esc(includedCount(count, "event"))}</b></li>`).join("")}</ul>`);
    parts.push(`<p>Their tokens are counted. The API value leaves them out.${n.split ? "" : " A price or part of the token counts is missing."}</p>`);
    if (apiHas("refresh_pricing") && !state.demo) {
      // Only an answer from the sync server names this computer, and that server priced it.
      if (state.report.localMachineId && state.report.scope !== "local-fallback") parts.push("<p>Your sync server prices these figures, so they can stay the same after a refresh here.</p>");
      parts.push(includedFix("prices", "Refresh pricing", state.pricingRefreshBusy && "Refreshing…"));
    }
  } else {
    parts.push("<p>The others have incomplete token counts.</p>");
  }
  const age = h9Finite(state.report.hubCacheAgeSeconds);
  if (state.report.hubCached) parts.push(`<p>These figures are a saved copy from your sync server${age === null ? "" : `, read ${diagAgoText(age)} ago`}.</p>`);
  return includedPart("Recorded events", parts.join(""));
}

function includedTokensHtml(n) {
  if (!n || n.events === 0) return "";
  let body;
  if (n.long) {
    body = "<p>This range does not count them separately. Choose Today, 7 days, Month or All to see them.</p>";
  } else if (n.split ? n.incomplete === 0 : n.telemetry === true) {
    body = "<p>None found among the recorded events.</p>";
  } else if (!n.split && n.telemetry !== false) {
    body = "<p>Not known for this selection.</p>";
  } else {
    const unvalued = n.split && n.unpriced !== null ? n.unpriced - n.pending : 0;
    body = (n.split ? datum("Events", h9Num(n.incomplete), "t-warn") : "") +
      `<p>${n.split ? "" : "Some events have them. How many is not known. "}Part of their token counts is missing, so the real usage may be higher.${unvalued > 0 ? ` ${includedCount(unvalued, "event")} could not be given a price because of this.` : ""} Refreshing pricing cannot restore the counts.</p>`;
    if (includedHere() && apiHas("get_usage_coverage") && !state.demo) body += includedFix("counted", "See the last 7 days");
  }
  return includedPart("Incomplete token counts", body);
}

function includedComputersHtml() {
  const data = state.report;
  const settings = cardActions(cardAction("settings:computers", "Open Computers", "quiet"));
  if (data.scope === "local-fallback") {
    return includedPart("Computers", `<p class="t-warn">${esc(data.warning || "Only this computer is counted. Your other computers could not be read.")}</p>${settings}`);
  }
  const computers = machinesInReport(data);
  const away = computers.filter(m => m.online !== true);
  if (!computers.length) return includedPart("Computers", "<p>Could not check which computers are online.</p>");
  if (!away.length) return includedPart("Computers", "<p>No computer in this view is offline.</p>");
  const offline = away.some(m => m.online === false);
  return includedPart(offline ? "Offline computers" : "Computers", away.map(m => m.online === false
    ? datum(m.name || m.id, m.lastSeenAt ? "Last seen " + fmtDiagTimestamp(m.lastSeenAt) : "Never seen", "t-warn")
    : datum(m.name || m.id, "Not known")).join("") +
    (offline ? `<p>Usage since then may be missing. It is added when the computer syncs again.</p>${settings}` : ""));
}

/* Sources and waiting events are read on this computer only. */
function includedHere() {
  return state.machine === "all" || state.report?.scope === "local-fallback" || state.machine === (state.report?.localMachineId || "local");
}

function includedSourcesHtml() {
  const again = label => includedFix("check", label);
  let body;
  if (!includedHere()) {
    body = "<p>Not shown for another computer. Open myBurnRate there to check its sources and what waits to sync.</p>";
  } else if (included.status === "checking") {
    body = '<p role="status">Checking…</p>';
  } else if (!included.freshness) {
    body = "<p>Could not check.</p>" + again("Try again");
  } else {
    const issues = included.freshness.issues.filter(i => i.kind === "source" || i.kind === "ingest");
    const bad = issues.filter(i => i.severity !== "info");
    const fixes = new Map();
    for (const issue of bad) {
      const api = diagApiSourceKey(issue.key);
      if (issue.kind === "ingest") {
        if (apiHas("restart_service")) fixes.set("restart", ["Restart service", state.restartingService && "Restarting…"]);
      } else if (api && /rejected|did not accept|401|403|auth/i.test(String(issue.detail || ""))) {
        fixes.set("key:" + api, [`Update ${diagDisplayName(api)} key`]);
      } else {
        fixes.set("sources", ["Open Sources"]);
      }
    }
    const words = { failed: "Failed", stale: "Out of date", stalled: "Stopped" };
    body = bad.map(i => datum(diagDisplayName(i.short || i.name || i.key), words[i.state] || i.state || "Needs a look", "t-warn") +
      `<p>${esc(i.detail)}${h9Finite(i.ageSeconds) === null ? "" : ` Last read ${diagAgoText(i.ageSeconds)} ago.`}</p>`).join("") +
      [...fixes].map(([what, [label, busy]]) => includedFix(what, label, busy)).join("");
    // The first read after a start hides sources that look old, so nothing can be said about them yet.
    if (issues.length > bad.length) body += "<p>Still reading your tools after the service started.</p>" + again("Check again");
    else if (!bad.length) body = "<p>No source failed or is out of date.</p>";
    if (state.tool !== "all") body += "<p>This lists every tool, not only the selected one.</p>";
  }
  return includedPart(includedHere() ? "Sources on this computer" : "Sources and sync", body);
}

function includedSyncHtml() {
  const sync = state.report.sync;
  if (state.demo || (sync && sync.role !== "spoke")) return "";
  const issues = (included.freshness?.issues || []).filter(i => i.kind === "sync");
  const hub = issues.find(i => i.key === "hub");
  const stuck = !!(hub || sync?.failing || sync?.circuitOpen || sync?.lastError);
  if (!includedHere() && !stuck) return "";
  if (!sync) return includedPart("Waiting to sync", "<p>Could not check.</p>");
  const waiting = h9Finite(sync.pendingEvents);
  const rejected = sync.lastError === "hub_rejected";
  const parts = [datum("Events on this computer", waiting === null ? "Not known" : waiting === 0 ? "None found" : h9Num(waiting) + (sync.pendingEventsCapped ? "+" : ""), stuck ? "t-warn" : "")];
  if (waiting > 0) {
    parts.push(state.report.scope === "local-fallback" ? "<p>They are in this total. Your other computers do not see them yet.</p>"
      : "<p>From any period. They join the totals after the next sync.</p>");
  }
  if (stuck) {
    parts.push(`<p>${esc(hub?.detail || (rejected ? "This computer was signed out of sync. Sign in again to continue."
      : "This computer could not reach your sync server. Your usage is saved here and will sync later."))}</p>`);
    if (rejected) parts.push(includedFix("signin", "Sign in again"));
    else if (apiHas("trigger_sync")) parts.push(includedFix("sync", "Sync now", state.syncTrigger.busy && "Syncing…"));
  }
  for (const issue of issues) {
    if (issue.key === "hub-upgrade" || issue.key === "hub-recovery") parts.push(`<p class="t-warn">${esc(issue.detail)}</p>`);
  }
  return includedPart("Waiting to sync", parts.join(""));
}

function includedView() {
  const data = state.report;
  const put = id => document.getElementById(id).textContent;
  const sub = [put("heroTitle"), data?.scope === "local-fallback" ? "This computer only" : put("scopeLabel"), state.tool === "all" ? "" : reportToolName()].filter(Boolean).join(" · ");
  let body;
  if (!data) {
    body = "<p>Your usage has not loaded yet.</p>";
  } else if (data.scope === "unavailable") {
    body = `<p class="t-warn">${esc(data.warning || "This computer’s usage could not be read.")}</p>` + includedSyncHtml();
  } else {
    const numbers = includedNumbers();
    body = includedEventsHtml(numbers) + includedTokensHtml(numbers) + includedComputersHtml() + includedSourcesHtml() + includedSyncHtml();
  }
  return { title: "What’s included?", sub, body: `${body}<p class="included-limit">This covers recorded usage only. It cannot show usage that was never read.</p>${cardActions(cardAction("close", "Done"))}` };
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
    else if (name === "sources") openSettings("sources");
    else if (name === "counted") window.openDiagnostics({ coverage: true, from: "includedBtn" });
    return;
  }
  await here(button);
  if (card.live !== includedView) return;
  if (name !== "prices") readIncludedSources();
  refreshCard();
}
document.getElementById("includedBtn").addEventListener("click", openIncluded);
