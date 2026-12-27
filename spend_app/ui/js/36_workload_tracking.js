/* Live tracking stays scoped to the current desktop account. Never submit a changed plan on a timer. */
const wlMethods = { history:"Historical rates", weighted:"Recency-weighted median", neighbors:"Similar durations",
  quantile:"Median regression", boosted:"Boosted trees", ensemble:"Local ensemble", mix:"Token mix",
  phase:"Session phase", roles:"Coordinator and workers", tracked:"Confirmed runs" };
const wlContexts = [["auto","Automatic"],["fresh","Fresh session"],["continuing","Continuing session"]];
const wlLayouts = [["independent","Independent"],["coordinated","Coordinator + workers"]];
const wlWatch = { id:null, timer:0, revision:0, loading:false, restored:false };

function wlAgentFields(c) {
  const coordinated = c.layout === "coordinated";
  return `<div class="wl-fields">
    ${wlPick("context","Starting context",wlContexts,c.context || "auto")}
    ${wlPick("layout","Agent layout",wlLayouts,c.layout || "independent")}</div>
    <div id="wlWorkers"${coordinated ? "" : " hidden"}>
      ${wlNum("workerPct","Active time per worker (%)",c.workerPct ?? 100,100)}
      ${wlNote("The count includes one coordinator active for the full run. Set a smaller share for workers that wait or finish early.")}</div>`;
}

function wlPlanBasis(f) {
  const b=f.basis;
  if (!b) return "";
  const source = b.basis === "history" && f.recentSamples >= 3 ? "Recent pace" : wlMethods[b.basis];
  const phase = b.context === "pooled" ? "All session stages" : !b.phaseMatched ? "Limited evidence for this stage · using all stages" :
    (b.context === "fresh" ? "Opening activity" : "Later activity") + (b.cachePct == null ? "" : " · " + wlPct(b.cachePct) + " typical cache reuse");
  return wlNote(source + " · " + Number(b.agentHours.toFixed(2)) + " active agent-hours") +
    wlNote(phase + (f.config.context ? "" : " · " + b.activeContexts + " recently active")) +
    (f.config.layout === "coordinated" ? wlNote(b.roleMatched ? "Uses observed rates for roles with enough explicit links." :
      "Too few linked sessions to separate roles. Applying your worker activity assumption.") : "") +
    (b.tracked ? wlNote(b.tracked + " confirmed token samples · " + b.inside + " of " + b.checked + " checked runs in range") : "") +
    (b.observedWorkerPct && b.observedWorkerPct!==f.config.workerPct ?
      wlButton("useDuty","Try " + b.observedWorkerPct + "% observed worker activity") : "");
}

function wlEvidence(model, label, unit) {
  if (!model) return "";
  const name=wlMethods[model.method] || wlMethods.history;
  const fmt=n=>unit==="tokens" ? fmtTokens(n) : wlPoints(n);
  return datum(label,name) + (model.holdout ?
    wlNote(model.checks + " past checks · " + model.holdout + " reserved for comparison. Mean error using history " +
      fmt(model.baselineMae) + " · " + wlMethods[model.candidate] + " " + fmt(model.candidateMae)) :
    model.method === "tracked" ? "" : wlNote("Waiting for enough independent history to compare local models."));
}

function wlLiveInfo(live) {
  if (!live) return wlNote("Waiting for the next usage update. Estimates adjust after five minutes.");
  const a=live.actual;
  const elapsed=live.elapsed;
  const label=live.warning ? "Check the meter" : live.reason ? "Limited data" :
    elapsed>=live.planned ? "Planned time reached" : live.idle ? "Activity paused" : live.projected ? "Updating" : "Measuring";
  const fraction=Math.max(0,Math.min(100,100*elapsed/live.planned));
  const rows = live.windows.map(w => {
    const detail=w.risk==="exhausted" ? "Allowance exhausted" :
      w.broken ? "Meter changed or corrected · excluded from learning" :
      w.other ? "Other usage on this allowance · excluded from learning" :
      w.exhaustion ? "May run out by " + wlTime(w.exhaustion) :
      w.risk==="possible" ? "Upper estimate could exhaust this window" :
      w.projected ? "Estimated left at finish · " + wlRange(w.after,wlPct) :
      "Waiting for a fresh, comparable meter change";
    return `<div class="wl-window">${datum(w.limit + " · measured",w.reported == null ? "—" : wlPoints(w.reported))}
      ${w.projected ? datum("Projected total",wlRange(w.projected,wlPct)) : ""}
      ${w.mixEstimate!=null ? wlNote("Adjusted using this window’s measured relationship to token mix.") : ""}
      ${wlNote(detail,["high","possible","exhausted"].includes(w.risk))}</div>`;
  }).join("");
  return `<div class="wl-between"><b>${Math.floor(elapsed)} / ${live.planned} min</b><span class="chip${live.warning ? " is-warn" : ""}">${label}</span></div>
    <div class="wl-range" aria-hidden="true"><i style="width:${fraction}%"></i></div>
    ${a ? datum("Recorded tokens",(a.partial ? "≥" : "")+fmtTokens(a.tokens)) : ""}
    ${live.forecast ? datum("Original estimate",wlRange(live.forecast,fmtTokens)) : ""}
    ${live.projected ? datum("Projected total",wlRange(live.projected,fmtTokens)) : ""}
    ${live.projected ? datum("Updated midpoint",fmtTokens(live.projected[1])) : ""}
    ${live.neighbors ? wlNote("Based on the remaining usage of " + live.neighbors + " sessions with similar starts.") : ""}
    ${live.warning ? wlNote("Usage is above plan or a limit is at risk. Review active agents before adding work.",true) : ""}
    ${live.reason ? wlNote(live.reason,true) : live.idle ? wlNote("No recent activity. Projection paused.") :
      elapsed<5 ? wlNote("Measuring the first five minutes.") : ""}
    ${a ? wlNote(a.sessions+" sessions · "+a.peak+" in the busiest 5 minutes · "+wlPct(a.cachePct)+" cache reuse") : ""}
    ${a && live.perMinute != null ? wlNote(fmtTokens(live.perMinute)+" tokens/min · "+Number(live.requestsPerMinute.toFixed(1))+" events/min · "+fmtTokens(a.reasoning)+" reasoning tokens") : ""}
    ${rows}${wlNote("Updated " + wlTime(live.at) + " · Checks saved usage every minute while visible.")}`;
}

function wlRunning(p,live) {
  return `<section class="wl-box wl-tracking" aria-label="Tracked workload">
    <div class="wl-between"><b>${esc(wlKindName(p.config.kind))} · ${p.config.agents} × ${esc(p.config.model)}</b>
    ${wlButton("refreshRun","Refresh")}</div>
    ${wlNote("Started " + wlTime(p.start) + " · " + (p.config.layout==="coordinated" ? "Coordinator + workers at " + p.config.workerPct + "%" : "Independent agents"))}
    <div id="wlLive">${wlLiveInfo(live)}</div>
    ${wlNote("Finish only if this workload was the sole consumer of its allowance. Unrelated activity can distort the result.")}
    <div class="actions">${wlButton("discard","Discard")}${wlButton("finish","Finish isolated run",true)}</div></section>`;
}

function wlSetWatch(id,live) {
  clearTimeout(wlWatch.timer);
  wlWatch.revision++;
  wlWatch.id=id;
  wlWatch.restored=true;
  const label=wl("LaunchText");
  if (label) label.textContent=!id ? "Plan a workload" : live?.warning ? "Tracked run · Check usage" : "View tracked workload";
  if (id) wlWatch.timer=setTimeout(wlRefreshRun,60000);
}

async function wlRefreshRun() {
  if (wlWatch.loading || !apiHas("fetch_workloads")) return;
  if (document.hidden) {
    if (wlWatch.id) wlWatch.timer=setTimeout(wlRefreshRun,60000);
    return;
  }
  const revision=wlWatch.revision;
  wlWatch.loading=true;
  try {
    const r=await wlRequest({section:"planner",machine:"all",action:"monitor"});
    if (revision!==wlWatch.revision) return;
    wlSetWatch(r.tracking,r.live);
    if (work.report?.pending && work.page==="planner" && wl("Live")) {
      if (r.tracking!==work.report.pending.start) {
        wl("Live").innerHTML=wlNote("This tracked run changed. Reopen the planner.",true);
        return;
      }
      if (r.live?.warning && !work.report.live?.warning) cardLive.textContent="Check usage on the tracked workload";
      work.report.live=r.live;
      wl("Live").innerHTML=wlLiveInfo(r.live);
    }
  } catch {
    if (revision===wlWatch.revision && wlWatch.id) {
      wlSetWatch(wlWatch.id,null);
      if (wl("Live")) wl("Live").innerHTML=wlNote("Live readings unavailable. Retrying in one minute.",true);
    }
  } finally { wlWatch.loading=false; }
}
