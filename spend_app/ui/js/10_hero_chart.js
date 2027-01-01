function setHeroValue(value) {
  const el = document.getElementById("heroValue");
  const long = String(value.length > 9);
  if (el.dataset.long !== long) el.dataset.long = long;
  if (el.textContent !== value) el.textContent = value;
}

/* Whole dollars once cents stop mattering. No known price is never a zero. */
function heroMoney(value) {
  return value === null || value === undefined ? "Unpriced" : h9Usd(value);
}

/* Smooth animated hero number counter */
let heroAnimId = 0;
function animateHeroMoney(end) {
  cancelAnimationFrame(heroAnimId);
  heroAnimId = 0;
  const start = Number.isFinite(state.displayedUsd) ? state.displayedUsd : end;
  if (prefersReducedMotion() || Math.abs(end - start) < 0.01) {
    state.displayedUsd = end;
    setHeroValue(heroMoney(end));
    return;
  }
  const t0 = performance.now();
  const dur = 320;
  function step(now) {
    const p = Math.min(1, Math.max(0, (now - t0) / dur));
    state.displayedUsd = p < 1 ? start + (end - start) * (1 - Math.pow(1 - p, 3)) : end;
    setHeroValue(heroMoney(state.displayedUsd));
    heroAnimId = p < 1 ? requestAnimationFrame(step) : 0;
  }
  heroAnimId = requestAnimationFrame(step);
}

/* Only a timeline the tracker measured is drawn. An older hub that sends no
   series gets an explicit "No timeline" state rather than an invented curve. */
function getSeriesPoints(report) {
  if (report && Array.isArray(report.series) && report.series.length >= 2) {
    return report.series;
  }
  return [];
}

const H9_WINDOW_TITLES = {
  "15m": "Last 15 min",
  "30m": "Last 30 min",
  "1h": "Last hour",
  "3h": "Last 3 hours",
  "6h": "Last 6 hours",
  "12h": "Last 12 hours",
  "1d": "Today",
  "1w": "Last 7 days",
  "1mo": "Last 30 days",
  "mtd": "This month",
  "ytd": "Year to date",
  "all": "All time"
};

function isMoreWindowActive() {
  return !!(
    typeof H9_MAIN_WINDOWS !== "undefined" &&
    apiHas("fetch_analytics_summary") &&
    state.analyticsWindow &&
    !H9_MAIN_WINDOWS.has(state.analyticsWindow)
  );
}

function h9ScopeKey(windowKey = state.analyticsWindow) {
  return JSON.stringify([windowKey, state.machine, state.tool || "all",
    state.report?.scope === "local-fallback" ? "local-fallback" : "requested"]);
}

/* The summary behind the headline while a tool or a More range is selected.
   Today's headline starts at local midnight, but its summary is the 1d range,
   the last 24 hours. A tool-filtered 1d summary therefore carries that tool's
   figures since midnight in `today`, and the headline reads those. A hub that
   does not send them yet leaves the 24-hour figures, which the title names. */
function filteredHeroSummary() {
  const wantsSummary = state.tool !== "all" || isMoreWindowActive();
  const summary = wantsSummary && state.h9SummaryScope === h9ScopeKey()
    ? state.h9Summary
    : null;
  if (summary?.today && state.analyticsWindow === "1d") {
    return { ...summary.today, displayTimezone: summary.displayTimezone };
  }
  return summary;
}

function filteredHeroSeries(summary) {
  let tokens = 0;
  let value = 0;
  let hasPricedUsage = false;
  let complete = true;
  const buckets = summary?.series || [];
  const hasPricing = buckets.some(bucket => Object.hasOwn(bucket, "bucketUsd"));
  return buckets.map(bucket => {
    const bucketTokens = Number(bucket.total || 0);
    const bucketUsd = h9Finite(bucket.bucketUsd);
    tokens += bucketTokens;
    if (bucketUsd != null) {
      value += bucketUsd;
      hasPricedUsage ||= bucketTokens > 0 || bucketUsd !== 0;
    }
    complete &&= bucket.bucketUsdComplete !== false && bucketUsd != null;
    return {
      label: bucket.endLabel || bucket.label,
      tokens: bucketTokens,
      cumulativeTokens: tokens,
      bucketUsd,
      bucketUsdComplete: bucket.bucketUsdComplete,
      cumulativeUsd: hasPricing && (!tokens || hasPricedUsage) ? value : null,
      cumulativeUsdComplete: complete
    };
  });
}

/* No recorded usage at all: nothing to plot, so draw an honest flat baseline instead of a synthetic climb. */
function reportIsEmpty(data) {
  if (!data || data.scope === "unavailable") return false;
  const total = data.total || {};
  return Number(total.events || 0) === 0 && Number(total.tokens || 0) === 0 && Number(total.valueUsd || 0) === 0;
}

/* The intervals on screen, before any replay. */
function chartSeries() {
  const summary = filteredHeroSummary();
  return state.tool === "all" && !isMoreWindowActive() ? getSeriesPoints(state.report) : summary ? filteredHeroSeries(summary) : [];
}

/* What the amount stands for: the report, or the analysis behind one tool or a More range. Null while that loads. */
function heroFacts() {
  const report = state.report;
  if (!report) return null;
  if (state.tool === "all" && !isMoreWindowActive()) {
    const total = report.total || {};
    const tokens = Number(total.tokens || 0);
    const events = Number(total.events || 0) > 0;
    return { value: events ? h9Finite(total.valueUsd) : 0, tokens, used: events || tokens > 0, complete: !events || total.complete !== false,
      total, unavailable: report.scope === "unavailable", blank: !events && !tokens && !reportHasTools() };
  }
  const totals = filteredHeroSummary()?.totals;
  if (!totals) return null;
  const used = Number(totals.records || 0) > 0;
  return { value: used ? h9Finite(totals.trackedValue) ?? h9Finite(totals.knownValue) : 0, tokens: Number(totals.tokens || 0), used,
    complete: !used || totals.trackedValue != null, total: totals, unavailable: false };
}

/* The amount and the lists show dollars unless tokens are asked for. */
function spendUnit() {
  const facts = heroFacts();
  return state.chartUnit === "tokens" && (!facts || facts.tokens > 0) ? "tokens" : "usd";
}

/* The headline: the amount, what it was measured in, and what a replay changes. */
function paintHeroFigures(animate = false) {
  const facts = heroFacts();
  const view = whatIfView();
  const usd = spendUnit() === "usd";
  // Nothing repriced means the recorded amount is on screen, so it is not called simulated.
  const simulated = !!view?.changes.size && usd;
  const put = (id, text) => { const el = document.getElementById(id); if (el.textContent !== text) el.textContent = text; };
  const diff = document.getElementById("heroDiff");
  diff.hidden = !simulated;
  document.getElementById("heroSimulated").hidden = !simulated;
  if (view && usd) {
    diff.textContent = whatIfChange(view.used, view.value);
    diff.classList.toggle("is-higher", view.value - view.used >= 0.005);
    diff.classList.toggle("is-same", Math.abs(view.value - view.used) < 0.005);
  }
  let lead = "", line = "";
  if (!facts || facts.unavailable || facts.blank) {
    cancelAnimationFrame(heroAnimId);
    // A dash is missing data. $0.00 would be a measurement, and there is no tool to measure yet.
    setHeroValue(facts?.unavailable ? "Unavailable" : "—");
    line = facts?.blank ? "No usage recorded yet" : "—";
  } else {
    const shown = view ? view.value : facts.value;
    if (!usd || shown === null) {
      cancelAnimationFrame(heroAnimId);
      state.displayedUsd = shown ?? 0;
      setHeroValue(usd ? heroMoney(null) : fmtTokens(facts.tokens));
    } else if (animate) {
      animateHeroMoney(shown);
    } else {
      cancelAnimationFrame(heroAnimId);
      state.displayedUsd = shown;
      setHeroValue(heroMoney(shown));
    }
    if (!facts.used) {
      line = state.tool !== "all" ? `No ${reportToolName()} usage in this period` : "No usage recorded " + (state.report.period === "all" ? "yet" : "this period");
    } else if (simulated) {
      lead = view.rate.name;
      line = `<s>${esc(heroMoney(view.used))}</s> original`;
    } else if (usd) {
      lead = "At API rates";
      line = facts.total.creditEvents && !facts.tokens ? "Credit usage" : esc(`${fmtTokens(facts.tokens)} tokens`);
    } else {
      lead = "Total tokens";
      line = facts.value === null ? "Unpriced" : esc(heroMoney(facts.value)) + " API value";
    }
  }
  put("heroEyebrow", lead);
  document.getElementById("heroDot").hidden = !lead;
  putHtml(document.getElementById("heroTokens"), facts && !facts.used ? esc(line) : line);
}

/* One bar per interval: what each stretch used. The amount above carries the total. */
function renderChart() {
  const svg = document.getElementById("chartSvg");
  const wrap = document.getElementById("chartWrap");
  const w = Math.max(104, wrap.clientWidth || 134);
  const h = Math.max(38, wrap.clientHeight || 44);

  const scope = JSON.stringify([state.period, h9ScopeKey()]);
  if (wrap._chartScope !== scope) {
    wrap._chartScope = scope;
    endScrub();
  }
  const filtered = state.tool !== "all" || isMoreWindowActive();
  const summary = filteredHeroSummary();
  // Never leave the previous filter's inspection points under a new heading.
  const pending = filtered && !summary;
  const flat = filtered
    ? !!summary?.totals && Number(summary.totals.records || 0) === 0
    : reportIsEmpty(state.report);
  const measured = flat ? [] : filtered ? filteredHeroSeries(summary) : getSeriesPoints(state.report);
  const hasValue = filtered
    ? measured.some(p => p.cumulativeUsd != null && (p.cumulativeTokens > 0 || p.cumulativeUsd !== 0))
    : state.report?.total?.valueUsd != null && measured.some(p => h9Finite(p.cumulativeUsd) != null);
  const hasTokens = measured.some(p => h9Finite(p.cumulativeTokens) > 0);
  const noSeries = !flat && !pending && !!state.report && state.report.scope !== "unavailable" &&
    (measured.length < 2 || (!hasTokens && !hasValue));
  wrap.classList.toggle("no-series", noSeries);
  wrap.classList.toggle("is-flat", flat);
  const hasUsd = hasValue && (state.chartUnit !== "tokens" || !hasTokens);
  wrap._hasValue = hasValue;
  wrap._unit = hasUsd ? "usd" : "tokens";
  const usable = !pending && !flat && !noSeries && measured.length >= 2 && (hasValue || hasTokens);
  // The same usage can fall into other bars as time passes. The simulated chart stays until its bars are priced again.
  const moved = hasUsd && usable ? replayBarsMoved(measured) : "";
  const pricedAs = JSON.stringify([scope, w, h, whatIf.key, whatIf.from, whatIf.share]);
  if (moved === "loading" && wrap._repriced && wrap._pricedAs === pricedAs) return;
  const repriced = hasUsd && usable && !moved ? replayAmounts(measured) : null;
  wrap._pricedAs = pricedAs;
  wrap.tabIndex = usable ? 0 : -1;
  wrap._canOpen = usable && apiHas("fetch_runs");
  wrap.setAttribute("aria-label", usable ?
    (hasUsd ? "API-equivalent value" : "Measured tokens") +
    " in each interval. Use left and right arrows to inspect." + (wrap._canOpen ? " Press Enter for the runs." : "") :
    flat ? "No usage in this period" : "No timeline available");
  const facts = heroFacts();
  const unit = document.getElementById("chartUnit");
  unit.hidden = !facts?.used;
  unit.querySelectorAll("button").forEach(button => {
    const dollar = button.dataset.chartUnit === "usd";
    button.disabled = dollar ? !hasValue && facts?.value === null : !(facts?.tokens > 0);
    button.setAttribute("aria-pressed", String(button.dataset.chartUnit === spendUnit()));
  });
  paintChartAxis(usable ? measured : [], summary);
  const chartData = JSON.stringify([scope, w, h, usable, hasUsd, repriced, measured]);
  if (wrap._renderedData !== chartData) {
    wrap._renderedData = chartData;
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    wrap.classList.toggle("is-repriced", repriced !== null);
    wrap._repriced = repriced;
    wrap._coords = usable ? drawBars(svg, measured, hasUsd, w, h, repriced) : [];
    paintChartKey(usable ? measured : [], hasUsd, repriced);
    if (!usable) {
      svg.innerHTML = "";
      endScrub();
    }
  }
  if (wrap._scrubIdx != null) scrubTo(wrap._scrubIdx);
}

/* A bar with rounded shoulders that stands on the baseline. */
function barPath(left, width, top, base, open = false) {
  const tall = base - top;
  const round = Math.min(4, width / 2, tall);
  const foot = open ? 0 : Math.min(1, width / 2, tall - round);
  const n = v => v.toFixed(1);
  return `M${n(left)} ${n(base - foot)}V${n(top + round)}q0 ${n(-round)} ${n(round)} ${n(-round)}h${n(width - 2 * round)}q${n(round)} 0 ${n(round)} ${n(round)}V${n(base - foot)}` +
    (open ? "" : `q0 ${n(foot)} ${n(-foot)} ${n(foot)}h${n(2 * foot - width)}q${n(-foot)} 0 ${n(-foot)} ${n(-foot)}z`);
}

/* "Every 12 hours", when most bars cover that long. The first and last can be cut short or stretched, and a
   clock change moves one. With no usual length the line says nothing. */
function chartStepText() {
  const bars = document.getElementById("chartWrap")._coords?.length || 0;
  const lengths = new Map();
  for (let i = 0; i < bars; i++) {
    const at = chartInterval(i);
    const length = at ? Math.round((Date.parse(at.to) - Date.parse(at.from)) / 60000) : 0;
    lengths.set(length, (lengths.get(length) || 0) + 1);
  }
  const [minutes, count] = [...lengths].reduce((best, next) => next[1] > best[1] ? next : best, [0, 0]);
  if (!(minutes > 0) || count * 2 <= bars) return "";
  const [size, unit] = minutes < 90 ? [1, "minute"] : minutes < 2160 && minutes !== 1440 ? [60, "hour"] : [1440, "day"];
  const n = Number((minutes / size).toFixed(1));
  return n === 1 ? "Every " + unit : `Every ${n} ${unit}s`;
}

/* The line over the bars: what a bar covers, or what solid and dashed mean, and the value of the top line. */
function paintChartKey(series, hasUsd, repriced) {
  const amounts = series.map((p, i) => Math.max(Number((hasUsd ? p.bucketUsd : p.tokens) || 0), repriced?.[i] || 0));
  const top = Math.max(0, ...amounts);
  const more = hasUsd && series[amounts.indexOf(top)]?.bucketUsdComplete === false ? "+" : "";
  document.getElementById("chartKey").hidden = !(top > 0);
  putHtml(document.getElementById("chartKeyText"), repriced ? '<span class="chart-mark">Simulated</span><span class="chart-mark is-was">Original</span>' : esc(chartStepText()));
  document.getElementById("chartPeak").textContent = (hasUsd ? heroMoney(top) + more : fmtTokens(top) + " tokens") + " peak";
}

function drawBars(svg, series, hasUsd, w, h, repriced = null) {
  const amounts = series.map(p => Math.max(0, Number((hasUsd ? p.bucketUsd : p.tokens) || 0)));
  const top = Math.max(...amounts, ...(repriced || []), 0);
  const gap = Math.min(5, Math.max(2, w * 0.01), w / series.length * 0.4);
  const width = (w - gap * (series.length - 1)) / series.length;
  // A small reading still shows.
  const tall = amount => top > 0 && amount > 0 ? Math.max(1.5, amount / top * h) : 0;
  svg.innerHTML = amounts.map((amount, i) => {
    const left = i * (width + gap);
    const solid = tall(repriced?.[i] ?? amount);
    return `<g class="ch-slot">${solid ? `<path class="ch-bar" d="${barPath(left, width, h - solid, h)}"/>` : ""}${
      repriced !== null && amount > 0 ? `<path class="ch-was" d="${barPath(left + 0.5, Math.max(1, width - 1), h - tall(amount) + 0.5, h, true)}"/>` : ""}</g>`;
  }).join("");
  return series.map((p, i) => [i * (width + gap) + width / 2, h - tall(amounts[i]), p, i]);
}

function axisStartLabel(report, series, summary) {
  const iso = summary?.window?.from || report?.seriesFrom || report?.activeFrom || (state.period !== "all" ? report?.from : null);
  const t = iso ? Date.parse(iso) : NaN;
  if (Number.isFinite(t) && new Date(t).getUTCFullYear() >= 2000) {
    const shortWindow = summary ? H9_SHORT_WINDOWS.has(summary.window?.key) : state.period === "today";
    const opts = shortWindow ? { hour: "numeric", minute: "2-digit" } : { month: "short", day: "numeric" };
    try {
      return new Date(t).toLocaleString([], { ...opts, timeZone: summary?.displayTimezone || report?.timezone || undefined });
    } catch (e) {
      return new Date(t).toLocaleString([], opts);
    }
  }
  return series.length ? String(series[0].label || "") : "";
}

function paintChartAxis(series, summary) {
  const start = document.getElementById("chartAxisStart");
  const end = document.getElementById("chartAxisEnd");
  if (!start || !end) return;
  const show = series.length >= 2;
  start.textContent = show ? axisStartLabel(state.report, series, summary) : "";
  // The middle label sits where its interval ends.
  const mid = document.getElementById("chartAxisMid");
  const half = Math.floor(series.length / 2);
  mid.textContent = show ? String(series[half - 1].label || "") : "";
  mid.style.left = show ? (half / series.length * 100).toFixed(2) + "%" : "";
  const asOf = summary?.window?.to || summary?.generatedAt || state.report?.generatedAt;
  const time = Date.parse(asOf);
  const stale = Number.isFinite(time) && Date.now() - time >= 5 * 60000;
  if (!show || !stale || state.demo) {
    end.textContent = show ? "Now" : "";
  } else {
    const zone = summary?.displayTimezone || state.report?.timezone || undefined;
    const opts = Date.now() - time >= 86400000 ? { month: "short", day: "numeric" } : { hour: "numeric", minute: "2-digit" };
    try {
      end.textContent = new Date(time).toLocaleString([], { ...opts, timeZone: zone });
    } catch (_) {
      end.textContent = new Date(time).toLocaleString([], opts);
    }
  }
}

/* One interval's own times. The report's steps are equal; the analysis names each start. */
function chartInterval(idx) {
  const count = document.getElementById("chartWrap")._coords?.length || 0;
  const report = state.report;
  if (!report || !(idx >= 0) || idx >= count) return null;
  let from, to, zone;
  if (state.tool !== "all" || isMoreWindowActive()) {
    const summary = filteredHeroSummary();
    if (!summary?.series?.[idx]) return null;
    from = Date.parse(summary.series[idx].bucketStart);
    to = Date.parse(h9BucketEnd(summary, idx));
    zone = summary.displayTimezone;
  } else {
    const first = Date.parse((report.period === "all" ? report.seriesFrom : report.from) || report.activeFrom || "");
    const step = (Date.parse(report.to || report.generatedAt || "") - first) / count;
    from = first + step * idx;
    to = from + step;
  }
  if (!(to > from)) return null;
  return { from: new Date(from).toISOString(), to: new Date(to).toISOString(), label: intervalLabel(from, to, zone || report.timezone) };
}

/* "2:24 – 3:12 PM", "Sun 6:00 PM – Mon 2:00 AM", "Dec 14", "Dec 14 – 16". */
function intervalLabel(from, to, timeZone) {
  // Keep only the current report zone. With no zone, follow the system on each hover.
  if (!timeZone || localFormats.interval?.timeZone !== timeZone) localFormats.interval = { timeZone };
  const formats = localFormats.interval;
  const format = (ms, kind, options) => {
    const value = new Date(ms);
    if (Number.isNaN(value.getTime())) return value.toString();
    try {
      formats[kind] ??= new Intl.DateTimeFormat(kind === "time" ? [] : "en-US", { ...options, timeZone: timeZone || undefined });
      return formats[kind].format(value);
    } catch (error) {
      // Only the date and weekday had a local fallback for an unsupported zone.
      if (kind === "time") throw error;
      return value.toLocaleString("en-US", options);
    }
  };
  const date = ms => format(ms, "date", { month: "short", day: "numeric" });
  if (to - from >= 23 * 3600000) {
    const a = date(from), b = date(to - 1);
    return a === b ? a : `${a} – ${a.split(" ")[0] === b.split(" ")[0] ? b.split(" ")[1] : b}`;
  }
  const time = ms => format(ms, "time", { hour: "numeric", minute: "2-digit" }).replace(/\s/g, "\u00a0");
  const today = date(Date.now());
  const day = ms => date(ms) === today ? "" : format(ms, "weekday", { weekday: "short" }) + " " + (Date.now() - ms > 6 * 86400000 ? date(ms) + " " : "");
  const a = time(from), b = time(to);
  const same = date(from) === date(to - 1);
  const half = a.match(/\u00a0([AP]M)$/)?.[0];
  return `${day(from)}${same && half && b.endsWith(half) ? a.slice(0, -half.length) : a} – ${same ? "" : day(to)}${b}`;
}

/* Inspect one interval. Its reading sits above the bar; the total stays where it is. */
function scrubTo(idx) {
  const wrap = document.getElementById("chartWrap");
  const coords = wrap._coords;
  if (!coords || !coords.length || !state.report) return false;
  idx = Math.max(0, Math.min(coords.length - 1, idx));
  wrap._scrubIdx = idx;
  wrap.classList.add("is-scrubbing");
  document.querySelectorAll("#chartSvg .ch-slot").forEach((b, i) => b.classList.toggle("on", i === idx));
  const [x, , pt] = coords[idx];
  const used = h9Finite(pt.bucketUsd);
  const amount = wrap._unit === "tokens" ? `${fmtTokens(pt.tokens)} tokens`
    : used === null ? "Unpriced"
    : wrap._repriced?.[idx] != null ? "≈" + heroMoney(wrap._repriced[idx]) + (pt.bucketUsdComplete === false ? "+" : "")
    : heroMoney(Math.max(0, used)) + (pt.bucketUsdComplete === false ? "+" : "");
  const tip = document.getElementById("chartTip");
  tip.textContent = `${chartInterval(idx)?.label || pt.label || ""} · ${amount}`;
  tip.hidden = false;
  tip.style.left = Math.max(0, Math.min(x - tip.offsetWidth / 2, wrap.clientWidth - tip.offsetWidth)) + "px";
  return true;
}

function endScrub() {
  const wrap = document.getElementById("chartWrap");
  if (wrap._scrubIdx === null || wrap._scrubIdx === undefined) return false;
  wrap._scrubIdx = null;
  wrap.classList.remove("is-scrubbing");
  document.querySelectorAll("#chartSvg .ch-slot.on").forEach(b => b.classList.remove("on"));
  document.getElementById("chartTip").hidden = true;
  return true;
}

function bindChartScrub() {
  const wrap = document.getElementById("chartWrap");
  wrap._scrubIdx = null;
  document.getElementById("chartUnit").addEventListener("click", e => {
    const button = e.target.closest("[data-chart-unit]");
    if (!button || button.disabled || button.dataset.chartUnit === spendUnit()) return;
    endScrub();
    state.chartUnit = button.dataset.chartUnit;
    if (state.h9SortKey === "value" || state.h9SortKey === "tokens") state.h9SortKey = state.chartUnit === "usd" ? "value" : "tokens";
    repaintSpend();
  });
  const barAt = e => {
    const coords = wrap._coords;
    if (!coords?.length) return null;
    const mx = e.clientX - wrap.getBoundingClientRect().left;
    return coords.reduce((best, c, i) => Math.abs(c[0] - mx) < Math.abs(coords[best][0] - mx) ? i : best, 0);
  };
  wrap.addEventListener("mousemove", e => {
    const next = barAt(e);
    if (next !== null && wrap._scrubIdx !== next) scrubTo(next);
  });
  wrap.addEventListener("click", e => {
    const at = barAt(e);
    if (at !== null && wrap._canOpen && chartInterval(at)) openRuns("interval:" + at);
  });
  wrap.addEventListener("mouseleave", endScrub);
  wrap.addEventListener("blur", endScrub);
  wrap.addEventListener("keydown", (e) => {
    const coords = wrap._coords;
    if (!coords || !coords.length) return;
    const cur = wrap._scrubIdx;
    let next = null;
    if (e.key === "ArrowLeft") next = cur === null || cur === undefined ? coords.length - 1 : cur - 1;
    else if (e.key === "ArrowRight") next = cur === null || cur === undefined ? coords.length - 1 : cur + 1;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = coords.length - 1;
    else if (e.key === "Enter" && cur != null && wrap._canOpen && chartInterval(cur)) { e.preventDefault(); openRuns("interval:" + cur); return; }
    else if (e.key === "Escape" && endScrub()) { e.preventDefault(); e.stopPropagation(); return; }
    if (next !== null) {
      e.preventDefault();
      scrubTo(next);
      const pt = coords[wrap._scrubIdx][2];
      announce(document.getElementById("chartTip").textContent + (wrap._unit === "usd" ? `, ${fmtTokens(pt.tokens)} tokens` : ""));
    }
  });
}

function findStoreProfileName(toolKey) {
  const conns = state.settingsData?.connections || [];
  for (const c of conns) {
    const profs = Array.isArray(c.profiles) ? c.profiles : [];
    for (const p of profs) {
      if (p.key === toolKey) return { providerName: c.name, profileName: p.name, plan: p.plan };
    }
  }
  return null;
}

function getNormalizedProviders(data) {
  if (Array.isArray(data.providers) && (data.providers.length || data.providersAuthoritative)) {
    return data.providers;
  }
  const tools = data.tools || [];
  return tools.map(t => {
    let displayName = t.name;
    let badge = t.organization ? "Org API" : "";
    let plan = "API";
    const storeMatch = findStoreProfileName(t.key);
    if (storeMatch && storeMatch.profileName) {
      displayName = storeMatch.providerName || displayName;
      if (!badge && storeMatch.profileName !== "Default") badge = storeMatch.profileName;
      if (storeMatch.plan) plan = storeMatch.plan;
    } else if (!t.organization && typeof t.name === "string" && t.name.includes(" · ")) {
      const idx = t.name.indexOf(" · ");
      displayName = t.name.slice(0, idx).trim();
      if (!badge) badge = t.name.slice(idx + 3).trim();
      plan = "Recorded usage";
    }
    return {
    key: t.key,
    name: displayName,
    badge,
    plan,
    inUse: false,
    isPayg: true,
    organization: !!t.organization,
    remaining: {
      kind: "usage_only",
      headline: fmtMoney(t.valueUsd),
      sub: "API value",
      barPct: 100,
      tone: "muted",
      resetsAt: null,
      summary: t.models?.length === 1 ? "1 model" : `${(t.models || []).length} models`
    },
    burn: {
      dayTokens: state.period === "today" ? Number(t.tokens || 0) : null,
      sessionTokens: null,
      hasSession: false,
      weekTokens: state.period === "week" ? Number(t.tokens || 0) : null,
      weekBasis: state.period === "week" ? "rolling" : null
    },
    windows: [],
    tokens: Number(t.tokens || 0),
    valueUsd: t.valueUsd,
    complete: t.complete,
    input: t.input,
    cached: t.cached,
    writes: t.writes,
    output: t.output,
    unclassified: t.unclassified,
    creditEvents: t.creditEvents,
    credits: t.credits,
    billedCredits: t.billedCredits,
    reasoning: t.reasoning,
    models: t.models || []
  };
  });
}

function paintHeroCredits(total) {
  const credit = document.getElementById("heroCredits");
  const text = creditReading(total);
  credit.hidden = !text;
  if (credit.textContent !== text) credit.textContent = text;
}

function providerCountText(tools) {
  // The list can include idle quota accounts and credit-only providers.
  // Count sources that contributed tokens to this window, including older
  // reports that only supplied the input and output components.
  const count = tools.filter(t => !t.organization &&
    (t.tokens != null ? t.tokens > 0 : [t.input, t.cached, t.writes, t.output].some(n => n > 0))).length;
  return count ? "across " + count + (count === 1 ? " provider" : " providers") : "";
}

/* The computers behind the shown figures. */
function machinesInReport(data) {
  const machines = data.machines || [];
  return data.scope === "local-fallback"
    ? machines.filter(m => m.isLocal)
    : state.machine === "all" ? machines : machines.filter(m => m.id === state.machine);
}

function heroMetaText(data) {
  const selected = machinesInReport(data);
  const count = Math.max(1, selected.length);
  const offline = selected.filter(m => m.online === false).length;
  const scope = data.scope === "local-fallback" ? "This computer only" :
    `${count} ${count === 1 ? "computer" : "computers"}${offline ? ` (${offline} offline)` : ""}`;
  let freshness = "Updated just now";
  if (state.demo) {
    freshness = "Sample";
  } else if (data.generatedAt) {
    const ageSec = Math.max(0, Math.round((Date.now() - Date.parse(data.generatedAt)) / 1000));
    if (!Number.isFinite(ageSec)) freshness = "Update time unknown";
    else if (ageSec >= 86400) freshness = `Updated ${Math.floor(ageSec / 86400)}d ago`;
    else if (ageSec >= 3600) freshness = `Updated ${Math.floor(ageSec / 3600)}h ago`;
    else if (ageSec >= 60) freshness = `Updated ${Math.floor(ageSec / 60)}m ago`;
  }
  return `${scope} · ${freshness}`;
}

/* The title bar only speaks up when the numbers are not plainly live. */
function paintStatus(text, warn) {
  const badge = document.getElementById("liveBadge");
  badge.classList.remove("pending");
  badge.classList.toggle("warn", warn);
  badge.classList.toggle("is-live", text === "Live" && !warn);
  document.getElementById("liveText").textContent = text;
  const at = Date.parse(state.report?.generatedAt || "");
  document.getElementById("liveTime").textContent = Number.isFinite(at) && text !== "No data yet" ? "· " + hzClock(at) : "";
}

function paintHeroText(data, animate = true) {
  const heroSection = document.getElementById("heroSection");
  heroSection.classList.remove("is-loading", "is-first-start", "is-failed");
  heroSection.removeAttribute("aria-busy");
  const total = data.total || {};
  const unavailable = data.scope === "unavailable";
  if (state.tool === "all" && !isMoreWindowActive()) {
    paintHeroFigures(animate);
    paintHeroCredits(unavailable ? null : total);
    markIncluded(!unavailable && Number(total.events || 0) > 0 && total.complete === false, total.valueUsd != null);
    const providers = getNormalizedProviders(data).filter(p => !p.organization);
    document.getElementById("heroTokensContext").textContent = unavailable || reportIsEmpty(data) ? ""
      : providerCountText(data.tools?.length ? data.tools : providers);
    paintWhatIf();
  }
  document.getElementById("heroMeta").textContent = unavailable ? "Usage could not be loaded" : heroMetaText(data);
  document.getElementById("heroTitle").textContent = isMoreWindowActive()
    ? (H9_WINDOW_TITLES[state.analyticsWindow] || "Spend")
    : (({ today: "Today", week: "Last 7 days", month: "This month", all: "All time" })[state.period] || "Spend");

  const sync = data.sync;
  const cached = data.hubCached || sync?.failing || sync?.circuitOpen || sync?.lastError || sync?.lastSyncError;
  const limited = data.quotaStatus === "stale" || data.quotaStatus === "unavailable";
  const warn = !!(cached || limited || data.scope === "unavailable" || data.scope === "local-fallback");
  const nothing = !warn && reportIsEmpty(data) && !getNormalizedProviders(data).length;
  paintStatus(state.demo ? "Sample" :
    nothing ? "No data yet" :
    data.scope === "unavailable" ? "Offline" :
    data.scope === "local-fallback" ? "Local copy" :
    cached ? "Cached" : limited ? "Partial" : "Live", warn);
}
