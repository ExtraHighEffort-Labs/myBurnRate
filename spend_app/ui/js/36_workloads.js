/* Workloads use the same dialog and account epoch as Spend. No browser storage. */
const workNames = { planner: "Plan a workload", efficiency: "Agent efficiency", map: "Usage heatmap", week: "Weekly report", calendar: "Renewals & resets" };
const work = { seq: 0, page: "", report: null, week: null, timer: 0, key: "", epoch: 0 };
const wl = id => document.getElementById("wl" + id);
const workRoot = () => wl("Root");
const wlPct = x => x == null ? "—" : (x > 0 && x < 0.1 ? "<0.1" : Number(x.toFixed(1))) + "%";
const wlMoney = r => !r || r.usd == null ? "—" : (r.unpriced ? "≥" : "") + fmtMoney(r.usd);
const wlUtcDate = key => new Date(key + "T12:00:00Z");
const wlDate = (key, opts = { month: "short", day: "numeric" }) =>
  wlUtcDate(key).toLocaleDateString(undefined, { ...opts, timeZone: "UTC" });
const wlTime = stamp => stamp ? new Date(stamp).toLocaleString(undefined, {
  month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: work.report.timezone
}) : "—";
const wlSpan = r => wlDate(r.from) + " – " + wlDate(r.through);
const wlNote = (text, warn = false) => `<p class="wl-note${warn ? " wl-warn" : ""}">${esc(text)}</p>`;
const wlButton = (action, label, primary = false, extra = "") =>
  `<button type="button" class="action ${primary ? "primary" : "quiet"}" data-wl="${action}" ${extra}>${esc(label)}</button>`;
const wlPick = (name, title, list, current) => `<label class="wl-field"><span>${esc(title)}</span>
  <select name="${name}">${list.map(([key,label]) => `<option value="${esc(key)}"${String(key) === String(current) ? " selected" : ""}>${esc(label)}</option>`).join("")}</select></label>`;
const wlPills = (name, entries, selected, label) => `<div class="picks wl-picks" role="group" aria-label="${esc(label)}">${entries.map(([key,title]) =>
  `<button type="button" data-wl="${name}" data-val="${key}" aria-pressed="${String(key) === String(selected)}">${esc(title)}</button>`).join("")}</div>`;
const wlNum = (name, label, value, max) => `<label class="wl-field"><span>${label}</span>
  <input name="${name}" type="number" required min="1" max="${max}" step="1" value="${Number(value)}"></label>`;
const wlRange = (band, fmt) => band ? (fmt(band[0]) === fmt(band.at(-1)) ? fmt(band[0]) : fmt(band[0]) + " – " + fmt(band.at(-1))) : "—";
const wlScope = r => r.scope === "local-fallback" ? "This computer only · server unavailable" :
  r.scope === "computer" ? "Selected computer" : "All computers";
const wlMachine = page => ["calendar","planner"].includes(page) ? "all" : state.machine || "all";

function resetWorkloads() {
  wlSetWatch(null,null);
  wlWatch.restored=false;
  work.seq++;
  work.epoch++;
  clearTimeout(work.timer);
  Object.assign(work, { report: null, week: null, digest: null, key: "", page: "" });
  wl("Weekly").removeAttribute("title");
  if (workRoot() && cardOpen()) closeCard();
}

async function wlRequest(query) {
  const epoch = usageViewEpoch;
  const generation = work.epoch;
  if (!apiHas("fetch_workloads")) throw Error("Workload history requires an updated desktop service.");
  const answer = await window.pywebview.api.fetch_workloads({ ...query, viewEpoch: epoch });
  if (epoch !== usageViewEpoch || generation !== work.epoch || (answer?.ok && (answer.viewEpoch ?? null) !== epoch))
    throw Error("Connection changed. Reopen the report.");
  if (!answer?.ok || answer.report?.section !== query.section || answer.report.machine !== query.machine)
    throw Error(answer?.error || "This report is unavailable.");
  return answer.report;
}

/* The weekly launcher and scheduled digest can race on startup. Read the closed week once. */
async function wlLatestWeek(machine, refresh = false) {
  const key = work.key, epoch = usageViewEpoch;
  const same = item => item?.machine === machine && item.key === key && item.epoch === epoch;
  if (!refresh && same(work.week) && Date.now() - work.week.at < 30000) return work.week.r;
  if (!refresh && same(work.digest)) return work.digest.pending;
  const request = { key, epoch, machine, pending: wlRequest({ section: "week", machine }) };
  work.digest = request;
  try {
    const r = await request.pending;
    if (request === work.digest && work.key === key && machine === wlMachine("week") && epoch === usageViewEpoch) {
      work.week = { key, epoch, machine, r, at: Date.now() };
      wl("Weekly").title = wlSpan(r) + " · " + fmtTokens(r.current.tokens) + " recorded tokens";
    }
    return r;
  } finally {
    if (request === work.digest) work.digest = null;
  }
}

/* One digest after a week closes, even if the app was asleep on Monday. */
function queueWeeklyReport(report) {
  if (!apiHas("fetch_workloads") || !report.generatedAt || report.scope === "unavailable" || document.hidden) return;
  const at = new Date(report.generatedAt);
  if (!Number.isFinite(at.getTime())) return;
  let parts;
  try {
    parts = new Intl.DateTimeFormat("en-CA", { timeZone: report.timezone || "UTC", year:"numeric", month:"2-digit", day:"2-digit" }).formatToParts(at);
  } catch { return; }
  const part = name => Number(parts.find(p => p.type === name)?.value);
  const local = new Date(Date.UTC(part("year"), part("month") - 1, part("day")));
  local.setUTCDate(local.getUTCDate() - (local.getUTCDay() + 6) % 7);
  const machine = wlMachine("week");
  const key = machine + local.toISOString();
  if (key === work.key) return;
  work.week = null;
  wl("Weekly").removeAttribute("title");
  work.key = key;
  clearTimeout(work.timer);
  work.timer = setTimeout(async () => {
    if (work.key !== key || machine !== wlMachine("week")) return;
    try { await wlLatestWeek(machine); }
    catch { if (key === work.key) work.key = ""; }
  }, 4000);
}

function wlFrame(text) {
  showCard({ title: workNames[work.page], body: `<div id="wlRoot">
    ${wlPills("page", [["planner","Plan"],["efficiency","Efficiency"],["map","Map"],["week","Week"],["calendar","Calendar"]], work.page, "Workload views")}
    <div id="wlStatus" role="status">${esc(text)}</div><div id="wlBody"></div></div>` });
}

function openWorkload(page, preview = false) {
  if (!Object.hasOwn(workNames, page)) return;
  Object.assign(work, { page, preview, report: null, preset: "", offset: 0, days: 7, by: "provider", filters: {}, grain: "day", metric: "tokens", trend: "tokens",
    selected: null, choice: null, count: 10, listPage: 0, filterPages: {}, share: { metric: "tokens", tone: "fuel", shape: "wide", cache: true } });
  wlFrame("Reading recorded usage…");
  loadWorkload();
}

async function loadWorkload(extra = {}) {
  const { page, days, offset, filters, grain } = work;
  const seq = ++work.seq;
  const machine = wlMachine(page);
  const query = { section: page, days, offset, machine, grain, ...filters, ...extra };
  if (page === "map") Object.assign(query,work.filterPages,{metric:work.metric});
  if (page === "efficiency") query.listPage = work.listPage;
  const body = wl("Body");
  const focus = document.activeElement;
  const expanded = extra.action === "classify" ? [...body.querySelectorAll("details[open] select")].map(s => s.name) : [];
  const oldTop = document.getElementById("sheet").scrollTop;
  wl("Status").textContent = "Reading recorded usage…";
  body.setAttribute("aria-busy", "true");
  body.inert = true;
  try {
    const r = page === "week" && !offset ? await wlLatestWeek(machine,extra.refresh) : await wlRequest(query);
    if (!workRoot() || seq !== work.seq || machine !== wlMachine(page) || !body.isConnected) return;
    work.report = r;
    if (page==="planner") wlSetWatch(r.pending?.start,r.live);
    wl("Status").textContent = (r.demo ? "Sample data · " : "") + wlScope(r) + " · " + r.timezone;
    paintWorkload();
    if (expanded.length) for (const select of body.querySelectorAll("details select")) {
      if (expanded.includes(select.name)) select.closest("details").open = true;
    }
    if (extra.action) cardLive.textContent = extra.action === "classify" ? "Session label saved on this computer" : "Workload updated";
    if (focus && focus !== document.body && (focus.name || focus.dataset.wl)) {
      const next = [...body.querySelectorAll("button,input,select")].find(el => focus.name ? el.name === focus.name :
        el.dataset.wl === focus.dataset.wl && el.dataset.val === focus.dataset.val);
      body.inert = false;
      if (next) next.focus({ preventScroll: true });
    }
    document.getElementById("sheet").scrollTop = oldTop;
    if (work.preview && wl("Share")) {
      body.inert = false;
      wl("Share").focus({preventScroll:true});
      wl("Share").scrollIntoView({block:"start"});
      work.preview = false;
    }
  } catch (error) {
    if (seq !== work.seq || !body.isConnected) return;
    wl("Status").textContent = error.message || "Report unavailable.";
    if (extra.action === "classify" && focus?.options) {
      const original = [...focus.options].find(o => o.defaultSelected);
      focus.value = original?.value || "";
    }
    if (!extra.action) body.innerHTML = wlButton("retry", "Try again");
  } finally {
    if (seq === work.seq) { body.inert = false; body.removeAttribute("aria-busy"); }
  }
}

function paintWorkload() {
  const r = work.report;
  if (!workRoot() || !r) return;
  const byPage = { planner: wlPlanner, efficiency: wlEfficiency, map: wlMap, week: wlWeek, calendar: wlCalendar };
  wl("Body").innerHTML = byPage[work.page](r);
  if (work.page === "week") paintWeekPreview();
}

const wlKinds = [["research","Research"],["implementation","Implementation"],["debugging","Debugging"],["review","Review"],["swarm","Swarm"]];
const wlKindName = kind => wlKinds.find(([k]) => k === kind)?.[1] || "Unclassified";
const wlEfforts = [["any","Any effort"],["minimal","Minimal"],["low","Low"],["medium","Medium"],["high","High"],["xhigh","Extra high"],["max","Max"]];
const wlRisks = { unknown: "No reliable fit estimate", lower: "Range fits measured limits", possible: "May run short", high: "Likely to run short", exhausted: "Allowance exhausted" };

function wlPlanner(r) {
  const f = r.forecast;
  const p = r.pending;
  const running = p ? wlRunning(p,r.live) : "";
  const presets = Object.keys(r.presets);
  const saved = presets.length ? `<div class="wl-bar">${wlPick("preset","Saved on this computer",[["","Choose a preset"],...presets.map(n => [n,n])],work.preset || "")}
    ${wlButton("remove","Remove",false,work.preset ? "" : "disabled")}</div>` : "";
  if (!f) return running + saved + wlNote("No model usage recorded over the last 28 days. Run a session and refresh to start planning.") + wlHistory(r);
  const c = work.choice || f.config;
  const providers = [...new Map(r.choices.map(t => [t.provider, t.name]))];
  const models = r.choices.filter(t => t.provider === c.provider).map(t => [t.model,t.modelName]);
  return running + saved + (r.limited ? wlNote("Showing the 200 most active provider and model pairs.") : "") + `<form id="wlPlan">
    <div class="wl-fields">${wlPick("provider","Provider / tool",providers,c.provider)}${wlPick("model","Model",models,c.model)}
    ${wlPick("kind","Workload",wlKinds,c.kind)}${wlPick("effort","Reasoning",wlEfforts,c.effort)}
    ${wlNum("agents","Parallel agents",c.agents,128)}${wlNum("minutes","Minutes per agent",c.minutes,10080)}</div>
    ${wlAgentFields(c)}
    <div class="actions">${r.demo ? "" : wlButton("preset","Save preset")}
      <button class="action primary" type="submit">Estimate workload</button></div>
    <div id="wlSave" hidden><label class="wl-field">Preset name<input name="label" maxlength="32" autocomplete="off" placeholder="Morning review"></label>
      ${wlButton("save","Save here",true)}</div></form>
    <div id="wlAnswer" aria-live="polite">${work.choice ? wlNote("Estimate to update the ranges.") : wlForecast(f,r)}</div>
    ${wlHistory(r)}`;
}

function wlHistory(r) {
  if (!r.totalCompleted) return "";
  return `<details><summary>Checked runs · ${r.totalCompleted}</summary>${r.completed.map(item =>
    `<h3>${esc(item.kind)} · ${item.agents} × ${esc(item.model)}</h3>${wlNote(wlTime(item.end) + " · " + item.elapsed + " min recorded / " + item.minutes + " planned")}
    ${item.tokens ? datum("Recorded tokens",fmtTokens(item.tokens.tokens)) + datum("Original token range",wlRange(item.tokens.forecast,fmtTokens)) +
        wlNote((item.tokens.errorPct==null ? "Unscored" : wlPct(item.tokens.errorPct)+" token error") + " · "+item.tokens.agentMinutes+" active agent-min · "+item.tokens.peak+" peak sessions · "+item.tokens.children+" linked children · "+wlPct(item.tokens.cachePct)+" cache reuse") : ""}
    ${(item.updates || []).map(u=>datum(Math.floor(u.minute) + " min · revised error",wlPct(u.errorPct))).join("")}
    ${item.actuals.map(a => datum(a.limit + " · measured", wlPct(a.actual)) + datum("Original estimate", wlRange(a.forecast,wlPct)) +
      wlNote(a.inside == null ? (Object.hasOwn(item.rates, a.limit) ? "Used for calibration only" : "Reading recorded · excluded from calibration") : a.inside ? "Inside range" : "Outside range",a.inside === false)).join("")}`).join("")}
    ${wlButton("clear","Clear calibration history")}</details>`;
}

function wlForecast(f,r) {
  const b = f.backtest;
  const config = f.config;
  const note = f.effortMatched ? "Matched reasoning effort." : config.effort === "any" ? "All efforts." : "Too few matching sessions. Using all efforts.";
  const summary = `<div class="wl-box"><h2 class="verdict">${wlRisks[f.risk]}</h2>
    ${datum("Estimated tokens",wlRange(f.range,fmtTokens))}
    ${f.range && f.range[0] !== f.range[2] ? datum("Middle estimate",fmtTokens(f.range[1])) : ""}
    ${wlNote(f.samples + " recent sessions · " + note)}
    ${wlPlanBasis(f)}
    ${f.basis?.basis==="history" && f.recentSamples >= 3 ? wlNote("The middle estimate uses " + f.recentSamples + " sessions from the past 6 hours. The range uses all " + f.samples + " matching sessions.") : ""}
    ${wlNote(f.kindMatched ? "Matched " + wlKindName(config.kind) + " sessions." : (f.kindMatches || 0) + "/3 matching sessions · Using all workload types. Label past sessions in Efficiency → Agent.")}
    ${b.tested ? wlNote("Historical baseline · " + b.inside + " of " + b.tested + " sessions in range · " + wlPct(b.medianErrorPct) + " median error", b.medianErrorPct > 20) : wlNote("Too little history to validate token estimates.")}
    ${b.medianErrorPct > 20 ? wlNote("Token use varies widely. Leave headroom and check the meter during the run.") : ""}
    ${f.windows.length ? "" : wlNote("No subscription window reported. Token usage alone cannot establish remaining allowance.")}</div>`;
  const lanes = f.windows.map(w => {
    const visible = w.fresh && r.scope === "all-computers";
    const why = !visible ? "Reading missing or stale" : w.risk === "exhausted" ? "Allowance exhausted" :
      w.spansReset ? "Resets during this run" : !w.range ? "Need 3 comparable observations" :
      w.fitLimited ? "Limited accuracy evidence" : w.marginLimited ? "Too close to call" : wlRisks[w.risk];
    const band = w.range && w.left > 0 && visible && !w.spansReset;
    const fill = band ? Math.min(100,w.range[0] / w.left * 100) : 0;
    const high = band ? Math.min(100,w.range[2] / w.left * 100) : 0;
    return `<section class="wl-window"><div class="wl-between"><b>${esc(w.limit)} · ${visible ? esc(wlPct(w.left)) + " left" : "Unavailable"}</b>
      <span class="chip${["possible","high","exhausted"].includes(w.risk) ? " is-warn" : ""}">${esc(why)}</span></div>
      ${band ? `<div class="wl-range" aria-hidden="true"><i style="width:${fill}%"></i><s style="width:${high-fill}%"></s></div>` : ""}
      ${datum("Estimated use",wlRange(w.range,wlPct))}
      ${w.range && w.range[0] !== w.range[2] ? datum("Middle estimate",wlPct(w.range[1])) : ""}
      ${datum("Left afterward",wlRange(w.after,wlPct))}
      ${w.decisionRange && w.decisionRange[2]>w.range[2] ? wlNote("Safety check uses "+wlPct(w.decisionRange[2])+" from a smaller configuration.",true) : ""}
      ${w.fitLimited ? wlNote("The range fits, but a favorable verdict needs at least 5 earlier checks with 80% or more in range.",true) : ""}
      ${w.marginLimited ? wlNote("Past changes were all in whole percentage points. The upper estimate leaves less than one point to spare.",true) : ""}
      ${wlNote("Confidence " + w.confidence + " · " + (w.tuned ? w.samples + " matching runs" : w.samples + (w.kindMatched ? " " + wlKindName(config.kind) + " intervals" : " intervals across workloads") + " · " + w.matched + "/3 matching runs"))}
      ${w.at ? wlNote("Read " + wlTime(w.at) + " · Reset " + wlTime(w.reset)) : ""}
      ${w.backtest?.tested ? wlNote(w.backtest.inside + " of " + w.backtest.tested + (w.tuned ? " calibrated runs" : " historical intervals") + " inside the range" +
        (w.backtest.medianErrorPoints == null ? "" : " · " + wlPoints(w.backtest.medianErrorPoints) + " median error")) :
        w.tuned ? wlNote("Tracking future runs will check this personalized estimate.") : ""}</section>`;
  }).join("");
  const s = f.suggestion;
  return summary + lanes + (s ? `<div class="wl-box"><b>Leave 10% of what’s left</b><div class="actions">
    ${s.agents ? wlButton("fewer","Try " + s.agents + " agents") : ""}${s.minutes ? wlButton("shorter","Try " + s.minutes + " min") : wlNote("Wait for a reset.")}</div></div>` : "") +
    `<details><summary>How reliable is this?</summary>
    ${wlNote("Each active agent-hour represents twelve occupied 5-minute intervals. Independent agents run for the full plan. Coordinated workers use your active share. No other traffic is assumed.")}
    ${wlNote("Recent rates need 3 matching sessions in 6 hours, including one at least as long as the plan per agent. The planner sets aside the fastest and slowest and uses the geometric mean of the rest. Otherwise it uses the historical median.")}
    ${wlNote("Quota estimates use measured intervals for each window and protect against lower estimates when adding agents. Percentages are points of the full allowance.")}
    ${wlNote("Automatic context uses later activity when one recent session is detected. Fresh compares the first three active intervals with later usage. These are estimates of session stage.")}
    ${wlEvidence(f.basis?.model,"Token model before adjustments","tokens")}
    ${f.windows.map(w=>wlEvidence(w.modelFit,w.limit,"quota") + (w.parallelIntervals!=null ? wlNote(w.parallelIntervals+" intervals with concurrent activity in this history.") : "") +
      (w.mix?.active ? wlNote("Token mix can refine live readings · "+w.mix.tested+" historical checks.") : "")).join("")}
    ${wlNote("After three comparable runs in 28 days with the same model, workload, effort and agent count, their measured rates replace the pooled quota estimate.")}
    ${wlNote("Historical checks replay earlier usage at the recorded active time with today’s labels. Only tracked runs compare against a saved estimate. The planner cannot predict how long agents will stay busy.")}</details>` +
    (r.demo || r.pending || r.scope!=="all-computers" || (!f.range && !f.windows.some(w => w.fresh && w.left > 0)) ? "" :
      `<div class="actions">${wlButton("start","Track this run",true)}</div>${wlNote("Stores this estimate locally. Start your " + config.kind + " separately.")}`);
}

function wlConfig() {
  const form = wl("Plan");
  if (!form || !form.reportValidity()) return null;
  const { provider, model, effort, kind, agents, minutes, context, layout, workerPct } = Object.fromEntries(new FormData(form));
  return { provider, model, effort, kind, agents: Number(agents), minutes: Number(minutes),
    ...(context && context!=="auto" ? {context} : {}),
    ...(layout==="coordinated" ? {layout,workerPct:Number(workerPct)} : {}) };
}

function wlSubmit(action, config = wlConfig(), name = "") {
  if (!config && !["discard","finish","remove","clear"].includes(action)) return;
  work.choice = null;
  work.preset = "";
  loadWorkload({ action, config, name });
}

document.addEventListener("submit", e => {
  if (e.target.id === "wlPlan") { e.preventDefault(); wlSubmit("estimate"); }
});
document.addEventListener("input", e => {
  if (e.target.closest("#wlPlan") && e.target.name !== "label")
    wl("Answer").innerHTML = wlNote("Estimate to update the ranges.");
});
document.addEventListener("change", e => {
  if (!e.target.closest("#wlRoot")) return;
  const { name, value } = e.target;
  if (name==="layout" && work.page==="planner") {
    wl("Workers").hidden=value!=="coordinated";
    wl("Plan").elements.workerPct.disabled=wl("Workers").hidden;
  }
  if (work.page === "efficiency" && /^tag-[a-f0-9]{20}$/.test(name)) {
    return loadWorkload({ action: "classify", sessionKey: name.slice(4), kind: value });
  }
  if (name === "preset") {
    work.preset = value;
    const preset = work.report.presets[value];
    work.choice = preset && work.report.choices.some(row => row.model === preset.model && row.provider === preset.provider) ? preset : null;
    paintWorkload();
    if (preset && !work.choice) wl("Status").textContent = "This preset has no matching usage in the last 28 days.";
    wl("Root").querySelector('[name="preset"]').focus();
  } else if (name === "provider" && work.page === "planner") {
    const select = wl("Plan").elements.model;
    select.replaceChildren(...work.report.choices.filter(c => c.provider === value).map(c => new Option(c.modelName, c.model)));
  } else if (work.page === "map") wlMapFilter(name,value);
  else if (work.page === "week") wlCustomize(e.target);
});

document.addEventListener("click", async e => {
  const launcher = e.target.closest("[data-work]");
  if (launcher) return openWorkload(launcher.dataset.work);
  const button = e.target.closest("#wlRoot [data-wl]");
  if (!button || button.disabled) return;
  const { wl: action, val } = button.dataset;
  if (action === "page") return openWorkload(val);
  if (action === "refreshRun") return wlRefreshRun();
  if (action === "useDuty") {
    const f=work.report.forecast;
    return wlSubmit("estimate",{...f.config,workerPct:f.basis.observedWorkerPct});
  }
  if (action === "retry") return loadWorkload({ refresh: true });
  if (action === "preset") { wl("Save").hidden = false; wl("Plan").elements.label.focus(); return; }
  if (action === "save") return wlSubmit(action,wlConfig(),wl("Plan").elements.label.value);
  if (action === "remove") return wlSubmit(action,null,work.preset);
  if (action === "clearLabels") {
    if (button.dataset.confirm) return loadWorkload({action});
    button.dataset.confirm = "yes"; button.textContent = "Confirm clearing all local labels"; return;
  }
  if (action === "clear" && !button.dataset.confirm) {
    button.dataset.confirm = "yes"; button.textContent = "Confirm clearing checked runs"; return;
  }
  if (["finish","discard","clear"].includes(action)) return wlSubmit(action,null);
  if (action === "start") return wlSubmit(action);
  if (["fewer","shorter"].includes(action)) {
    const f = work.report.forecast;
    const key = action === "fewer" ? "agents" : "minutes";
    return wlSubmit("estimate",{ ...f.config, [key]: f.suggestion[key] });
  }
  if (action === "copy") return copyWeekPreview(button);
  wlChartAction(action,val,button);
});

document.getElementById("sheet").addEventListener("close", () => {
  if (!cardOpen()) { work.seq++; work.report = null; work.preset = ""; }
});
