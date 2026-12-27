"""Exercise the built desktop with synthetic reports, including keyboard and photo privacy."""

import json

import pytest

from spend_app.db import connect, initialize
from spend_app.subscriptions import add_subscription
from spend_app.workload_desktop import _planner
from tests_spend.test_api import make_settings
from tests_spend.test_page_math import plain, run_page
from tests_spend.test_wealthfront_ui import (
    FAST,
    browser,
    build_page,
    needs_chrome,
    probe,
)
from tests_spend.test_workloads import CONFIG, report, seed


def fixture(tmp_path):
    settings = make_settings(tmp_path / "desktop.db")
    initialize(settings.database_path)
    seed(settings)
    with connect(settings.database_path) as db:
        for name in ("Northwind team", "Studio"):
            add_subscription(
                db,
                tool_key="custom",
                name=name,
                amount_usd=25,
                cadence="monthly",
                start_date="2026-11-21",
                end_date=None,
            )
        db.commit()
    book = {"completed": [], "presets": {"Review": CONFIG}}
    r = report(settings)
    active = _planner(
        r,
        {
            "action": "start",
            "config": {**CONFIG, "layout": "coordinated", "workerPct": 50},
        },
        {"completed": [], "presets": {}},
    )
    active["live"] = {
        "actual": {
            "tokens": 28000,
            "partial": False,
            "sessions": 2,
            "peak": 2,
            "cachePct": 88,
            "reasoning": 400,
        },
        "forecast": active["pending"]["range"],
        "projected": [30000, 42000, 71000],
        "elapsed": 10,
        "planned": 30,
        "warning": True,
        "at": r["generatedAt"],
        "perMinute": 2800,
        "requestsPerMinute": 2,
        "neighbors": 10,
        "windows": [
            {
                "limit": "weekly",
                "reported": 10,
                "projected": [12, 20, 22],
                "after": [0, 6],
                "risk": "high",
                "exhaustion": r["windows"][0]["reset"],
            }
        ],
    }
    return {
        "active": active,
        "planner": _planner(r, {"config": CONFIG}, book),
        "large": _planner(r, {"config": {**CONFIG, "agents": 4}}, book),
        "efficiency": report(settings, "efficiency"),
        "week": report(settings, "week"),
        "calendar": report(settings, "calendar"),
        "maps": {
            g: report(settings, "map", grain=g)
            for g in ("hour", "day", "week", "month")
        },
    }


def page(tmp_path, body, theme="light"):
    data = json.dumps(fixture(tmp_path)).replace("</", "<\\/")
    return build_page(
        pref=theme,
        color_scheme=theme,
        extra_css=FAST,
        init={"demo": False},
        api_js=f"""
        const records = {data};
        api.fetch_workloads = async q => {{
          window.__calls.push(['workload',q]);
          if(window.__stale) return {{ok:true, report:records.week, viewEpoch:45}};
          if(q.action==="start" || q.action==="monitor" && window.__running) {{
            window.__running=true;
            return {{ok:true,report:{{...structuredClone(records.active),tracking:records.active.pending.start}}}};
          }}
          if(q.action==="discard") window.__running=false;
          if(q.action === 'classify') {{
            for (const key of ['agent','children']) for (const row of records.efficiency.groups[key]) {{
              if(row.sessionKey === q.sessionKey) {{row.kind=q.kind;row.kindSource="user";}}
            }}
          }}
          return {{ok:true,report:structuredClone(q.section === 'map' ? records.maps[q.grain] :
             records[q.section === "planner" && q.config?.agents === 4 ? 'large' : q.section])}};
        }};
        api.copy_image_to_clipboard = async uri => {{ window.__copied=uri.startsWith("data:image/png;base64,"); return {{ok:true}}; }};
        """,
        probe=BOOT
        + body
        + "\n} catch(e){ report({error:String(e), stack:e.stack?.slice(0,320)}); }",
    )


def test_render_real_reports_in_node(tmp_path):
    actual = run_page(
        tmp_path,
        """
    const f = fixture;
    Object.assign(work,{page:"planner",report:f.planner,days:7,offset:0,count:10,selected:null,filters:{},share:{metric:"tokens",shape:"wide",tone:"mint",cache:true}});
    const plan = wlPlanner(f.planner);
    const large = wlPlanner(f.large);
    const efficiency = {};
    for(const group of ["agent","children","provider","model"]) {
      work.by=group;
      efficiency[group]=wlEfficiency(f.efficiency);
    }
    const maps = {};
    for(const grain of ["hour","day","week","month"]) {
      work.grain = grain;
      for(const metric of ["tokens","usd","quota"]) {
        work.metric = metric;
        const html = wlMap(f.maps[grain]);
        maps[grain+metric]=[(html.match(/data-wl="cell"/g)||[]).length,(html.match(/tabindex="0"/g)||[]).length, html.includes("NaN")];
      }
    }
    const calendar=wlCalendar(f.calendar);
    const week=wlWeek(f.week);
    return {plan,large,efficiency,maps,calendar,week};
    """,
        fixture=fixture(tmp_path),
    )
    assert "Range fits measured limits" in plain(actual["plan"])
    assert "Likely to run short" in plain(actual["large"])
    assert "Try 2 agents" in plain(actual["large"])
    assert "→" in plain(actual["efficiency"]["children"])
    assert "API / active hour" in plain(actual["efficiency"]["model"])
    assert actual["maps"] == {
        g + m: [n, 1, False]
        for g, n in (("hour", 168), ("day", 91), ("week", 52), ("month", 12))
        for m in ("tokens", "usd", "quota")
    }
    assert "2 overlapping plans" in plain(actual["calendar"])
    assert "Northwind" in plain(actual["week"]) and "Copy image" in plain(
        actual["week"]
    )
    assert "private-" not in json.dumps(actual)


def test_share_drawing_is_aggregate_only_and_copy_is_explicit(tmp_path):
    result = run_page(
        tmp_path,
        """
    const drawn=[];
    const ctx = { createLinearGradient(){return {addColorStop(){}};},fillText(t){drawn.push(t);},
      rect(){},beginPath(){},fillRect(){},fill(){},arc(){},stroke(){},save(){},restore(){} };
    const canvas = wl("Preview");
    canvas.getContext=()=>ctx;
    canvas.toDataURL=()=>"sample";
    workRoot().querySelector=()=>document.getElementById("copy");
    Object.assign(work,{report:fixture.week,share:{metric:"tokens",shape:"wide",tone:"mint",cache:true}});
    let copies=0;
    window.pywebview.api.copy_image_to_clipboard=async () => {copies++;return {ok:true};};
    paintWeekPreview();
    const before={text:drawn.join(" "),width:canvas.width,height:canvas.height,copies};
    wlCustomize({name:"shape",value:"square"});
    wlCustomize({name:"metric",value:"usd"});
    return copyWeekPreview(document.getElementById("copy")).then(()=>({before,after:{text:drawn.join(" "),height:canvas.height,copies}}));
    """,
        fixture=fixture(tmp_path),
    )
    assert result["before"]["copies"] == 0 and result["after"]["copies"] == 1
    assert (
        result["before"]["width"] == 1200
        and result["before"]["height"] == 630
        and result["after"]["height"] == 1200
    )
    assert "$" not in result["before"]["text"] and "$" in result["after"]["text"]
    assert not any(
        s in result["after"]["text"].lower()
        for s in ["private", "northwind", "studio", "grok"]
    )


def test_stale_response_and_escaped_labels(tmp_path):
    r = fixture(tmp_path)
    r["planner"]["choices"][0]["name"] = "<b>Northwind & Co</b>"
    out = run_page(
        tmp_path,
        """
    work.report=fixture.planner;
    const markup=wlPlanner(fixture.planner);
    usageViewEpoch=1;
    window.pywebview.api.fetch_workloads=async q=>({ok:true,report:fixture.week,viewEpoch:2});
    return wlRequest({section:"week",machine:"all"}).then(()=>false,e=>({error:e.message,markup}));
    """,
        fixture=r,
    )
    assert "changed" in out["error"] and "&lt;b&gt;Northwind &amp; Co" in out["markup"]


BOOT = """
try {
await until(() => state.report);
const find = q => document.querySelector(q);
const click = q => find(q).click();
const ready = async page => {
  if(!await until(() => work.report?.section === page && !wl("Body")?.inert && wl("Body")?.children.length))
    throw Error(page + " " + wl("Status")?.textContent);
};
const open = async page => {
  if(cardOpen()) click('[data-wl="page"][data-val="'+page+'"]');
  else click('[data-work="'+page+'"]');
  await ready(page);
};
const choose = (name,value) => {
  const field = find('#wlRoot [name="'+name+'"]');
  field.value = value;
  field.dispatchEvent(new Event('input',{bubbles:true}));
  field.dispatchEvent(new Event('change',{bubbles:true}));
};
const sheet = document.getElementById("sheet");
"""


@browser
@needs_chrome
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_workload_dialog_fit_and_contrast(tmp_path, theme):
    results = probe(
        page(
            tmp_path,
            r"""
const errors=[];
for(const section of ['planner','efficiency','map','week','calendar']) {
  await open(section);
  if(section==="planner") {
    click('[data-wl="start"]');
    await until(()=>wl("Live") && !wl("Body").inert);
  }
  if(section === "efficiency") click('[data-wl="by"][data-val="agent"]');
  workRoot().querySelectorAll('details').forEach(d=>d.open=true);
  for(const width of [304,320,336,364,380,480,760,1120]) {
    await setWidth(width);
    if(sheet.scrollWidth > sheet.clientWidth + 1) errors.push([section,width,'sheet overflow',sheet.scrollWidth,sheet.clientWidth]);
    const box=sheet.getBoundingClientRect();
    const shown=[...workRoot().querySelectorAll("*")].filter(el=>el.checkVisibility() && !el.closest("option,svg,[hidden]"));
    const controls=shown.filter(e=>e.matches("button,input,select,summary")).map(e=>[e,e.getBoundingClientRect()]);
    for(const [el,r] of controls) {
      if(r.left<box.left || r.right>box.right) errors.push([section,width,el.outerHTML.slice(0,70)]);
      for(const [other,b] of controls) {
        if(other===el || other.contains(el) || el.contains(other)) continue;
        if(Math.min(b.right,r.right)-Math.max(b.left,r.left)>1.5 && Math.min(b.bottom,r.bottom)-Math.max(b.top,r.top)>1.5)
          errors.push([section,width,"overlap",el.textContent,other.textContent]);
      }
    }
    if(width===320) for(const el of shown) {
      if(![...el.childNodes].some(n=>n.nodeType===3 && n.textContent.trim()) || el.disabled) continue;
      const ratio=textContrast(el);
      if(ratio<4.5 || parseFloat(getComputedStyle(el).fontSize)<10.5)
        errors.push([section,width,el.textContent.slice(0,35),ratio]);
    }
    if(/undefined|NaN|Invalid Date|\[object/.test(workRoot().textContent)) errors.push([section,width,"bad data"]);
  }
}
report({errors:errors.slice(0,6)});
""",
            theme,
        ),
        380,
        tmp_path,
        height=750,
        budget_ms=16000,
    )
    assert results == {"errors": []}


@browser
@needs_chrome
def test_workload_controls_and_private_image(tmp_path):
    results = probe(
        page(
            tmp_path,
            r"""
const checks={};
await open("planner");
checks.initial=find("#wlAnswer .verdict").textContent;
choose("agents","4");
checks.edited=!find("#wlAnswer .verdict");
wl("Plan").requestSubmit();
await until(()=>work.report?.forecast?.risk==="high");
checks.large=find("#wlAnswer .verdict").textContent;
click('[data-wl="fewer"]');
await until(()=>work.report?.forecast?.config.agents===2);
checks.fewer=wl("Plan").elements.agents.value;
choose("context","continuing"); choose("layout","coordinated"); choose("workerPct","50");
checks.controls=wlConfig().context==="continuing" && wlConfig().workerPct===50 && !wl("Workers").hidden;
wl("Plan").requestSubmit();
await until(()=>!wl("Body").inert && find('[data-wl="start"]'));
click('[data-wl="start"]');
await until(()=>wl("Live") && !wl("Body").inert);
checks.tracking=wl("Live").textContent.includes("Updated midpoint") && wl("Live").textContent.includes("Check the meter");
const edit=wl("Plan").elements.minutes; edit.focus(); edit.value="47";
await wlRefreshRun();
checks.unchanged=edit===document.activeElement && edit.value==="47" && wl("LaunchText").textContent.includes("Check usage");
click('[data-wl="discard"]');
await until(()=>!wl("Live") && !wl("Body").inert);
checks.stopped=!wlWatch.id && !wl("Live");
await open("efficiency");
click('[data-wl="by"][data-val="children"]');
checks.child=find(".wl-detail summary").textContent.includes("→");
click(".wl-detail summary");
const tag=find(".wl-detail select");
tag.focus();
choose(tag.name,"debugging");
await until(()=>!wl("Body").inert && find(".wl-detail summary").textContent.includes("Debugging"));
checks.labeled=find(".wl-detail").open && find(".wl-detail select").value==="debugging" && document.activeElement.name===tag.name;
click('[data-wl="by"][data-val="agent"]');
checks.sharedLabel=!!find('.wl-detail select [value="debugging"][selected]');
await open("map");
checks.grids=[];
for(const grain of ["hour","day","week","month"]){
  click('[data-wl="grain"][data-val="'+grain+'"]');
  await until(()=>work.report?.grain===grain && !wl("Body").inert);
  checks.grids.push(workRoot().querySelectorAll("button.wl-cell").length);
  const first=find('button.wl-cell'); first.focus();
  first.dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowRight",bubbles:true}));
  if(document.activeElement===first) checks.arrows=false;
}
click('[data-wl="metric"][data-val="quota"]');
await until(()=>find('[name="lane"]'));
checks.quota=wl("Readout").textContent.includes("pp");
await open("calendar");
click('[data-wl="date"][data-val="21"]');
checks.overlap=workRoot().textContent.includes("2 overlapping plans");
const seen=[];
const original=CanvasRenderingContext2D.prototype.fillText;
CanvasRenderingContext2D.prototype.fillText=function(v,...rest){seen.push(v);return original.call(this,v,...rest);};
await open("week");
checks.private=!seen.some(t=>/Northwind|Studio|private|\$|grok/i.test(t)) && seen.length>0;
choose("shape","square"); choose("tone","mint"); choose("metric","usd");
checks.square=wl("Preview").width===1200 && wl("Preview").height===1200;
checks.optin=seen.some(t=>String(t).includes("$"));
click('[data-wl="copy"]');
await until(()=>window.__copied);
checks.copied=!!window.__copied;
window.__stale=true; work.week=null;
await openWorkload("week");
await until(()=>!!find('[data-wl="retry"]'));
checks.stale=!wl("Preview") && wl("Status").textContent.includes("changed");
report(checks);
""",
        ),
        380,
        tmp_path,
        height=720,
        budget_ms=16000,
    )
    assert results == {
        "initial": "Range fits measured limits",
        "edited": True,
        "large": "Likely to run short",
        "fewer": "2",
        "controls": True,
        "tracking": True,
        "unchanged": True,
        "stopped": True,
        "child": True,
        "labeled": True,
        "sharedLabel": True,
        "grids": [168, 91, 52, 12],
        "quota": True,
        "overlap": True,
        "private": True,
        "square": True,
        "optin": True,
        "copied": True,
        "stale": True,
    }


def test_history_gaps_large_lists_and_weekly_privacy_in_node(tmp_path):
    output = run_page(
        tmp_path,
        r"""
    const {week,efficiency,maps,calendar}=fixture;
    Object.assign(work,{report:efficiency,days:7,by:"agent",count:10,listPage:1,offset:0,filters:{},filterPages:{agentPage:1},metric:"tokens",grain:"day",share:{metric:"tokens"}});
    efficiency.groupSizes.agent=593;
    efficiency.current.reasoningConflicts=2;
    efficiency.current.reasoningMissing=35;
    const detail=wlEfficiency(efficiency);
    week.drivers=[{group:"project",name:"<Northwind>",delta:5000}];
    week.current.lateEvents=20;
    const summary=wlWeek(week);
    maps.day.optionSizes.agent=1690;
    const heat=wlMap(maps.day);
    const cal=wlCalendar(calendar);
    return {detail,summary,heat,cal};
    """,
        fixture=fixture(tmp_path),
    )
    assert "151–300 of 593" in plain(output["detail"])
    assert "Reasoning exceeded output on 2 events" in plain(output["detail"])
    assert "35 events have no reasoning count" in plain(output["detail"])
    assert "501–1000 of 1,690" in plain(output["heat"])
    assert "20 events recorded or revised" in plain(output["summary"])
    assert (
        "&lt;Northwind&gt;" in output["summary"]
        and "<Northwind>" not in output["summary"]
    )
    assert "Month agenda" in plain(output["cal"])


def test_week_digest_refreshes_on_local_monday_and_clears_on_account_change(tmp_path):
    output = run_page(
        tmp_path,
        r"""
    return (async()=>{
      usageViewEpoch=7;
      const scheduled=[];
      const calls=[];
      window.setTimeout=fn=>{scheduled.push(fn);return scheduled.length;};
      window.pywebview.api.fetch_workloads=async q=>{calls.push(q);return {ok:true,viewEpoch:7,report:fixture.week};};
      const schedule=generatedAt=>queueWeeklyReport({generatedAt,scope:"all-computers",timezone:"America/New_York"});
      schedule("2026-12-21T04:59:59Z"); await scheduled.at(-1)();
      schedule("2026-12-21T05:00:00Z"); await scheduled.at(-1)();
      schedule("2026-12-21T05:01:00Z");
      const ready=!!work.week;
      resetWorkloads();
      return {ready,cleared:work.week===null,requests:calls.length,timers:scheduled.length};
    })();
    """,
        fixture=fixture(tmp_path),
    )
    assert output == {"ready": True, "cleared": True, "requests": 2, "timers": 2}


def test_weekly_launch_reuses_pending_read_and_expires_on_switch(tmp_path):
    output = run_page(
        tmp_path,
        r"""
    return (async()=>{
      usageViewEpoch=3;
      let calls=0, complete;
      window.pywebview.api.fetch_workloads = q => {
        calls++;
        const epoch=q.viewEpoch;
        return new Promise(done=>{complete=()=>done({ok:true,viewEpoch:epoch,report:fixture.week});});
      };
      const first=wlLatestWeek("all"), second=wlLatestWeek("all");
      complete();
      await Promise.all([first,second]);
      const cached=await wlLatestWeek("all");
      const after=calls;
      const pending=wlLatestWeek("all",true);
      resetWorkloads();
      complete();
      const stale=await pending.then(()=>false,()=>true);
      return {after,calls,stale,empty:work.week===null && work.digest===null,same:cached===fixture.week};
    })();
    """,
        fixture=fixture(tmp_path),
    )
    assert output == {
        "after": 1,
        "calls": 2,
        "stale": True,
        "empty": True,
        "same": True,
    }


def test_session_controls_distinguish_measured_pattern_and_intent(tmp_path):
    output = run_page(
        tmp_path,
        r"""
    const e=fixture.efficiency;
    work.report=e;
    const row=e.groups.agent[0];
    const original=wlSessionInfo(row,false);
    const tool=wlSessionInfo({...row,reportedKind:"review"},false);
    const manual=wlSessionInfo({...row,reportedKind:"review",kind:"swarm",kindSource:"user"},false);
    const demo=wlSessionInfo(row,true);
    const invalid=wlSessionInfo({...row,sessionKey:'" invalid'},false);
    return {original,tool,manual,demo,invalid};
    """,
        fixture=fixture(tmp_path),
    )
    assert "Mixed tokens" in output["original"] and "Unclassified" in output["original"]
    assert "Reported role" in output["tool"] and "Tool · Review" in output["tool"]
    assert (
        "Your label" in output["manual"]
        and 'value="swarm" selected' in output["manual"]
    )
    assert "select" not in output["demo"] and output["invalid"] == ""
