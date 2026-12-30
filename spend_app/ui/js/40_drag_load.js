/* Keep every tool in its original layout slot until the pointer is released. */
const dragState = {
  pointerId: null, item: null, row: null, active: false, pendingRender: false,
  startX: 0, startY: 0, startScroll: 0, grabX: 0, grabY: 0, lastClientX: 0, lastClientY: 0, before: null, autoScrollRaf: 0,
  moved: false, width: 0, height: 0
};

let orderWrite = Promise.resolve();
let savedOrder = null;

function saveProviderOrder(order) {
  // Serialize quick keyboard moves. Only the latest failed write rolls the UI back.
  if (savedOrder === null) savedOrder = state.providerOrder;
  state.providerOrder = order;
  orderWrite = orderWrite.then(async () => {
    try {
      const res = apiHas("save_provider_order") && await window.pywebview.api.save_provider_order(order);
      if (!res?.ok) throw new Error();
      savedOrder = Array.isArray(res.providerOrder) ? res.providerOrder : order;
      if (state.providerOrder === order) state.providerOrder = savedOrder;
      return true;
    } catch {
      if (state.providerOrder === order) {
        state.providerOrder = savedOrder;
        if (state.report) renderLimits(getNormalizedProviders(state.report));
        renderGeneralTabIfOpen();
        showToast("Could not save provider order. Try again.");
        announce("Provider order could not be saved.");
      }
      return false;
    }
  });
  return orderWrite;
}

// A provider missing from a shorter report still owns its previous slot.
// Remember automatic slots too, in case the first reorder is in a short list.
function mergeProviderOrder(previous, keys) {
  const visible = new Set(keys);
  let index = 0;
  const order = [...new Set(previous)].map(key => visible.has(key) ? keys[index++] : key);
  return order.concat(keys.slice(index));
}

/* Only the tools in the grid moved. Those with a timeline above keep their place in the saved order. */
function commitProviderOrder(list) {
  const keys = Array.from(list.querySelectorAll(".provider-item"), item => item.dataset.key);
  const order = mergeProviderOrder(list._knownOrder || state.providerOrder, keys);
  if (list._limitsMarkup) list._limitsMarkup.sort((a, b) => keys.indexOf(a.id) - keys.indexOf(b.id));
  forecast.tools.sort((a, b) => order.indexOf(a.key) - order.indexOf(b.key));
  list._knownOrder = order;
  saveProviderOrder(order);
}

function stopProviderMotion(item) {
  for (const motion of item.getAnimations()) {
    if (motion.id === "provider-move") motion.cancel();
  }
}

function settleProvider(item, x, y) {
  if (Math.abs(x) + Math.abs(y) < 1 || prefersReducedMotion()) return;
  item.animate([{ translate: x + "px " + y + "px" }, { translate: "0 0" }],
    { id: "provider-move", duration: 165, easing: "ease-out" });
}

function moveProvider(item, before, keyboard = false) {
  const list = item.parentElement;
  const row = item.querySelector(".provider-row");
  const items = Array.from(list.querySelectorAll(".provider-item"));
  const animate = !prefersReducedMotion();
  const old = animate ? items.map(el => el.getBoundingClientRect()) : [];
  for (const el of items) stopProviderMotion(el);
  item.style.translate = "";
  if (list.moveBefore) list.moveBefore(item, before);
  else list.insertBefore(item, before);
  commitProviderOrder(list);
  if (keyboard || document.activeElement === document.body) row.focus({ preventScroll: true });
  if (keyboard) row.scrollIntoView({ block: "nearest", behavior: "instant" });
  if (animate) {
    const next = items.map(el => el.getBoundingClientRect());
    items.forEach((el, i) => settleProvider(el, old[i].left - next[i].left, old[i].top - next[i].top));
  }
  const position = Array.from(list.querySelectorAll(".provider-item")).indexOf(item) + 1;
  announce(spokenProvider(item) + " moved to position " + position + " of " + items.length);
}

function spokenProvider(item) {
  return toolByKey(item.dataset.key)?.label || "Provider";
}

function bindProviderInteractions() {
  const list = document.getElementById("providerList");
  let scroller = scrollRoot("limits");

  list.addEventListener("keydown", e => {
    if (!e.altKey || !["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const row = e.target.closest(".provider-row");
    if (!row) return;
    e.preventDefault();
    if (dragState.pointerId !== null) return;
    const up = e.key === "ArrowUp" || e.key === "ArrowLeft";
    const item = row.closest(".provider-item");
    const neighbor = up ? item.previousElementSibling : item.nextElementSibling;
    if (neighbor) {
      moveProvider(item, up ? neighbor : neighbor.nextElementSibling, true);
    } else {
      announce(`${spokenProvider(item)} is already ${up ? "first" : "last"}`);
    }
  });

  list.addEventListener("click", e => {
    const row = e.target.closest(".provider-row");
    if (!row) return;
    if (state.suppressNextClick && e.detail) {
      state.suppressNextClick = false;
      e.preventDefault();
      return;
    }
    openToolCard(row.dataset.rowKey);
  });

  list.addEventListener("pointerdown", e => {
    if (dragState.pointerId !== null || e.button !== 0 || !e.isPrimary) return;
    state.suppressNextClick = false;
    if (e.pointerType === "touch") return;
    const row = e.target.closest(".provider-row");
    if (!row) return;
    const item = row.closest(".provider-item");
    scroller = scrollRoot("limits");
    // Preserve the grab point even when catching an in-flight drop.
    const held = item.getBoundingClientRect();
    Object.assign(dragState, { pointerId: e.pointerId, row, item, grabX: e.clientX - held.left, grabY: e.clientY - held.top,
      moved: false, width: window.innerWidth, height: window.innerHeight, startX: e.clientX, startScroll: scroller.scrollTop,
      startY: e.clientY, lastClientX: e.clientX, lastClientY: e.clientY, before: item.nextElementSibling });
    if (e.isTrusted) row.setPointerCapture(e.pointerId);
  });

  function updateDraggedPosition() {
    const { item, lastClientX, lastClientY, grabX, grabY } = dragState;
    const box = list.getBoundingClientRect();
    const others = Array.from(list.children).filter(el => el !== item);
    const last = list.lastElementChild;
    // Keep the held tool inside the grid. Otherwise a transformed last row
    // increases scrollHeight and keeps the edge scroller running indefinitely.
    const top = Math.max(0, Math.min(lastClientY - box.top - grabY, last.offsetTop + last.offsetHeight - item.offsetHeight));
    const left = Math.max(0, Math.min(lastClientX - box.left - grabX, list.clientWidth - item.offsetWidth));
    const x = left + item.offsetWidth / 2;
    const y = top + item.offsetHeight / 2;
    // Layout offsets stay fixed, independent of grab point and animation.
    const before = others.find(el => y < el.offsetTop ||
      (y < el.offsetTop + el.offsetHeight && x < el.offsetLeft + el.offsetWidth / 2)) || null;
    dragState.before = before;
    if (before !== item.nextElementSibling) {
      const mark = before || others.at(-1);
      list.style.setProperty("--drop-x", (before ? mark.offsetLeft - 7 : mark.offsetLeft + mark.offsetWidth + 5) + "px");
      list.style.setProperty("--drop-y", mark.offsetTop + "px");
      list.style.setProperty("--drop-h", mark.offsetHeight + "px");
      list.dataset.drop = "";
    } else {
      list.removeAttribute("data-drop");
    }
    item.style.translate = (left - item.offsetLeft) + "px " + (top - item.offsetTop) + "px";
  }

  function scrollAtEdge() {
    if (!dragState.active) return;
    if (!dragState.item.isConnected) {
      finishDrag(false);
      return;
    }
    const rect = scroller.getBoundingClientRect();
    const y = dragState.lastClientY;
    const speed = Math.min(0, y - rect.top - 44) + Math.max(0, y - rect.bottom + 44);
    if (speed) {
      scroller.scrollBy({ top: Math.sign(speed) * Math.min(12, Math.ceil(Math.abs(speed) / 6)), behavior: "instant" });
      updateDraggedPosition();
    }
    dragState.autoScrollRaf = requestAnimationFrame(scrollAtEdge);
  }

  // Side by side, Overview scrolls itself. Listen where both kinds of scrolling pass.
  document.getElementById("appShell").addEventListener("scroll", () => {
    if (dragState.active) updateDraggedPosition();
    else if (dragState.pointerId !== null && scroller.scrollTop !== dragState.startScroll) dragState.moved = true;
  }, { passive: true, capture: true });

  function track(e) {
    if (dragState.pointerId !== e.pointerId) return;
    if (!dragState.item.isConnected || (e.type === "pointermove" && e.pointerType === "mouse" && !(e.buttons & 1))) {
      finishDrag(false);
      return;
    }
    if (!dragState.active) {
      if (Math.max(Math.abs(e.clientX - dragState.startX), Math.abs(e.clientY - dragState.startY)) < 6) return;
      stopProviderMotion(dragState.item);
      dragState.active = true;
      document.body.classList.add("dragging-active");
      dragState.item.classList.add("dragging");
      if (apiHas("set_ui_busy")) window.pywebview.api.set_ui_busy(true);
      dragState.autoScrollRaf = requestAnimationFrame(scrollAtEdge);
    }
    dragState.lastClientX = e.clientX;
    dragState.lastClientY = e.clientY;
    updateDraggedPosition();
  }

  function finishDrag(commit) {
    if (dragState.pointerId === null) return;
    const { item, row, pointerId, before, active } = dragState;
    state.suppressNextClick = active || !commit || dragState.moved || scroller.scrollTop !== dragState.startScroll;
    const hadPendingRender = dragState.pendingRender;
    cancelAnimationFrame(dragState.autoScrollRaf);
    Object.assign(dragState, { pointerId: null, item: null, row: null, before: null,
      active: false, pendingRender: false, autoScrollRaf: 0 });
    if (row.hasPointerCapture(pointerId)) row.releasePointerCapture(pointerId);
    if (active) {
      document.body.classList.remove("dragging-active");
      list.removeAttribute("data-drop");
      for (const name of ["--drop-x", "--drop-y", "--drop-h"]) list.style.removeProperty(name);
      item.classList.remove("dragging");
      if (!item.isConnected) {
        commit = false;
      }
      if (commit && before !== item.nextElementSibling) {
        moveProvider(item, before);
      } else {
        const from = item.getBoundingClientRect();
        item.style.translate = "";
        const to = item.getBoundingClientRect();
        if (item.isConnected) settleProvider(item, from.left - to.left, from.top - to.top);
        if (!commit) announce("Reorder canceled");
      }
      syncUiBusy();
    }
    function flushPendingRender() {
      if (state.report) renderReport(state.report);
    }
    // Let an ordinary click open the tool before replacing its row.
    if (hadPendingRender) setTimeout(flushPendingRender, 0);
  }

  // A layout change can move the whole list to another column while held.
  const resized = () => dragState.width !== window.innerWidth || dragState.height !== window.innerHeight;
  window.addEventListener("resize", () => {
    if (dragState.pointerId !== null && resized()) finishDrag(false);
  });
  window.addEventListener("pointermove", track);
  window.addEventListener("pointerup", e => {
    if (e.pointerId !== dragState.pointerId) return;
    if (resized()) return finishDrag(false);
    track(e);
    finishDrag(true);
  });
  const cancel = e => { if (e.pointerId === dragState.pointerId) finishDrag(false); };
  window.addEventListener("pointercancel", cancel);
  list.addEventListener("lostpointercapture", cancel);
  window.addEventListener("blur", () => finishDrag(false));
  document.addEventListener("visibilitychange", () => { if (document.hidden) finishDrag(false); });
  window.addEventListener("keydown", e => {
    if (e.key !== "Escape" || dragState.pointerId === null) return;
    e.preventDefault();
    e.stopPropagation();
    finishDrag(false);
  }, true);
}

function showUsageFailure(res) {
  const fallback = "Could not refresh usage";
  const parts = loadErrorParts(res, fallback);
  showLoadError(res, fallback);
  if (upgradeStateLatched()) return;
  if (state.h9View === "detail" && !state.h9EntityData) {
    setH9DetailStatus("Could not load this computer’s usage. ");
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "btn-secondary";
    retry.textContent = "Retry";
    retry.addEventListener("click", () => {
      setH9DetailStatus("Loading detail…");
      loadUsage(false, { fromSwitch: true });
    });
    document.getElementById("h9DetailStatus").append(retry);
  }
  // On a first start the banner and the screen below it already say so.
  if (state.report) showToast(res?.error || fallback);
  paintStatus("Unavailable", true);
  if (state.report && state.report.scope !== "unavailable") {
    // The last figures stay up, so say how old they are now.
    document.getElementById("heroMeta").textContent = heroMetaText(state.report);
    if (dragState.pointerId === null) renderChart();
  }
  showFirstLoadFailure(parts.code || "");
}

function showFirstLoadFailure(code = "") {
  if (state.report) return;
  const heroSection = document.getElementById("heroSection");
  heroSection.classList.remove("is-loading");
  heroSection.classList.add("is-failed");
  heroSection.removeAttribute("aria-busy");
  document.getElementById("heroValue").textContent = "Unavailable";
  document.getElementById("heroTokens").textContent = "Usage could not be loaded";
  document.getElementById("heroTokensContext").textContent = "";
  const list = document.getElementById("providerList");
  if (list.querySelector(".limits-skel")) {
    list.replaceChildren();
    list._limitsMarkup = null;
  }
  const heroMeta = document.getElementById("heroMeta");
  // The banner on every page has the reason, and Restart when the service is down.
  const stopped = code === "APP-901";
  heroMeta.textContent = stopped ? "The background service is not running." : "Press refresh to try again";
  sayOverview("Usage could not be loaded", stopped
    ? "Usage that was already recorded is safe. It shows here again once the service runs."
    : `<button class="btn-secondary recovery-btn" type="button" data-do="reload">Try again</button> ${logsButtonHtml()}`);
}

let usageRequest = 0;
let usageInFlight = 0;
const USAGE_CACHE_TTL_MS = 20000;
const usageReportCache = new Map();
let usageScopeChanging = false;
let usageViewEpoch = null;
let previewTimer = 0;
let previewRunning = false;
let previewGeneration = 0;
let preferredPreview = null;
const PREVIEW_IDLE_MS = 45000;
let lastViewActivity = Date.now();

function resumeRangePreviews() {
  const wasIdle = Date.now() - lastViewActivity >= PREVIEW_IDLE_MS;
  lastViewActivity = Date.now();
  if (wasIdle) scheduleRangePreviews();
}

document.addEventListener("pointerenter", resumeRangePreviews);
document.addEventListener("pointerdown", resumeRangePreviews);
document.addEventListener("keydown", resumeRangePreviews);

// Never put a cached value from a different computer or period under the
// selected controls. Keep those controls available even when a read fails.
function showReportChange(phase = "") {
  const notice = document.getElementById("reportNotice");
  const retry = document.getElementById("retryReport");
  const stack = document.getElementById("sectionStack");
  const loading = phase === "loading";
  const wasRetrying = document.activeElement === retry;
  usageScopeChanging = !!phase;
  if (phase && state.settingsOpen && state.settingsTab === "plans") refreshPlanBadges();
  stack.classList.toggle("is-changing-report", usageScopeChanging);
  stack.classList.toggle("is-changing-computer", usageScopeChanging &&
    (state.report?.scope === "unavailable" || (state.report?.machine ?? "all") !== state.machine));
  notice.hidden = !phase;
  notice.dataset.loading = String(loading);
  retry.hidden = !phase || loading;
  if (wasRetrying) document.getElementById("refreshBtn").focus({ preventScroll: true });
  if (!phase) return;
  const period = { today: "Today", week: "Last 7 days", month: "This month", all: "All time" }[state.period];
  const computer = state.machine === "all" ? "All computers" :
    state.report?.machines?.find(m => m.id === state.machine)?.name || "Selected computer";
  document.getElementById("scopeLabel").textContent = computer;
  document.getElementById("scopeBtn").title = "Computer scope · " + computer;
  document.getElementById("reportMessage").textContent =
    (loading ? "Loading usage" : "Usage unavailable") + " · " + period + " · " + computer;
  renderPlans();
}

document.getElementById("retryReport").addEventListener("click", () => {
  loadUsage(false, { fromSwitch: true });
});

function rememberClientView(cache, key, entry) {
  cache.delete(key);
  cache.set(key, entry);
  while (cache.size > 12) cache.delete(cache.keys().next().value);
}

function setHeroSwitching(active) {
  const hero = document.getElementById("heroSection");
  if (!hero) return;
  hero.classList.toggle("is-switching", !!active);
  if (active) hero.setAttribute("aria-busy", "true");
  else if (!hero.classList.contains("is-loading")) hero.removeAttribute("aria-busy");
}

function discardRangePreviews() {
  clearTimeout(previewTimer);
  preferredPreview = null;
  previewGeneration++;
  usageReportCache.clear();
  if (typeof h9SummaryCache !== "undefined") h9SummaryCache.clear();
}

function clearClientViewCaches() {
  delete document.getElementById("providerList")._knownOrder;
  planBook.at = runsBook.at = changesBook.at = 0;
  discardRangePreviews();
  state.h9Request++;
  state.h9Deferred = true;
}

// After the selected report has painted, fill the same short-lived caches
// one range at a time. A click always starts its own authoritative refresh.
function scheduleRangePreviews() {
  if (usageViewEpoch == null || !apiHas("preview_range") || document.hidden || !viewShown("spend")) return;
  clearTimeout(previewTimer);
  const generation = previewGeneration;
  const machine = state.machine || "all";
  const request = usageRequest;
  const idle = () => generation === previewGeneration && request === usageRequest &&
    Date.now() - lastViewActivity < PREVIEW_IDLE_MS &&
    !document.hidden && !usageInFlight && !state.h9InFlight && !usageScopeChanging &&
    !state.settingsOpen && !state.diagnosticsOpen && !upgradeStateLatched() &&
    state.h9View !== "detail" && (state.machine || "all") === machine &&
    state.report?.sync?.role === "spoke" && !state.report.sync.failing &&
    !state.report.hubCached && ["all-computers", "computer"].includes(state.report.scope);
  previewTimer = window.setTimeout(async () => {
    if (previewRunning || !idle()) return;
    previewRunning = true;
    try {
      const periods = ["today", "week", "month", "all"];
      const queue = periods.map(period => [period, false]);
      queue.push(...periods.map(period => [h9WindowForPeriod(period), true]));
      // A tab change or resize can hide Spend. Keep a valid reply already in flight,
      // but start no more reads until the range controls are visible again.
      while (idle() && viewShown("spend") && (preferredPreview || queue.length)) {
        const [range, summary] = preferredPreview ? [preferredPreview, true] : queue.shift();
        preferredPreview = null;
        if (summary ? range === state.analyticsWindow || state.tool !== "all" : range === state.period) continue;
        const cache = summary ? h9SummaryCache : usageReportCache;
        const key = summary ? h9ScopeKey(range) : JSON.stringify([range, machine]);
        const previous = cache.get(key);
        if (previous && Date.now() - previous.at < 14000) continue;
        const started = Date.now();
        const data = await window.pywebview.api.preview_range(usageViewEpoch, machine, range, summary);
        if (!idle() || !data?.[summary ? "summary" : "report"]) return;
        // Never extend the lifetime of the supporting quota readings.
        const ttl = summary ? H9_SUMMARY_CACHE_TTL_MS : USAGE_CACHE_TTL_MS;
        const at = Math.min(started, Date.now() - ttl + (data.ttlMs ?? ttl));
        if (cache.get(key) === previous) rememberClientView(cache, key, { at, ...data });
      }
    } catch {
      // Optional previews never change the displayed report or its error state.
    } finally {
      previewRunning = false;
    }
  }, preferredPreview ? 80 : 250);
}

async function loadUsage(restart = false, opts = {}) {
  if (opts.background && (usageInFlight > 0 || state.h9InFlight > 0)) return;
  if (restart) clearClientViewCaches();
  const request = ++usageRequest;
  const targetPeriod = state.period;
  const targetMachine = state.machine || "all";
  const cacheKey = JSON.stringify([targetPeriod, targetMachine]);
  const btn = document.getElementById("refreshBtn");
  if (!opts.background) btn.classList.add("spinning");
  if (usageScopeChanging && !opts.fromSwitch) showReportChange("loading");
  if (opts.fromSwitch && !restart) {
    showAnalysisNotice();
    if (state.h9SummaryScope !== h9ScopeKey()) document.getElementById("h9AnalyticsSection").hidden = true;
    const cached = usageReportCache.get(cacheKey);
    if (cached && (Date.now() - cached.at) < USAGE_CACHE_TTL_MS &&
        (cached.report.scope === "local-fallback") === (state.report?.scope === "local-fallback")) {
      if (usageScopeChanging) showReportChange();
      renderReport(cached.report);
      if (h9NeedsSummary()) paintCachedSummary(h9ScopeKey());
    } else {
      if (state.report) showReportChange("loading");
      setHeroSwitching(true);
    }
  }
  usageInFlight++;
  // While the first load waits for the tracker, ask the desktop whether it is really
  // upgrading the data (it has identified its own service and the stored schema is
  // behind). A slow spoke read is not an update, so never infer this from elapsed time.
  let startStatePoll = 0;
  if (!state.report && !opts.background && apiHas("service_start_state")) {
    const showStartState = async () => {
      let info = null;
      try {
        info = await window.pywebview.api.service_start_state();
      } catch (err) {
        return;
      }
      if (!info || !info.updating || state.report) return;
      const hero = document.getElementById("heroSection");
      const meta = document.getElementById("heroMeta");
      if (!hero || !meta) return;
      hero.classList.add("is-first-start");
      meta.textContent = "Updating your data — this happens once after an update.";
      sayOverview("Updating your data", "This happens once after an update.");
    };
    showStartState();
    startStatePoll = window.setInterval(showStartState, 1000);
  }
  try {
    if (apiAvailable()) {
      const res = await window.pywebview.api.fetch_usage(targetPeriod, targetMachine, restart, !!opts.fromSwitch);
      if (request !== usageRequest) return;
      if (res && res.ok && res.report) {
        const scope = res.report.scope;
        const localChanged = (scope === "local-fallback") !== (state.report?.scope === "local-fallback");
        const nextEpoch = res.viewEpoch ?? null;
        const accountChanged = usageViewEpoch !== nextEpoch;
        usageViewEpoch = nextEpoch;
        if (accountChanged || localChanged || scope === "unavailable") {
          // A spoke may lose or regain its hub between polls. Keep the
          // previous account's totals and tool list out of the local view.
          clearClientViewCaches();
          state.h9KnownTools = [];
          state.h9Summary = null;
          state.h9SummaryScope = null;
          state.h9Pinned = state.h9Hover = null;
          document.getElementById("h9AnalyticsSection").hidden = true;
          document.getElementById("toolFilterBtn").hidden = true;
          dropPlanReport();
          resetWorkloads();
          dropRuns(accountChanged);
          if (state.h9View === "detail") resetH9DetailData();
        }
        if (scope === "unavailable") {
          state.report = res.report;
          showReportChange("failed");
          if (state.h9View === "detail") closeH9Detail(false);
          clearUpgradeState();
          showLoadError({ error: res.report.warning || "This computer's usage is unavailable until your sync server is back." }, "Usage unavailable");
          paintStatus("Offline", true);
          return;
        }
        if (usageScopeChanging) showReportChange();
        reconcileCloudSync(res.report.sync);
        if (!document.hidden) rememberClientView(usageReportCache, cacheKey, { at: Date.now(), report: res.report });
        clearUpgradeState();
        renderReport(res.report);
        queueWeeklyReport(res.report);
        if (!wlWatch.restored && !document.hidden) wlRefreshRun();
        scheduleRangePreviews();
        checkSuggestedPlan();
        if (state.diagnosticsOpen) {
          state.h9Deferred = true;
          if (!opts.refreshDiagnostics) loadDiagnostics(true);
        } else if (state.h9View === "detail" && state.h9Entity) {
          loadH9Detail(restart);
        } else if (h9NeedsSummary()) {
          const summary = loadH9Analytics(false, { fromSwitch: !!opts.fromSwitch });
          if (opts.restoreSpendScroll != null) {
            // A new period hides the old stack until both reports are ready.
            // Restoring earlier clamps the scroll position to the loading screen.
            await summary;
            if (request === usageRequest && state.h9View === "overview" && viewShown("spend")) {
              h9JumpScroll(scrollRoot("spend"), opts.restoreSpendScroll);
            }
          }
        } else {
          showAnalysisNotice();
          state.h9Deferred = true;
        }
      } else {
        showUsageFailure(res);
      }
    }
  } catch (err) {
    if (request !== usageRequest) return;
    showUsageFailure(null);
  } finally {
    if (startStatePoll) window.clearInterval(startStatePoll);
    usageInFlight = Math.max(0, usageInFlight - 1);
    if (request === usageRequest) {
      if (usageScopeChanging) {
        if (upgradeStateLatched()) document.getElementById("reportNotice").hidden = true;
        else showReportChange("failed");
      }
      btn.classList.remove("spinning");
    }
    if (!usageInFlight && !state.h9InFlight) setHeroSwitching(false);
  }
}
