/* Smooth in-place expand/collapse without destroying DOM */
function toggleProviderByKey(key) {
  if (!key) return;
  const list = document.getElementById("providerList");
  const item = Array.from(list.querySelectorAll(".provider-item")).find(el => el.dataset.key === key);
  if (!item) return;
  const drawer = item.querySelector(".drawer-collapse");
  if (state.expandedTools.has(key)) {
    state.expandedTools.delete(key);
    item.classList.remove("open");
    // Let the height transition finish before releasing the breakdown.
    const clear = () => {
      if (item.classList.contains("open") || !item.isConnected) return;
      // A reorder can pause the collapse until the pointer is released.
      const motion = drawer.getAnimations().find(a => a.transitionProperty === "grid-template-rows");
      if (motion && motion.playState !== "finished") motion.finished.then(clear, () => {});
      else drawer.replaceChildren();
    };
    if (prefersReducedMotion()) clear();
    else setTimeout(clear, 300);
  } else {
    const provider = list._providersByKey?.get(key);
    if (!provider) return;
    state.expandedTools.add(key);
    drawer.innerHTML = providerDrawerHtml(provider);
    item.classList.add("open");
  }
  const row = item.querySelector(".provider-row");
  if (row) row.setAttribute("aria-expanded", String(state.expandedTools.has(key)));
  if (state.expandedTools.has(key)) {
    // A disclosure opened next to the dock can be completely below the fold.
    // Reveal the breakdown without moving its button out of view.
    requestAnimationFrame(() => {
      if (dragState.pointerId !== null || !item.isConnected || !item.classList.contains("open") || !item.getClientRects().length) return;
      const scroller = document.getElementById("scrollBody");
      const bounds = scroller.getBoundingClientRect();
      const box = item.querySelector(".drawer-box").getBoundingClientRect();
      const room = item.getBoundingClientRect().top - bounds.top - 8;
      const delta = Math.min(room, box.bottom - bounds.bottom + 16);
      if (delta > 1) scroller.scrollBy({ top: delta, behavior: prefersReducedMotion() ? "instant" : "smooth" });
    });
  }
}

/* Keep every card in its original layout slot until the pointer is released. */
const dragState = {
  pointerId: null, item: null, row: null, active: false, pendingRender: false,
  startX: 0, startY: 0, startScroll: 0, grabY: 0, lastClientY: 0, before: null, autoScrollRaf: 0,
  motions: [], moved: false, width: 0, height: 0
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

function commitProviderOrder(list) {
  list._limitsMarkup = null;
  const keys = Array.from(list.querySelectorAll(".provider-item"), item => item.dataset.key);
  saveProviderOrder(mergeProviderOrder(list._knownOrder || state.providerOrder, keys));
  list.classList.add("is-custom-order");
  applyProviderView();
}

function stopProviderMotion(item) {
  item.classList.remove("enter-anim");
  for (const motion of item.getAnimations()) {
    if (motion.id === "provider-move") motion.cancel();
  }
}

function settleProvider(item, distance) {
  if (Math.abs(distance) < 1 || prefersReducedMotion()) return;
  item.animate([{ translate: "0 " + distance + "px" }, { translate: "0 0" }],
    { id: "provider-move", duration: 165, easing: "ease-out" });
}

function moveProvider(item, before, keyboard = false) {
  const list = item.parentElement;
  const row = item.querySelector(".provider-row");
  const items = Array.from(list.querySelectorAll(".provider-item"));
  const animate = !prefersReducedMotion();
  const oldTops = animate ? items.map(el => el.getBoundingClientRect().top) : [];
  for (const el of items) stopProviderMotion(el);
  item.style.translate = "";
  if (list.moveBefore) list.moveBefore(item, before);
  else list.insertBefore(item, before);
  commitProviderOrder(list);
  if (keyboard || document.activeElement === document.body) row.focus({ preventScroll: true });
  if (keyboard) row.scrollIntoView({ block: "nearest", behavior: "instant" });
  if (animate) {
    const shift = items.map((el, i) => oldTops[i] - el.getBoundingClientRect().top);
    items.forEach((el, i) => settleProvider(el, shift[i]));
  }
  const position = Array.from(list.querySelectorAll(".provider-item")).indexOf(item) + 1;
  const name = [item.querySelector(".provider-name")?.textContent, item.querySelector(".pc-nameline .acct-tag")?.textContent]
    .map(t => (t || "").trim()).filter(Boolean).join(", ") || "Provider";
  announce(name + " moved to position " + position + " of " + items.length);
}

function bindProviderInteractions() {
  const list = document.getElementById("providerList");
  const scroller = document.getElementById("scrollBody");

  list.addEventListener("keydown", e => {
    if (!e.altKey || !["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const row = e.target.closest(".provider-row");
    if (!row) return;
    e.preventDefault();
    if (dragState.pointerId !== null) return;
    if (filteredProviders()) {
      announce("Show all providers to change their order");
      return;
    }
    const up = e.key === "ArrowUp" || e.key === "ArrowLeft";
    const item = row.closest(".provider-item");
    const neighbor = up ? item.previousElementSibling : item.nextElementSibling;
    if (neighbor?.classList.contains("provider-item")) {
      moveProvider(item, up ? neighbor : neighbor.nextElementSibling, true);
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
    toggleProviderByKey(row.dataset.rowKey);
  });

  list.addEventListener("pointerdown", e => {
    if (dragState.pointerId !== null || e.button !== 0 || !e.isPrimary) return;
    state.suppressNextClick = false;
    if (filteredProviders() || (e.pointerType === "touch" && !e.target.closest(".drag-grip"))) return;
    const row = e.target.closest(".provider-row");
    if (!row) return;
    const item = row.closest(".provider-item");
    // Keep the hit targets stationary even if a neighboring disclosure was
    // still changing height at pointerdown. Resume only transitions we paused.
    const motions = list.getAnimations({ subtree: true }).filter(a =>
      a.transitionProperty === "grid-template-rows" && a.playState === "running" &&
      a.effect?.target?.classList.contains("drawer-collapse"));
    for (const motion of motions) motion.pause();
    // Preserve the grab point even when catching an in-flight drop.
    const grabY = e.clientY - item.getBoundingClientRect().top;
    Object.assign(dragState, { pointerId: e.pointerId, row, item, grabY,
      motions, moved: false, width: window.innerWidth, height: window.innerHeight, startX: e.clientX, startScroll: scroller.scrollTop,
      startY: e.clientY, lastClientY: e.clientY, before: item.nextElementSibling });
    if (e.isTrusted) row.setPointerCapture(e.pointerId);
  });

  function updateDraggedPosition() {
    const { item, lastClientY, grabY } = dragState;
    const top = list.getBoundingClientRect().top + list.clientTop;
    const y = lastClientY - top;
    const siblings = Array.from(list.querySelectorAll(".provider-item")).filter(el => el !== item);
    // Cross a neighbor's midpoint with the leading edge of the held card.
    // Layout offsets stay fixed, independent of grab point and animation.
    // Constrain the visual bounds too. Otherwise the transformed last row
    // increases scrollHeight and keeps the edge scroller running indefinitely.
    const liftedTop = Math.max(0, Math.min(y - grabY, list.clientHeight - item.offsetHeight));
    const edge = liftedTop > item.offsetTop ? liftedTop + item.offsetHeight : liftedTop;
    const before = siblings.find(el => edge < el.offsetTop + el.offsetHeight / 2) || null;
    dragState.before = before;
    const changed = before !== item.nextElementSibling;
    if (changed) {
      const last = siblings.at(-1);
      const line = before ? Math.max(0, before.offsetTop - 5) : last.offsetTop + last.offsetHeight - 2;
      list.style.setProperty("--drop-y", line + "px");
    }
    list.toggleAttribute("data-drop", changed);
    item.style.translate = "0 " + (liftedTop - item.offsetTop) + "px";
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

  scroller.addEventListener("scroll", () => {
    if (dragState.active) updateDraggedPosition();
    else if (dragState.pointerId !== null && scroller.scrollTop !== dragState.startScroll) dragState.moved = true;
  }, { passive: true });

  function track(e) {
    if (dragState.pointerId !== e.pointerId) return;
    if (!dragState.item.isConnected || (e.type === "pointermove" && e.pointerType === "mouse" && !(e.buttons & 1))) {
      finishDrag(false);
      return;
    }
    if (!dragState.active) {
      if (Math.abs(e.clientX - dragState.startX) >= 6) dragState.moved = true;
      if (Math.abs(e.clientY - dragState.startY) < 6) return;
      stopProviderMotion(dragState.item);
      dragState.active = true;
      document.body.classList.add("dragging-active");
      dragState.item.classList.add("dragging");
      if (apiHas("set_ui_busy")) window.pywebview.api.set_ui_busy(true);
      dragState.autoScrollRaf = requestAnimationFrame(scrollAtEdge);
    }
    dragState.lastClientY = e.clientY;
    updateDraggedPosition();
  }

  function finishDrag(commit) {
    if (dragState.pointerId === null) return;
    const { item, row, pointerId, before, active } = dragState;
    const motions = dragState.motions;
    dragState.motions = [];
    state.suppressNextClick = active || !commit || dragState.moved || scroller.scrollTop !== dragState.startScroll;
    const hadPendingRender = dragState.pendingRender;
    cancelAnimationFrame(dragState.autoScrollRaf);
    Object.assign(dragState, { pointerId: null, item: null, row: null, before: null,
      active: false, pendingRender: false, autoScrollRaf: 0 });
    if (row.hasPointerCapture(pointerId)) row.releasePointerCapture(pointerId);
    if (active) {
      document.body.classList.remove("dragging-active");
      list.removeAttribute("data-drop");
      list.style.removeProperty("--drop-y");
      item.classList.remove("dragging");
      if (!item.isConnected) {
        commit = false;
      }
      if (commit && !filteredProviders() && before !== item.nextElementSibling) {
        moveProvider(item, before);
      } else {
        const top = item.getBoundingClientRect().top;
        item.style.translate = "";
        if (item.isConnected) settleProvider(item, top - item.getBoundingClientRect().top);
        if (!commit) announce("Reorder canceled");
      }
      syncUiBusy();
    }
    for (const motion of motions) {
      if (motion.playState === "paused") motion.play();
    }
    function flushPendingRender() {
      if (state.report) renderReport(state.report, false);
    }
    // Let an ordinary click toggle the current disclosure before replacing its row.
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
      loadUsage(false, true, { fromSwitch: true });
    });
    document.getElementById("h9DetailStatus").append(retry);
  }
  showToast(res?.error || fallback);
  const badge = document.getElementById("liveBadge");
  badge.classList.remove("pending");
  badge.classList.add("warn");
  document.getElementById("liveText").textContent = "Unavailable";
  if (state.report && state.report.scope !== "unavailable") {
    // The last figures stay up, so say how old they are now.
    document.getElementById("heroMeta").textContent = heroMetaText(state.report);
    if (dragState.pointerId === null) renderChart(false);
  }
  showFirstLoadFailure(parts.code || "");
}

function showFirstLoadFailure(code = "") {
  if (state.report) return;
  const heroSection = document.getElementById("heroSection");
  heroSection.classList.remove("is-loading");
  heroSection.removeAttribute("aria-busy");
  document.getElementById("heroValue").textContent = "Unavailable";
  document.getElementById("heroTokens").textContent = "Usage could not be loaded";
  document.getElementById("heroTokensContext").textContent = "";
  const list = document.getElementById("providerList");
  if (list.querySelector(".limits-skel")) {
    list.innerHTML = '<p class="results-empty">Your providers appear here once usage loads.</p>';
  }
  const heroMeta = document.getElementById("heroMeta");
  if (code === "APP-901") {
    heroMeta.innerHTML = 'Local tracker stopped responding. <button class="btn-secondary recovery-btn" id="firstLoadRestartBtn" type="button" data-recovery-action="restart_service">Restart service</button>';
  } else {
    heroMeta.textContent = "Press refresh to try again";
  }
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
  document.querySelectorAll("[data-plan-period]").forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.planPeriod === state.period));
  });
}

document.getElementById("retryReport").addEventListener("click", () => {
  loadUsage(false, true, { fromSwitch: true });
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
  discardRangePreviews();
  state.h9Request++;
  state.h9Deferred = true;
}

// After the selected report has painted, fill the same short-lived caches
// one range at a time. A click always starts its own authoritative refresh.
function scheduleRangePreviews() {
  if (usageViewEpoch == null || !apiHas("preview_range") || document.hidden) return;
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
      if (h9ActiveTab() === "spend") queue.push(...periods.map(period => [h9WindowForPeriod(period), true]));
      while (idle() && (preferredPreview || queue.length)) {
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

async function loadUsage(restart = false, animateChart = false, opts = {}) {
  if (opts.background && (usageInFlight > 0 || state.h9InFlight > 0)) return;
  if (restart) clearClientViewCaches();
  const request = ++usageRequest;
  const targetPeriod = state.period;
  const targetMachine = state.machine || "all";
  const cacheKey = JSON.stringify([targetPeriod, targetMachine]);
  const btn = document.getElementById("refreshBtn");
  if (!opts.background) btn.classList.add("spinning");
  let paintedFromCache = false;
  if (usageScopeChanging && !opts.fromSwitch) showReportChange("loading");
  if (opts.fromSwitch && !restart) {
    closePriceDisclosure(false);
    showAnalysisNotice();
    if (state.h9SummaryScope !== h9ScopeKey()) document.getElementById("h9AnalyticsSection").hidden = true;
    const cached = usageReportCache.get(cacheKey);
    if (cached && (Date.now() - cached.at) < USAGE_CACHE_TTL_MS &&
        (cached.report.scope === "local-fallback") === (state.report?.scope === "local-fallback")) {
      paintedFromCache = true;
      if (usageScopeChanging) showReportChange();
      renderReport(cached.report, animateChart);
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
          closePriceDisclosure(false);
          state.h9KnownTools = [];
          state.h9Summary = null;
          state.h9SummaryScope = null;
          state.h9Pinned = state.h9Hover = null;
          document.getElementById("h9AnalyticsSection").hidden = true;
          document.getElementById("h9Controls").hidden = true;
          if (state.h9View === "detail") resetH9DetailData();
        }
        if (scope === "unavailable") {
          state.report = res.report;
          showReportChange("failed");
          if (state.h9View === "detail") closeH9Detail(false);
          clearUpgradeState();
          showLoadError({ error: res.report.warning || "This computer is unavailable until the hub reconnects." }, "Usage unavailable");
          document.getElementById("liveBadge").classList.remove("pending");
          document.getElementById("liveBadge").classList.add("warn");
          document.getElementById("liveText").textContent = "Offline";
          return;
        }
        if (usageScopeChanging) showReportChange();
        reconcileCloudSync(res.report.sync);
        if (!document.hidden) rememberClientView(usageReportCache, cacheKey, { at: Date.now(), report: res.report });
        clearUpgradeState();
        renderReport(res.report, !paintedFromCache && animateChart);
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
            if (request === usageRequest && state.h9View === "overview" && h9ActiveTab() === "spend") {
              h9JumpScroll(document.getElementById("scrollBody"), opts.restoreSpendScroll);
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
