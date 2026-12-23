/* ---------- Limits: one card per provider or profile, one level bar per limit ---------- */
const LIMIT_NAMES = {
  "5h": "5-hour",
  weekly: "Weekly",
  "weekly-fable": "Fable weekly",
  monthly: "Monthly",
  balance: "Balance",
};
const LIMIT_TAGS = { out: "Out of quota", soon: "About to run out", warn: "Dry before refill" };
function limitName(w) {
  const k = String(w.limitKey || "");
  if (LIMIT_NAMES[k]) return LIMIT_NAMES[k];
  if (k.startsWith("weekly-")) {
    const suffix = k.slice("weekly-".length).replace(/-/g, " ").trim();
    if (suffix) return suffix.replace(/\b\w/g, ch => ch.toUpperCase()) + " weekly";
  }
  return String(w.label || w.shortLabel || "Limit").replace(/\s+window$/i, "");
}

function hoursUntil(iso) {
  const ms = Date.parse(iso || "");
  return Number.isFinite(ms) ? (ms - Date.now()) / 3600000 : null;
}

/* Coarse spans for lane notes: 40m, 2h, 32h, 5d */
function fmtSpan(hours) {
  if (hours < 1 && Math.round(hours * 60) < 60) return `${Math.max(1, Math.round(hours * 60))}m`;
  if (hours < 1) return "1h";
  if (hours < 48) return `${Math.round(hours)}h`;
  return `${Math.round(hours / 24)}d`;
}

/* The forecast's verdict, or null when there is none (no forecast, a stale one, a state we do not know). */
function paceState(w) {
  const pace = w && w.pace && typeof w.pace === "object" ? w.pace : null;
  return pace && (pace.state === "tight" || pace.state === "dry" || pace.state === "safe") ? pace.state : null;
}

/* How old the reading behind a limit is. The service sends readingAge only for sources that say when a
   reading was taken (Claude's cached plan usage can be days old), so most limits have none. An age the
   service does not know stays unknown: it is never shown as a time. */
function readingAge(w) {
  const age = w && w.readingAge && typeof w.readingAge === "object" ? w.readingAge : null;
  if (!age) return null;
  const at = Date.parse(age.observedAt || "");
  if (age.state === "unknown" || !Number.isFinite(at)) {
    return { known: false, flagged: false, hours: null, span: "", text: "reading age unknown" };
  }
  const hours = Math.max(0, (Date.now() - at) / 3600000);
  const span = hours * 60 < 1 ? "just now" : `${fmtSpan(hours)} ago`;
  /* old_in_use: over a day old while the tool is being used, so the number is behind. The service decides;
     a younger reading is only ever given its age, because the cache often goes half an hour unrefreshed in use. */
  return { known: true, flagged: age.state === "old_in_use", hours, span, text: `last reading ${span}` };
}

/* The one age a card states: an old reading on a tool in use first, then an unknown age, then the oldest. */
function cardReadingAge(infos) {
  const ages = infos.filter(i => !i.muted && i.age).map(i => i.age);
  if (!ages.length) return null;
  const oldest = (list) => list.reduce((a, b) => (b.hours > a.hours ? b : a));
  const flagged = ages.filter(a => a.flagged);
  if (flagged.length) return oldest(flagged);
  return ages.find(a => !a.known) || oldest(ages);
}


function currentWindow(w) {
  const hours = hoursUntil(w.resetsAt);
  return !w.unavailable && !w.stale && (hours === null || hours > 0);
}

function currentUrgency(prov) {
  const ranked = prov.windows?.find(w => w.limitKey === prov.urgency?.limitKey);
  if (ranked && !currentWindow(ranked)) return "idle";
  return String(prov.urgency?.level || "");
}

/* What one limit has left now, or why there is no reading. */
function limitInfo(w) {
  const key = String(w.limitKey || "");
  if (!currentWindow(w) || finiteOrNull(w.remainingPct) === null) {
    return { key, muted: true, why: String(w.reason || "").trim() || "Awaiting reading", rem: null, age: null };
  }
  return { key, muted: false, why: "", rem: Math.max(0, Math.min(100, Number(w.remainingPct))), age: readingAge(w) };
}

function fundsRunwayText(prov, w) {
  const f = prov.fundsRunwayInfo;
  if (f && typeof f === "object") {
    if (f.state === "estimate" && Number.isFinite(Number(f.days))) return `runway ~${fmtSpan(Number(f.days) * 24)} at recent pace`;
    if (f.state === "learning") return "runway after a day of readings";
    if (f.state === "idle") return "no recent spend";
  }
  return (w && (w.runway || w.forecast)) || (prov.remaining && prov.remaining.summary) || "";
}

/* The provider's headline limit: the one the service ranked most urgent (urgency.limitKey, the same
   limit that orders the list and the edge tab); the least left when an older service names none. */
function headlineLimit(infos, prov) {
  const measured = infos.filter(i => !i.muted);
  if (!measured.length) return null;
  const key = String(prov.urgency?.limitKey || "");
  const named = key ? measured.find(i => i.key === key) : null;
  return named || measured.reduce((a, b) => (b.rem < a.rem ? b : a));
}

/* A plan check nobody has said yes to, or somebody has said no to, has not failed. The service's own line says where to turn it on. */
const NOT_ON = "Not on";
const unreadHead = why => /^(Waiting for your OK|Turned off)\b/.test(String(why || "")) ? NOT_ON : "—";

/* What a tool has left in a few words, and for a tool without limits the line that explains it. */
function cardSummary(prov, windows) {
  if (prov.quotaNote) return { head: unreadHead(prov.quotaNote), tone: "", sub: "", note: String(prov.quotaNote) };
  const rem = prov.remaining || {};
  const isBalance = (w) => currentWindow(w) && w.unit === "usd" && finiteOrNull(w.remainingUsd) !== null;
  const infos = windows.filter(w => !isBalance(w)).map(limitInfo);
  const head = headlineLimit(infos, prov);
  if (head) return { head: `${Math.round(head.rem)}% left`, rem: head.rem, tone: "", sub: "", note: "", age: cardReadingAge(infos) };
  const balWin = windows.find(isBalance);
  if (balWin) {
    const bal = Number(balWin.remainingUsd);
    return { head: `${fmtMoney(bal)} left`, tone: bal < 1 ? "is-soon" : "", sub: "Prepaid balance", note: "" };
  }
  if (infos.length) return { head: unreadHead(infos[0].why), tone: "", sub: infos[0].why, note: "" };
  if (rem.kind === "idle") return { head: "—", tone: "", sub: "", note: String(rem.summary || rem.headline || "").trim() || "Awaiting reading" };
  /* Usage-only provider: its own headline, and the explanation as a quiet note. */
  const text = String(prov.key || "").startsWith("opencode-provider:")
    ? "Usage recorded by OpenCode. No provider allowance is connected."
    : (rem.summary || "Pay as you go. No plan limit.");
  const sub = [rem.sub, fmtCountdown(rem.resetsAt)].filter(Boolean).join(" · ");
  return { head: rem.headline || "—", tone: rem.tone === "danger" ? "is-soon" : "", sub, note: text };
}

const finiteOrNull = (v) => (v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v))) ? Number(v) : null;

/* The service decides the order (provider.displayRank, 0 first) so this window and the tab can never drift apart.
   Without it (an older service) the service's own order stays; a saved custom order always wins. */
function orderProviders(providers) {
  if (state.providerOrder.length) {
    // Cached reports and replies already in flight can predate the last drop.
    const rank = new Map(state.providerOrder.map((key, i) => [key, i]));
    return [...providers].sort((a, b) =>
      (rank.get(a.key) ?? rank.size) - (rank.get(b.key) ?? rank.size));
  }
  const ranked = providers.length > 0 && providers.every(p => finiteOrNull(p.displayRank) !== null);
  return ranked ? [...providers].sort((a, b) => Number(a.displayRank) - Number(b.displayRank)) : providers;
}

/* Build the token ledger and the potentially long model list only on demand. */
function providerDrawerHtml(prov) {
  const burn = prov.burn || {};
  const creditMetered = !!burn.creditMetered;
  const dayValue = creditMetered ? burn.dayCredits : burn.dayTokens;
  const weekValue = creditMetered ? burn.weekCredits : burn.weekTokens;
  const models = Array.isArray(prov.models) ? prov.models : [];
  const creditDetail = prov.creditEvents
    ? [creditReading(prov), prov.tokens > 0 ? fmtTokens(prov.tokens) + " tokens" : ""].filter(Boolean).join(" · ")
    : "";
  const burnCells = [
    ["Today", dayValue],
    ...(!creditMetered && burn.hasSession ? [["5-hour", burn.sessionTokens, "5-hour window"]] : []),
    [burn.weekBasis === "window" ? "Weekly" : "7 days", weekValue, burn.weekBasis === "window" ? "Weekly window" : "Last 7 days"]
  ];
  const fmtBurn = (val) => val === null || val === undefined || val === "" ? "—" : creditMetered ? fmtCredits(val) : fmtTokens(val);
  const period = state.report?.period || state.period;
  const periodLabel = ({today: "Today", week: "Last 7 days", month: "This month", all: "All time"})[period] || "Selected period";
  const hasApiValue = prov.valueUsd !== null && prov.valueUsd !== undefined && Number(prov.valueUsd) > 0;
  const fallbackModels = Array.isArray(prov.fallbackModels) ? prov.fallbackModels : [];
  const fallbackPeriod = prov.fallbackPeriod ? String(prov.fallbackPeriod) : "Last 7 days";
  const periodHasUsage = models.length > 0 || Number(prov.tokens || 0) > 0 || hasApiValue;
  const hasBurnReading = (v) => v !== null && v !== undefined;
  const anyBurnReading = hasBurnReading(dayValue) || hasBurnReading(weekValue);
  const notUsedText = {today: "Not used today", week: "Not used in the last 7 days", month: "Not used this month", all: "No usage recorded yet"}[period] || "Not used in this period";
  /* A measured zero for the selected period says "not used"; a missing
     day or week reading (its report was never fetched) is no reading at
     all and must never be dressed up as a measured zero. */
  const selectedCellValue = period === "today" ? dayValue : period === "week" ? weekValue : null;
  const selectedMeasuredZero = (period === "today" || period === "week")
    ? hasBurnReading(selectedCellValue) && Number(selectedCellValue) === 0
    : anyBurnReading;
  const burnNote = !periodHasUsage && fallbackModels.length && hasBurnReading(dayValue) && Number(dayValue) === 0
    ? "Not used today"
    : !periodHasUsage && selectedMeasuredZero
      ? notUsedText
      : !hasBurnReading(dayValue) || !hasBurnReading(weekValue)
        ? "No reading available for this period"
        : "";
  const chips = [];
  if (Number(prov.tokens || 0) > 0) {
    chips.push(["Fresh input", prov.input], ["Cached input", prov.cached], ["Output", prov.output]);
    if (Number(prov.writes || 0) > 0) chips.push(["Cache writes", prov.writes]);
    if (prov.unclassified > 0) chips.push(["Unclassified", prov.unclassified, "Recorded tokens without an input or output category"]);
    if (prov.reasoning !== null && prov.reasoning !== undefined) chips.push(["Reasoning", prov.reasoning, "Reasoning tokens (included in output)"]);
  }

  const modelRowHtml = (m) => `
    <div class="model-row${m.credits != null ? " with-credits" : ""}">
      <span class="model-name" title="${esc(m.name || m.key || "Model")}">${esc(m.name || m.key || "Model")}</span>
      <span class="model-metrics">
        ${m.credits !== null && m.credits !== undefined
          ? `<span class="model-tok">${formatUnits(m.credits)} credits${m.tokens > 0 ? " · " + fmtTokens(m.tokens) + " tokens" : ""}</span><span class="model-val">${m.valueUsd == null ? "" : "≈ "}${esc(fmtMoney(m.valueUsd))}${m.complete === false && m.valueUsd != null ? "+" : ""}</span>`
          : `<span class="model-tok">${fmtTokens(m.tokens || 0)}</span><span class="model-val">${esc(fmtMoney(m.valueUsd))}${m.complete === false && m.valueUsd != null ? "+" : ""}</span>`}
      </span>
    </div>`;

  return `
    <div class="drawer-inner">
      <div>
        <div class="drawer-box">
          <div class="burn-section-label burn-first">${creditMetered ? "Credits used" : "Tokens recorded"}</div>
          <div class="drawer-burn-strip">
            ${burnCells.map(([lbl, val, full]) => `
              <div class="burn-stat" title="${esc(full || lbl)}${val == null ? "" : " · " + formatUnits(val) + (creditMetered ? " credits" : " tokens")}">
                <span class="burn-stat-lbl">${esc(lbl)}</span>
                <span class="burn-stat-val">${esc(fmtBurn(val))}</span>
              </div>
            `).join("")}
          </div>
          ${burnNote ? `<div class="burn-note">&#8212; ${esc(burnNote)}</div>` : ""}
          ${creditDetail ? `<div class="diag-note">${esc(periodLabel)} · ${esc(creditDetail)}</div>` : ""}
          ${(chips.length || hasApiValue) ? `
            <div class="burn-section-label">${esc(periodLabel)} breakdown</div>
            <div class="breakdown-box">
              ${chips.length ? `
                <div class="breakdown-grid">
                  ${chips.map(([lbl, v, tip]) => `
                    <div class="breakdown-cell"${tip ? ` title="${esc(tip)}"` : ""}>
                      <span class="breakdown-lbl">${esc(lbl)}</span>
                      <strong class="breakdown-val">${fmtTokens(v || 0)}</strong>
                    </div>
                  `).join("")}
                </div>
              ` : ""}
              ${hasApiValue ? `
                <div class="api-equivalent${chips.length ? " has-sep" : ""}">
                  <span>API equivalent (${esc(periodLabel)})</span>
                  <strong>${esc(fmtMoney(prov.valueUsd))}${prov.complete === false ? "+" : ""}</strong>
                </div>
              ` : ""}
            </div>
          ` : ""}
          ${models.length ? `
            <div class="model-rows">
              ${models.map(modelRowHtml).join("")}
            </div>
          ` : ""}
          ${!models.length && fallbackModels.length ? `
            <div class="burn-section-label">${esc(fallbackPeriod)}</div>
            <div class="model-rows">
              ${fallbackModels.map(modelRowHtml).join("")}
            </div>
          ` : ""}
        </div>
      </div>
    </div>`;
}

/* A failed refresh: the plain message and its code, with the last values kept and marked stale. */
function loadErrorParts(res, fallback) {
  const parts = h5NormalizeErr(res, fallback);
  if (!parts.code) {
    const m = parts.message.match(/\s*Error\s+([A-Z]{2,5}-\d{3})\s*$/);
    if (m) return { code: m[1], message: parts.message.slice(0, m.index).trim() };
  }
  return parts;
}

/* APP-904: a newer BURNRATE version upgraded the database. Nothing here is broken and
   no value is stale; the window only asks for a restart, in a plain neutral state.
   The state is latched: the service exits right after the handoff, so the next poll is
   a network error and must not replace this with a generic error banner. */
let upgradeStateMessage = null;

function upgradeStateLatched() {
  return upgradeStateMessage !== null;
}

function showUpgradeState(message) {
  upgradeStateMessage = String(message || "").trim() || "myBurnRate was updated — restart to continue.";
  const banner = document.getElementById("errorBanner");
  banner.classList.add("is-upgraded");
  banner.innerHTML = `<div class="err-banner-copy"><span>${esc(upgradeStateMessage)}</span></div>${apiHas("quit_app")
    ? '<button class="btn-secondary recovery-btn" type="button" data-do="quit" title="Then open it again">Quit now</button>' : ""}`;
  banner.hidden = false;
  document.getElementById("sectionStack").classList.remove("is-stale");
}

/* Only a live answer from the service (a newer BURNRATE is up) ends the restart state. */
function clearUpgradeState() {
  upgradeStateMessage = null;
}

function showLoadError(res, fallback) {
  const { code, message } = loadErrorParts(res, fallback);
  if (code === "APP-904") {
    showUpgradeState(message);
    return;
  }
  if (upgradeStateLatched()) return;
  const stale = !!state.report && !usageScopeChanging;
  const banner = document.getElementById("errorBanner");
  const restartBtn = code === "APP-901"
    ? `<div class="notice-actions"><button class="btn-secondary recovery-btn" id="errorRestartServiceBtn" type="button" data-recovery-action="restart_service">Restart service</button>${logsButtonHtml()}</div>`
    : "";
  banner.dataset.outage = "1";
  banner.classList.remove("is-upgraded");
  banner.innerHTML = `<div class="err-banner-copy"><span>${esc(message)}</span>${code ? `<code>${esc(code)}</code>` : ""}${stale ? `<small>Showing the last known values.</small>` : ""}</div>${restartBtn}`;
  banner.hidden = false;
  document.getElementById("sectionStack").classList.toggle("is-stale", stale);
}

function clearLoadError() {
  if (upgradeStateLatched()) return;
  const banner = document.getElementById("errorBanner");
  banner.hidden = true;
  banner.classList.remove("is-upgraded");
  document.getElementById("sectionStack").classList.remove("is-stale");
}

function renderLimits(providers) {
  if (dragState.active || dragState.pointerId !== null) {
    dragState.pendingRender = true;
    return;
  }
  const list = document.getElementById("providerList");
  const ordered = orderProviders(providers);
  const previousOrder = state.providerOrder.length ? state.providerOrder : list._knownOrder || [];
  list._knownOrder = mergeProviderOrder(previousOrder, ordered.map(p => String(p.key)));
  const now = Date.now();
  const names = ordered.map(prov => prov.name);
  renderForecast(ordered.map(prov => readTool(prov, cardSummary(prov, Array.isArray(prov.windows) ? prov.windows : []), now,
    names.indexOf(prov.name) !== names.lastIndexOf(prov.name))));
}

function renderWindowItem(w) {
  const current = currentWindow(w);
  const cd = current ? fmtCountdown(w.resetsAt) : "";
  const resetText = cd ? (cd === "resets soon" ? "Resets soon" : `Resets in ${cd}`) : "";
  let rightHtml = "";
  let usedText = "";
  let barPct = null;
  let barTone = "accent";

  if (current && w.unit === "usd" && w.remainingUsd !== null && w.remainingUsd !== undefined) {
    const bal = Number(w.remainingUsd);
    rightHtml = `${esc(fmtMoney(bal))} left`;
    barPct = bal >= 25 ? 100 : Math.max(8, (bal / 25) * 100);
    barTone = bal < 1 ? "danger" : bal < 5 ? "warn" : "mint";
  } else if (current && w.remainingPct !== null && w.remainingPct !== undefined) {
    const rem = Number(w.remainingPct);
    const used = Number(w.usedPct ?? (100 - rem));
    usedText = `${used.toFixed(0)}% used`;
    barPct = Math.max(0, Math.min(100, rem));
    barTone = rem <= 8 ? "danger" : rem <= 20 ? "warn" : "accent";
    rightHtml = w.unit === "credits" && finiteOrNull(w.remainingCredits) !== null
      ? `${esc(fmtCredits(w.remainingCredits))} cr left` : `${rem.toFixed(0)}% left`;
  } else {
    rightHtml = `<span class="used-muted">Awaiting reading</span>`;
  }

  const note = current ? w.runway || w.forecast || w.reason || "" : w.reason || "";
  const winTok = (current && w.windowTokens !== null && w.windowTokens !== undefined && w.windowTokens > 0)
    ? `${fmtTokens(w.windowTokens)} tok in window`
    : "";
  const combinedNote = [winTok, note].filter(Boolean).join(" · ");

  return `
    <div class="limit-row">
      <div class="limit-head">
        <span class="limit-title">
          ${esc(w.label || w.shortLabel)}
        </span>
        <span class="limit-val">${rightHtml}</span>
      </div>
      ${resetText || usedText ? `
        <div class="limit-meta">
          ${resetText ? `<span class="limit-reset">${esc(resetText)}</span>` : ""}
          ${usedText ? `<span class="limit-used">${esc(usedText)}</span>` : ""}
        </div>
      ` : ""}
      ${barPct !== null ? `
        <div class="limit-bar-track">
          <span class="limit-bar-fill tone-${barTone}" style="width:${barPct.toFixed(1)}%"></span>
        </div>
      ` : ""}
      ${combinedNote ? `<div class="limit-note">${esc(combinedNote)}</div>` : ""}
    </div>
  `;
}

function fmtMultiple(n) {
  return n >= 10 ? `${Math.round(n)}×` : `${n.toFixed(1)}×`;
}

/* Burn rate, cache hit and value vs plans. Unknown stays a dash, never a zero. */
function paintSummary(data) {
  const set = (id, text) => { const el = document.getElementById(id); if (el && el.textContent !== text) el.textContent = text; };
  const hourly = state.period === "today";
  const rate = data.rate || null;
  const perVal = rate ? (hourly ? rate.perHourUsd : rate.perDayUsd) : null;
  const rateKnown = perVal !== null && perVal !== undefined && Number.isFinite(Number(perVal));
  set("metricRate", rateKnown ? fmtMoney(Number(perVal)) + (rate.complete === false ? "+" : "") : "—");
  set("metricRateNote", hourly ? "per hour" : "per day");

  let cached = 0, fresh = 0, writes = 0;
  (data.tools || []).filter(t => !t.organization).forEach(t => {
    cached += Math.max(0, Number(t.cached || 0));
    fresh += Math.max(0, Number(t.input || 0));
    writes += Math.max(0, Number(t.writes || 0));
  });
  const prompt = cached + fresh + writes;
  const pct = Object.hasOwn(data.total || {}, "cacheReusePct")
    ? finiteOrNull(data.total.cacheReusePct)
    : prompt > 0 && !data.total?.unclassified ? cached / prompt * 100 : null;
  set("metricCache", pct === null ? "—" : Math.round(pct) + "%");
  set("metricCacheNote", data.total?.unclassified > 0 ? "of known input" : "of input");

  const plans = data.plans || null;
  if (state.machine !== "all" || data.scope === "local-fallback") {
    set("metricPlans", "—");
    set("metricPlansNote", "all computers");
  } else if (plans && plans.multiple !== null && plans.multiple !== undefined && Number.isFinite(Number(plans.multiple))) {
    set("metricPlans", fmtMultiple(Number(plans.multiple)) + (plans.basis === "lower_bound" ? "+" : ""));
    set("metricPlansNote", "of plan cost");
  } else {
    set("metricPlans", "—");
    set("metricPlansNote", plans?.reference?.events === 0 && plans.accruedUsd > 0 ? "no comparison"
      : plans && Number(plans.accruedUsd) === 0 ? "no plans set" : "no plan data");
  }
}

function setActiveViewTab(view) {
  const next = view === "spend" || view === "plans" ? view : "limits";
  const nav = document.getElementById("viewNavBar");
  const stack = document.getElementById("sectionStack");
  const idx = next === "spend" ? "1" : next === "plans" ? "2" : "0";
  if (nav) nav.dataset.idx = idx;
  const changed = stack && stack.dataset.activeView !== next;
  if (stack) stack.dataset.activeView = next;
  document.querySelectorAll("#viewNavBar .view-tab").forEach(btn => {
    const on = btn.dataset.view === next;
    btn.classList.toggle("active", on);
    if (on) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  // Side by side, choosing a view that is already there changes nothing on screen.
  if (layoutPanes() || (changed && panes.count === 1)) enterShownViews();
}

function updateGlanceBar(providers) {
  const badgeEl = document.getElementById("glanceUrgentBadge");
  if (!badgeEl) return;
  const urgent = (providers || []).filter(p => Object.hasOwn(LIMIT_TAGS, p.urgency?.level));
  if (urgent.length > 0) {
    const hasDanger = urgent.some(p => p.urgency.level === "out" || p.urgency.level === "soon");
    badgeEl.textContent = String(urgent.length);
    badgeEl.setAttribute("aria-label", urgent.length + " at risk");
    badgeEl.classList.toggle("is-warn", !hasDanger);
    badgeEl.hidden = false;
  } else {
    badgeEl.hidden = true;
  }
}

function renderNoticeBanner(data, providers = null) {
  const banner = document.getElementById("noticeBanner");
  if (!banner) return;
  const provList = Array.isArray(providers) ? providers : getNormalizedProviders(data || {});
  const notices = [];
  if (data && data.warning) notices.push(data.warning);
  if (data && data.organizationWarning) notices.push(data.organizationWarning);
  if (data && data.quotaStatus === "stale") notices.push("Could not refresh limits. Showing the last known readings.");
  if (data && data.quotaStatus === "unavailable" && provList.length) notices.push("Could not get your limits. Check your internet connection. It will try again by itself.");
  if (provList.some(t => t.organization)) {
    notices.push("Organization API feeds carry an Org API tag because they can overlap local tool sessions.");
  }
  const hasExplicitSync = !!(data && Object.prototype.hasOwnProperty.call(data, "sync"));
  const isStandaloneSync = hasExplicitSync && (
    !data.sync
    || (typeof data.sync === "object" && !!data.sync.role && data.sync.role !== "spoke")
  );
  let diagSyncChanged = false;
  if (isStandaloneSync) {
    if (state.diagnosticsData && state.diagnosticsData.freshness) {
      if (state.diagnosticsData.freshness.sync !== null) diagSyncChanged = true;
      state.diagnosticsData.freshness.sync = null;
      if (Array.isArray(state.diagnosticsData.freshness.issues)) {
        const beforeLen = state.diagnosticsData.freshness.issues.length;
        state.diagnosticsData.freshness.issues = state.diagnosticsData.freshness.issues.filter(
          item => !(item && item.kind === "sync" && item.key === "hub")
        );
        if (state.diagnosticsData.freshness.issues.length !== beforeLen) diagSyncChanged = true;
      }
    }
  } else if (data && data.sync && typeof data.sync === "object") {
    const liveErr = String(data.sync.lastError || data.sync.lastSyncError || "").trim();
    const liveHealthy = !liveErr && !data.sync.failing && !data.sync.circuitOpen;
    if (liveHealthy && state.diagnosticsData && state.diagnosticsData.freshness && state.diagnosticsData.freshness.sync) {
      const cachedSync = state.diagnosticsData.freshness.sync;
      cachedSync.lastError = null;
      cachedSync.failing = false;
      cachedSync.circuitOpen = false;
      cachedSync.nextRetrySeconds = null;
      if (data.sync.pendingEvents !== undefined) {
        cachedSync.pendingEvents = data.sync.pendingEvents;
        cachedSync.pendingEventsCapped = !!data.sync.pendingEventsCapped;
      }
      const syncTs = data.sync.lastSyncAt || data.sync.lastSuccessAt;
      if (syncTs) {
        cachedSync.lastSyncAt = syncTs;
        cachedSync.lastSuccessAt = syncTs;
        const parsedMs = Date.parse(String(syncTs));
        if (!Number.isNaN(parsedMs)) {
          cachedSync.ageSeconds = Math.max(0, Math.round((Date.now() - parsedMs) / 1000));
        }
      } else if (data.sync.ageSeconds !== undefined) {
        cachedSync.ageSeconds = data.sync.ageSeconds;
      }
      if (Array.isArray(state.diagnosticsData.freshness.issues)) {
        state.diagnosticsData.freshness.issues = state.diagnosticsData.freshness.issues.filter(
          item => !(item && item.kind === "sync" && item.key === "hub")
        );
      }
      diagSyncChanged = true;
    }
  }
  if (diagSyncChanged && state.diagnosticsOpen) {
    renderDiagnosticsView();
  }
  const spokeFallback = state.settingsData && state.settingsData.setup && state.settingsData.setup.spokeConfig;
  const syncMeta = hasExplicitSync
    ? (isStandaloneSync ? null : (data.sync || null))
    : ((state.diagnosticsData && state.diagnosticsData.freshness && state.diagnosticsData.freshness.sync)
      || (spokeFallback && spokeFallback.enabled ? spokeFallback : null)
      || null);
  const syncErrRaw = String((syncMeta && (syncMeta.lastError || syncMeta.lastSyncError)) || "").trim();
  const warningStr = String((data && data.warning) || "");
  const explicitUnreachable = syncErrRaw === "hub_unreachable"
    || syncErrRaw === "sync_failed"
    || !!(syncMeta && syncMeta.circuitOpen);
  // The generic fallback message mentions signing in even on a network outage.
  const isHubRejected = syncErrRaw === "hub_rejected";
  const isHubUnreachable = !isHubRejected && (
    explicitUnreachable || data?.hubCached || data?.scope === "local-fallback"
    || (!!warningStr && /until the hub reconnects|until your sync server is back|could not reach|reconnect your hub|check your sync server/i.test(warningStr))
  );
  if (isHubRejected && !(data && data.warning)) {
    notices.push("This computer was signed out of sync. Sign in again to continue.");
  } else if (isHubUnreachable && !(data && data.warning)) {
    notices.push(
      syncErrRaw === "sync_failed"
        ? "Sync failed. Your usage is saved here and will sync later."
        : `Could not reach ${syncServerName()}. Your usage is saved here and will sync later.`
    );
  }
  const badgesHtml = (isHubUnreachable && syncMeta)
    ? syncBackoffBadgeHtml(syncMeta)
    : "";
  const actionBtn = isHubRejected
    ? '<button class="btn-secondary recovery-btn" id="noticeSignInBtn" type="button" data-recovery-action="sign_in">Sign in again</button>'
    : isHubUnreachable
      ? '<button class="btn-secondary recovery-btn" id="noticeRetrySyncBtn" type="button" data-recovery-action="retry_sync">Retry sync now</button>'
      : "";
  if (actionBtn || badgesHtml) {
    banner.innerHTML = `<div class="notice-text">${esc(notices.join(" "))}</div>${badgesHtml}<div class="notice-actions">${actionBtn}</div>`;
  } else {
    banner.textContent = notices.join(" ");
  }
  banner.classList.toggle("visible", notices.length > 0 || !!actionBtn);
}

/* A damaged database was replaced: say so once, with what it means for the numbers. */
let recoveryNotice = null;
async function loadRecoveryNotice() {
  if (!apiHas("get_recovery_notice")) return;
  let res = null;
  try { res = await window.pywebview.api.get_recovery_notice(); } catch (err) { return; }
  if (!res?.ok) return;
  recoveryNotice = res.notice || null;
  paintRecoveryNotice();
}

function paintRecoveryNotice() {
  const banner = document.getElementById("recoveryNotice");
  banner.classList.toggle("visible", !!recoveryNotice);
  if (!recoveryNotice) return banner.replaceChildren();
  const { kind, backupAt, hasFile } = recoveryNotice;
  const made = Date.parse(backupAt || "");
  const from = Number.isFinite(made)
    ? `the backup from ${new Date(made).toLocaleString([], { month: "long", day: "numeric", hour: "numeric", minute: "2-digit" })}` : "a backup";
  const text = kind === "restored"
    ? `Your usage database was damaged. myBurnRate restored ${from} and is reading newer usage again. Check your plans and prices in Settings.`
    : `Your usage database was damaged and there was no usable backup, so myBurnRate started a new one. It is reading your tools' files again. Enter your plans and prices again in Settings.${hasFile ? " The damaged file was kept." : ""}`;
  banner.innerHTML = `<div class="notice-text">${esc(text)}</div><div class="notice-actions">
    <button class="btn-secondary recovery-btn" type="button" data-do="settings:plans">Open Settings</button>
    ${hasFile && kind !== "restored" ? '<button class="btn-secondary recovery-btn" type="button" data-do="recovery-file">Show the file</button>' : ""}
    <button class="btn-secondary recovery-btn" type="button" data-do="recovery-dismiss">Dismiss</button></div>`;
}

async function dismissRecoveryNotice() {
  const id = recoveryNotice?.id;
  let res = null;
  try { res = await window.pywebview.api.dismiss_recovery_notice(id); } catch (err) { res = null; }
  if (!res?.ok) return showToast(res?.error || "Could not save this choice.");
  recoveryNotice = null;
  paintRecoveryNotice();
  document.getElementById("refreshBtn").focus({ preventScroll: true });
}

async function showRecoveryFile() {
  let res = null;
  try { res = await window.pywebview.api.show_recovery_file(); } catch (err) { res = null; }
  if (!res?.ok) showToast(res?.error || "Could not open the folder.");
}

function renderReport(data) {
  const previous = state.report;
  const sameSelection = !previous || (previous.scope === data.scope && previous.period === data.period &&
    previous.machine === data.machine);
  state.report = data;
  clearLoadError();
  // Amounts from a custom range cannot be interpolated into a different
  // period. Show the new amount as soon as its headline changes.
  paintHeroText(data, sameSelection && !state.heroUsedSummary);
  state.heroUsedSummary = false;
  renderChart();

  const providers = getNormalizedProviders(data);
  const machines = data.machines || [];
  paintSummary(data);
  paintCashStrip(data);
  renderHudOps(data);

  renderNoticeBanner(data, providers);
  // Once per start of the service: that is when a damaged database is found.
  if (!previous || document.getElementById("errorBanner").dataset.outage) loadRecoveryNotice();
  delete document.getElementById("errorBanner").dataset.outage;

  let scopeName = data.scope === "local-fallback" ? "This computer" : "All computers";
  if (state.machine !== "all") {
    const found = machines.find(m => m.id === state.machine);
    scopeName = found ? (found.name || found.id) : "Selected computer";
  }
  document.getElementById("scopeLabel").textContent = scopeName;
  document.getElementById("scopeBtn").title = "Computer scope · " + scopeName;
  updateToolReset();
  if (!document.getElementById("pricingExplanation").hidden) paintPriceDisclosure();

  // Skip rebuilding DOM while holding or actively dragging so pointer state stays intact
  if (dragState.active || dragState.pointerId !== null) {
    dragState.pendingRender = true;
    // paintHeroText above wrote the whole period's total: put the selection's back.
    if ((state.tool && state.tool !== "all") || isMoreWindowActive()) h9SyncHeroFromFilter();
    return;
  }
  dragState.pendingRender = false;

  // Another period or computer was chosen, so there is usage to look at: setup no longer waits for its first.
  if (!sameSelection && providers.length) state.onboarding.pinned = false;
  if (providers.length && !state.onboarding.pinned) state.onboarding.seenUsage = true;
  const inSetup = setupShown();
  if (state.setupOpen && !inSetup) askBeforeOverview();
  setOnboardingChrome(inSetup);
  renderPlans();
  renderBreakdown();
  updateGlanceBar(providers);
  if ((state.tool && state.tool !== "all") || isMoreWindowActive()) h9SyncHeroFromFilter();
  if (inSetup) {
    renderOnboarding();
  } else {
    if (state.onboarding) state.onboarding.expanded = null;
    renderLimits(providers);
  }
  if (viewShown("spend")) {
    loadWhatIfRates();
    loadRuns();
  }
  if (viewShown("plans")) loadPlanReport();
  refreshCard();
}
