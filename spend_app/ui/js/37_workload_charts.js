/* Date keys come from the report zone. Calendar arithmetic stays in plain dates. */
const wlMarked = r => (r.partial && r.tokens != null ? "≥" : "") + fmtTokens(r.tokens);
const wlUsd = amount => amount == null ? "—" : fmtMoney(amount);
const wlDiff = (r, old, key, fmt, partial = false) => {
  if (partial || r?.[key] == null || old?.[key] == null) return "—";
  const n = r[key] - old[key];
  return n === 0 ? "No change" : (n > 0 ? "+" : "−") + fmt(Math.abs(n));
};
const wlPoints = n => Number(n.toFixed(2)) + " pp";
const wlPairs = (r, old) => [
  ["Recorded tokens",wlMarked(r),wlDiff(r,old,"tokens",fmtTokens,r.partial || old?.partial)],
  ["API equivalent",wlMoney(r),wlDiff(r,old,"usd",fmtMoney,r.unpriced || old?.unpriced)],
  ["Cache reuse",wlPct(r.cachePct),wlDiff(r,old,"cachePct",wlPoints)],
  ["Est. cache savings",wlUsd(r.savedUsd),wlDiff(r,old,"savedUsd",fmtMoney)],
  ["API / session",wlUsd(r.perSession),wlDiff(r,old,"perSession",fmtMoney)],
  ["API / active hour",wlUsd(r.perHour),wlDiff(r,old,"perHour",fmtMoney)]
];

function wlCompare(r, old, extra = []) {
  return `<table class="wl-table" aria-label="Period comparison">
    <thead><tr><th scope="col">Metric</th><th scope="col">Period</th><th scope="col">Change</th></tr></thead>
    <tbody>${[...wlPairs(r,old),...extra].map(([k,v,d]) =>
    `<tr><th scope="row">${esc(k)}</th><td><strong>${esc(v)}</strong></td><td>${esc(d)}</td></tr>`).join("")}</tbody></table>`;
}

function wlTokens(r) {
  const recorded = n => r.partial ? (n ? "≥" + fmtTokens(n) : "—") : fmtTokens(n);
  const split = [["Fresh input",r.input],["Cache reads",r.cached],["Cache writes",r.writes],["Output",r.output],["Unclassified",r.unclassified]];
  return `<div class="wl-stack" aria-hidden="true">${split.map(([,n]) => `<i style="width:${100*n/(r.tokens || 1)}%"></i>`).join("")}</div>
    <div class="wl-split">${split.map(([k,n]) => `<span><i></i>${k} <b>${esc(recorded(n))}</b></span>`).join("")}</div>` +
    datum("Reported reasoning",(r.reasoning != null && r.reasoningPartial ? "≥" : "") + fmtTokens(r.reasoning)) +
    (r.reasoningMissing ? wlNote(r.reasoningMissing.toLocaleString() + " events have no reasoning count.") : "") +
    (r.reasoningConflicts ? wlNote("Reasoning exceeded output on " + r.reasoningConflicts.toLocaleString() + " events. Shown separately and never added to total tokens.",true) : "") +
    (r.valueOnly ? wlNote(r.valueOnly.toLocaleString() + " records have a value but no token count.") : "") +
    datum("Sessions / est. active hours", (r.sessions || "—") + " / " + (r.activeHours?.toFixed(2) || "—")) +
    (r.partial || r.unpriced || r.unassigned ? wlNote([r.partial && "Incomplete token split", r.unpriced && r.unpriced + " unpriced", r.unassigned && "Missing session IDs"].filter(Boolean).join(" · "), true) : "");
}

function wlTrend(r) {
  const key = work.trend || "tokens";
  const metric = d => key === "tokens" ? wlMarked(d) : key === "cachePct" ? wlPct(d[key]) : wlUsd(d[key]);
  const high = Math.max(0,...r.days.map(d => d[key] || 0)) || 1;
  const series = r.days.map(d => d.date + " · " + metric(d));
  return `<div class="wl-between"><h3>Daily trend</h3><span class="chip">Previous / current</span></div>
    ${wlPills("trend",[["tokens","Tokens"],["cachePct","Cache"],["perHour","API / hour"],["perSession","API / session"]],key,"Daily trend")}
    <div class="wl-trend" role="img" aria-label="${esc(series.join(", "))}">${r.days.map((d,i) => `<i class="${i < r.days.length/2 ? "before" : ""}" title="${esc(series[i])}"
      style="height:${d[key] == null ? 0 : Math.max(3, d[key]/high*100)}%"></i>`).join("")}</div>
    <div class="wl-between wl-note"><span>${wlDate(r.days[0].date)}</span><span>${wlDate(r.from)}</span><span>${wlDate(r.through)}</span></div>`;
}

function wlPager(key, label, index, size, total) {
  if (!total || total <= size) return "";
  return `<div class="wl-between wl-pages">${wlButton(key,"‹",false,'data-val="-1" aria-label="Previous ' + label + '" ' + (index ? "" : "disabled"))}
    <span>${label} · ${index*size+1}–${Math.min(total,(index+1)*size)} of ${total.toLocaleString()}</span>
    ${wlButton(key,"›",false,'data-val="1" aria-label="Next ' + label + '" ' + ((index+1)*size >= total ? "disabled" : ""))}</div>`;
}

function wlSessionInfo(row, demo) {
  if (!/^[a-f0-9]{20}$/.test(row.sessionKey)) return "";
  const pattern = { cache: "Cache reads ≥80%", input: "Fresh input and writes ≥50%", output: "Output ≥50%",
    mixed: "Mixed tokens", incomplete: "Incomplete tokens", brief: "One active interval" };
  const source = row.kindSource === "user" ? "Your label" : row.reportedKind ? "Reported role" : "Workload type";
  const defaults = row.reportedKind ? [["","Tool · " + wlKindName(row.reportedKind)],["unknown","Unclassified"]] : [["","Unclassified"]];
  const current = row.kindSource === "user" ? row.kind || (row.reportedKind ? "unknown" : "") : "";
  const time = row.firstBin === row.lastBin ? wlTime(row.firstBin) : wlTime(row.firstBin) + " – " + wlTime(row.lastBin);
  const hint = row.suggestedKind;
  return wlNote(time + " · " + (pattern[row.pattern] || "No pattern")) +
    (!demo && hint ? wlNote("You labeled " + hint.count + " of " + hint.total + " similar sessions " + wlKindName(hint.kind) + ". Same project, tool, model and token pattern on these pages. Select a type to use it.") : "") +
    (demo ? "" : wlPick("tag-" + row.sessionKey, source, [...defaults, ...wlKinds], current));
}

function wlEfficiency(r) {
  const list = r.groups[work.by];
  const sessions = ["agent","children"].includes(work.by);
  const head = wlPills("days",[[7,"7 days"],[14,"14 days"],[28,"28 days"]],work.days,"Compare periods") +
    wlNote(wlSpan(r) + " vs. the preceding " + work.days + " complete days");
  if (!r.current.events) return head + wlNote("No usage recorded in the selected period.");
  return head + wlCompare(r.current,r.previous) + wlTrend(r) +
    `<details><summary>Token split & active time</summary>${wlTokens(r.current)}
      ${wlNote("Each session counts once per active 5-minute interval. Parallel sessions count separately. Cache reuse includes writes as misses. Reasoning is shown separately to avoid counting it twice.")}
      ${wlNote("≥ marks a subtotal. A dash means the comparison or measurement is unavailable.")}</details>
    <h3>Compare by</h3>${wlPills("by",[["provider","Provider"],["model","Model"],["agent","Agent"],["children","Subagent"]],work.by,"Group results")}
    ${wlNote(({agent:"One session per agent. Short IDs stay consistent across these reports.", children:"Explicit local spawn links only. Each row points to the parent session. Included in agent totals.", model:"Model and recorded tool. A shared model may appear more than once."})[work.by] || "Recorded provider or tool, including separate profiles.")}
    ${sessions && !r.demo && list.some(x => x.sessionKey) ? wlNote("Expand a session to label its workload on this computer. The planner uses 3 or more matching samples. Times show active 5-minute intervals.") : ""}
    ${sessions && r.localLabels ? wlButton("clearLabels","Clear local labels (" + r.localLabels + ")") : ""}
    ${sessions ? wlPager("listPage","Sessions",work.listPage || 0,150,r.groupSizes?.[work.by]) : ""}
    ${list.length ? list.slice(0,work.count).map(x => `<details class="wl-detail"><summary><span>${esc(x.name)}${x.kind ? " · " + wlKindName(x.kind) : ""}</span><b>${esc(wlMoney(x))}</b></summary>
      ${wlSessionInfo(x,r.demo)}${wlCompare(x,x.previous)}${wlTokens(x)}</details>`).join("") : wlNote("No attributed sessions in this group.")}
    ${list.length > work.count ? wlButton("more","Show more") : ""}
    ${r.truncated.includes(work.by) && !["agent","children"].includes(work.by) ? wlNote("Highest 150 rows by API value.") : ""}`;
}

const wlMapValue = cell => cell[work.metric];
const wlMapLabel = cell => work.metric === "tokens" ? wlMarked(cell) : work.metric === "usd" ? wlMoney(cell) : cell.quota == null ? "—" : wlPoints(cell.quota);
const wlCellText = cell => cell.key + " · " + (wlMapValue(cell) == null ? (cell.events && work.metric === "usd" ? "Unpriced" : "No reading") : wlMapLabel(cell));
const wlColumns = () => ({hour:24,day:13,week:13,month:4})[work.grain];

function wlMapWeekday(key) {
  const date = wlUtcDate(key);
  if (Number.isNaN(date.getTime())) return date.toString();
  localFormats.mapWeekday ??= new Intl.DateTimeFormat(undefined, { weekday: "short", timeZone: "UTC" });
  return localFormats.mapWeekday.format(date);
}

function wlPattern(cells) {
  if (!["day","hour"].includes(work.grain)) return "";
  const interval = work.grain === "hour" ? 24 : 7;
  const bins = Array.from({length:interval}, () => ({sum:0,n:0}));
  cells.forEach((c,i) => {
    const v = wlMapValue(c);
    if (v == null || (work.metric === "usd" && c.unpriced) || (work.metric === "tokens" && c.partial)) return;
    bins[i%interval].sum += v; bins[i%interval].n++;
  });
  const best = bins.filter(b => b.n >= 3 && b.sum > 0).sort((a,b) => b.sum/b.n - a.sum/a.n)[0];
  if (!best) return "";
  const i = bins.indexOf(best);
  const when = interval === 24 ? String(i).padStart(2,"0") + ":00" : wlDate(cells[i].key,{weekday:"long"});
  const average = best.sum/best.n;
  const value = work.metric === "tokens" ? fmtTokens(average) + " tokens" : work.metric === "usd" ? fmtMoney(average) : wlPoints(average);
  return wlNote(when + " had the highest average · " + value + " across " + best.n + " recorded dates. Requires 3 dates.");
}

function wlMap(r) {
  const isQuota = work.metric === "quota";
  const fields = isQuota ? ["provider","lane"] : ["provider","model","project","agent","computer"];
  const selection = fields.map(k => wlPick(k,({provider:"Provider / tool",lane:"Quota window",agent:"Agent session",project:"Project",computer:"Computer",model:"Model"})[k],
    [...(k === "lane" ? [] : [["","All"]]), ...Object.entries(r.options[k])],k === "lane" ? r.lane : work.filters[k] || "")).join("");
  const peak = r.cells.reduce((best,c) => wlMapValue(c) != null && (!best || wlMapValue(c) > wlMapValue(best)) ? c : best,null);
  const scale = Math.max(0,...r.cells.map(wlMapValue)) || 1;
  const chosen = work.selected ?? Math.max(0,r.cells.indexOf(peak));
  const cellHtml = r.cells.map((cell,i) => {
    const value = wlMapValue(cell);
    const label = esc(wlCellText(cell));
    const level = value == null ? "missing" : value === 0 ? 0 : Math.min(4,Math.ceil(Math.sqrt(value/scale)*4));
    const position = work.grain === "day" ? `grid-area:${i%7+1} / ${Math.floor(i/7)+1}` : "";
    return `<button type="button" class="wl-cell" data-level="${level}" data-wl="cell" data-val="${i}"
      title="${label}" aria-label="${label}" aria-pressed="${i===chosen}"
      tabindex="${i===chosen ? 0 : -1}" style="${position}"></button>`;
  }).join("");
  const dates = r.cells.map(c => c.key.slice(0,10));
  const labels = work.grain === "hour" ? ["00","06","12","18","23"] : work.grain === "day" ?
    [dates[0],dates[42],dates[84]].map(d => wlDate(d)) : [];
  const buttons = wlPills("grain",[["hour","Hour"],["day","Day"],["week","Week"],["month","Month"]],work.grain,"Time per cell") +
    wlPills("metric",[["tokens","Tokens"],["usd","API value"],["quota","Quota"]],work.metric,"Measure");
  const help = isQuota ? "New highs in one allowance window, in percentage points. Corrections, gaps and resets are excluded. The default window has the most active cells." :
    "Blank cells have no recorded value. ≥ means partial. Use arrow keys or choose a cell for details.";
  const msg = isQuota && r.scope !== "all-computers" ? "Choose All computers to see account-wide readings." : "No readings for these filters.";
  const rows = work.grain === "day" ? ["M","T","W","T","F","S","S"] :
    dates.filter((_,i) => i%wlColumns() === 0).map(d => work.grain === "hour" ? wlMapWeekday(d) :
      wlDate(d.length === 7 ? d + "-01" : d,{month:"short",year:"2-digit"}));
  return buttons + `<details id="wlFilters"${Object.keys(work.filters).length || Object.keys(work.filterPages || {}).length || isQuota ? " open" : ""}>
    <summary>Filters · ${Object.values(work.filters).filter(Boolean).length || "All"}</summary>
    <div class="wl-fields">${selection}</div><div class="actions">${wlButton("reset","Clear filters")}</div>
    ${["project","agent"].map(k => wlPager(k+"Page",k==="agent" ? "Agents" : "Projects",work.filterPages?.[k+"Page"] || 0,500,r.optionSizes?.[k])).join("")}</details>
    <div class="wl-between"><h3>${peak ? "Peak · " + esc(peak.key) : "Usage"}</h3><strong>${peak ? esc(wlMapLabel(peak)) : "—"}</strong></div>
    <div class="wl-map" data-grain="${work.grain}">
      <div class="wl-axis">${labels.map(label => `<span>${esc(label)}</span>`).join("")}</div>
      <div class="wl-y">${rows.map(row => `<span>${esc(row)}</span>`).join("")}</div>
      <div class="wl-grid" role="group" aria-label="Activity by date">${cellHtml}</div></div>
    <div class="wl-legend">Less ${[0,1,2,3,4].map(n => `<i class="wl-cell" data-level="${n}"></i>`).join("")} More</div>
    <div class="wl-box" id="wlReadout" role="status">${peak ? esc(wlCellText(r.cells[chosen])) : esc(msg)}</div>
    ${wlPattern(r.cells)}${wlNote(help)}${work.grain === "hour" ? wlNote("Last seven dates in the report timezone. Repeated clock hours are combined.") : ""}
    ${work.grain === "week" ? wlNote("Weeks start on Monday. The current week is partial.") : ""}`;
}

function wlMapFilter(name, value) {
  work.filterPages = {};
  if (name === "provider") work.filters = work.filters.computer ? {computer:work.filters.computer} : {};
  if (value) work.filters[name] = value;
  else delete work.filters[name];
  work.selected = null;
  loadWorkload();
}

const wlEventNames = { starts:"Plan starts", renewal:"Est. renewal", pastReset:"Observed rollover", reset:"Next reported reset", out:"Observed exhausted", estimate:"May run out" };
function wlCalendar(r) {
  if (!r.month) return wlNote("Reconnect to view account-wide renewals and resets.");
  const month = r.month.slice(0,7);
  const today = r.today.slice(0,7) === month;
  const day = new Date(r.month + "T12:00:00Z");
  const gap = (day.getUTCDay()+6)%7;
  const count = new Date(Date.UTC(day.getUTCFullYear(),day.getUTCMonth()+1,0)).getUTCDate();
  const selected = work.selected || (today ? Number(r.today.slice(-2)) : Number(r.entries[0]?.date.slice(-2)) || 1);
  const dates = Array.from({length:count},(_,i) => {
    const n = i+1;
    const active = r.plans.filter(p => p.from <= n && p.through >= n);
    const key = month + "-" + String(n).padStart(2,"0");
    const items = r.entries.filter(e => e.date === key);
    const flags = [...new Set(items.map(e => ["starts","renewal"].includes(e.kind) ? "charge" : ["out","estimate"].includes(e.kind) ? "out" : "reset"))];
    return `<button data-wl="date" data-val="${n}" type="button" class="wl-day" aria-pressed="${n===selected}"
      aria-label="${esc(key + ", " + items.length + " events, " + active.length + " plans")}" ${key === r.today ? 'aria-current="date"' : ""}
      tabindex="${n===selected ? 0 : -1}" style="${n===1 ? "grid-column:" + (gap+1) : ""}">${n}
      <span>${flags.map(f => `<i class="${f}"></i>`).join("")}</span></button>`;
  }).join("");
  const active = r.plans.filter(p => p.from <= selected && p.through >= selected);
  const charges = r.entries.filter(e => e.kind === "renewal" && e.date >= r.today);
  const line = e => `<div class="wl-event" data-kind="${e.kind}"><span><b>${esc(e.name)}</b>
    <small>${wlEventNames[e.kind]}${e.stale ? " · old reading" : ""}${e.until ? " · reset due " + esc(e.until) : ""}</small></span>
    <strong>${esc(e.time || wlUsd(e.amount))}</strong></div>`;
  const picked = r.entries.filter(e => Number(e.date.slice(-2)) === selected);
  const agenda = new Map();
  for (const item of r.entries) {
    if (!agenda.has(item.date)) agenda.set(item.date,[]);
    agenda.get(item.date).push(item);
  }
  return `<div class="wl-between">${wlButton("prev","‹",false,'aria-label="Previous month" ' + (work.offset <= -12 ? "disabled" : ""))}
    <strong>${wlDate(r.month,{year:"numeric",month:"long"})}</strong>
    ${wlButton("next","›",false,'aria-label="Next month" ' + (work.offset >= 12 ? "disabled" : ""))}</div>
    ${charges.length ? datum("Upcoming renewals",fmtMoney(charges.reduce((n,e) => n+e.amount,0))) : ""}
    <div class="wl-calendar">${["M","T","W","T","F","S","S"].map(d => `<b>${d}</b>`).join("")}${dates}</div>
    <div class="wl-legend"><i class="charge"></i>Plan <i class="reset"></i>Reset <i class="out"></i>Limit</div>
    <h3>${wlDate(month+"-"+String(selected).padStart(2,"0"))}</h3>
    ${active.length > 3 ? `<details><summary>${active.length} overlapping plans</summary>${active.map(p=>wlNote(p.name)).join("")}</details>` :
      active.length ? wlNote((active.length > 1 ? active.length + " overlapping plans · " : "Active · ") + active.map(p => p.name).join(", ")) : ""}
    ${picked.map(line).join("") || wlNote("No events recorded for this day.")}
    <details><summary>Month agenda · ${r.entries.length}</summary>${[...agenda].map(([date,items]) => `<details><summary>${wlDate(date)} · ${items.length} ${items.length===1?"event":"events"}</summary>${items.map(line).join("")}</details>`).join("")}</details>
    ${wlNote("Renewals use saved term dates. Charges are estimates. A past reset requires a lower reading in the next window. Exhaustion requires a 100% reading.")}`;
}

function wlChartAction(action,val,button) {
  if (action === "cell") {
    work.selected = Number(val);
    for (const b of workRoot().querySelectorAll("button.wl-cell")) {
      b.tabIndex = b === button ? 0 : -1;
      b.setAttribute("aria-pressed", String(b === button));
    }
    wl("Readout").textContent = wlCellText(work.report.cells[work.selected]);
    return;
  }
  if (action === "date") work.selected = Number(val);
  if (action === "more") work.count += 20;
  if (action === "trend") work.trend = val;
  if (action === "by") {
    work.by = val; work.count = 10;
    if (work.listPage) { work.listPage = 0; return loadWorkload(); }
  }
  if (action === "listPage") { work.listPage = Math.max(0,work.listPage+Number(val)); work.count=10; return loadWorkload(); }
  if (["agentPage","projectPage"].includes(action)) {
    work.filterPages[action] = Math.max(0,(work.filterPages[action] || 0) + Number(val));
    return loadWorkload();
  }
  if (["metric","grain","reset"].includes(action)) work.filterPages = {};
  if (action === "metric") {
    if (val === "quota" || work.metric === "quota") work.filters = work.filters.provider ? {provider: work.filters.provider} : {};
    work.metric = val; work.selected = null;
    return loadWorkload();
  }
  if (action === "grain") { work.grain = val; work.selected = null; return loadWorkload(); }
  if (action === "reset") { work.filters = {}; work.selected = null; return loadWorkload(); }
  if (action === "days") { work.days = Number(val); work.listPage=0; work.count=10; return loadWorkload(); }
  if (action === "prev" || action === "next") {
    work.selected = null; work.offset += action === "next" ? 1 : -1; return loadWorkload();
  }
  paintWorkload();
  workRoot().querySelector(`[data-wl="${action}"]${val ? '[data-val="' + val + '"]' : ""}`)?.focus({ preventScroll:true });
}

document.addEventListener("keydown", e => {
  const target = e.target.closest("#wlRoot [data-wl=cell],#wlRoot [data-wl=date]");
  if (!target) return;
  const buttons = [...workRoot().querySelectorAll("[data-wl=" + target.dataset.wl + "]")];
  const day = work.page === "map" && work.grain === "day";
  const x = day ? 7 : 1;
  const y = work.page === "calendar" ? 7 : day ? 1 : wlColumns();
  const at = buttons.indexOf(target);
  const step = {ArrowRight:x, ArrowLeft:-x, ArrowUp:-y, ArrowDown:y, Home:-at, End:buttons.length-1-at}[e.key];
  if (step == null) return;
  e.preventDefault();
  const next = buttons[at+step];
  if (next) { next.focus(); next.click(); }
});
