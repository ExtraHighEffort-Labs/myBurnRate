"""0.6.27 desktop interaction regressions against the generated application."""

import pytest

from spend_app.native_desktop import DemoClient
from tests_spend.test_h9_desktop_analytics import _h9_api_js, _partial_coverage_fixture
from tests_spend.test_wealthfront_ui import build_page, demo_report, needs_chrome, probe

pytestmark = [pytest.mark.browser, needs_chrome]


def page(script, *, data=None, api="", fixture=None, settings=None):
    return build_page(
        init={"demo": False, "period": "today", "analyticsWindow": "1d"},
        report=data or demo_report(),
        settings=settings,
        motion="reduce",
        api_js=_h9_api_js(fixture) + "\n" + api,
        probe="""
const $ = selector => document.querySelector(selector);
const all = selector => [...document.querySelectorAll(selector)];
const shown = e => !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
const select = name => $('#viewNavBar [data-view="'+name+'"]').click();
const settled = () => until(()=>!usageInFlight && !state.h9InFlight);
const reads = () => window.__calls.filter(c=>c[0].startsWith('fetch_')).length;
const key = (el, key, init={}) => el.dispatchEvent(new KeyboardEvent('keydown', {key,bubbles:true,cancelable:true,...init}));
const type = (el, text) => { el.value=text;el.dispatchEvent(new Event('input',{bubbles:true})); };
await until(()=>state.report);
await settled();
await document.fonts.ready;
"""
        + script,
    )


@pytest.mark.parametrize("width", [304, 380, 440, 685, 686, 1024, 1110])
def test_overview_look_ahead_and_spend_chart_restore_without_fetch(tmp_path, width):
    html = page("""
const aim=$('#ovAim'), map=$('#ovMap');
const now=()=>[$('#providersTitle').textContent,$('#peekTime').textContent,...all('#providersCard .reading').map(e=>e.textContent)].join('|');
await wait(30);   // the panes beside Overview fetch on their own
await settled();
const before=reads(), resting=now(), cells=all('#providerList > .provider-item'), says=$('#ovSay').textContent;
aim.focus();
aim.value='900';aim.dispatchEvent(new Event('input',{bubbles:true}));
const ahead=now()!==resting && aim.getAttribute('aria-valuetext').startsWith($('#providersTitle').textContent) && map.classList.contains('explore');
const at=parseFloat(getComputedStyle(map).getPropertyValue('--position'));
key(aim,'Escape');
const calm=now()===resting && !map.classList.contains('explore') && aim.value==='0' && document.activeElement===aim;
const same=cells.length>0 && cells.every(e=>e.isConnected && shown(e)) && $('#ovSay').textContent===says;
$('[data-hours="168"]').click();
const zoomed=$('[data-hours="168"]').getAttribute('aria-pressed')==='true' && aim.max===String(168*60);
const zoomFits=scrollRoot('limits').scrollWidth<=scrollRoot('limits').clientWidth+1;
$('[data-hours="36"]').click();
const back=now()===resting && aim.max===String(36*60);
const beside=shown($('#paneSpend')), third=shown($('#panePlans'));
const quiet=reads()-before;
select('spend');await settled();
const spendReads=reads();
const amount=$('#heroValue').textContent;
$('[data-chart-unit=tokens]').click();
const volume=$('#heroValue').textContent;
const wrap=$('#chartWrap'), tip=$('#chartTip');
wrap.focus();
key(wrap,'Home');
const tokens=tip.textContent, inside=tip.getBoundingClientRect().left>=0 && tip.getBoundingClientRect().right<=innerWidth;
key(wrap,'Escape');
const restored=document.activeElement===wrap && tip.hidden && $('#heroValue').textContent===volume;
$('[data-chart-unit=usd]').click();
key(wrap,'Home');
const usd=tip.textContent;
key(wrap,'Escape');
report({ahead,at,calm,same,zoomed,zoomFits,back,beside,third,quiet,amount,volume,tokens,inside,restored,usd,
  unit:wrap._unit,again:$('#heroValue').textContent,spendReads:reads()-spendReads,
  spendOverflow:scrollRoot('spend').scrollWidth-scrollRoot('spend').clientWidth,
  top:$('#dragHeader').getBoundingClientRect().top,
  last:shown($('#dockWrap')) ? $('#dockWrap').getBoundingClientRect().bottom : null});
""")
    r = probe(html, width, tmp_path, height=640)
    assert r["ahead"] and r["at"] == pytest.approx(900 / (36 * 60) * 100, abs=0.01)
    assert r["calm"] and r["same"]
    assert r["zoomed"] and r["zoomFits"] and r["back"]
    assert (r["beside"], r["third"]) == (width >= 686, width >= 1110)
    assert r["quiet"] == r["spendReads"] == 0
    # The figure follows the unit. Pointing at an interval names only that interval.
    assert r["amount"].startswith("$") and "$" not in r["volume"]
    assert r["tokens"].endswith(" tokens") and " · $" in r["usd"] and r["inside"]
    assert r["restored"] and r["unit"] == "usd" and r["again"] == r["amount"]
    assert r["spendOverflow"] <= 1 and r["top"] == 0
    assert r["last"] == (None if width >= 1110 else 640)


def test_missing_prices_keep_windows_separate_and_return_focus(tmp_path):
    data = demo_report()
    data["total"].update(complete=False, unpricedEvents=2, pendingRateEvents=1, incompleteEvents=1)
    data["tools"][0]["models"] = [
        {
            "name": "<missing>",
            "tokens": 5000,
            "events": 5,
            "pricedEvents": 3,
            "unpricedEvents": 2,
            "pendingRateEvents": 1,
            "complete": False,
        }
    ]
    html = page(
        """
select('spend');await settled();
const button=$('#includedBtn'), sheet=$('#sheet');
const label=button.textContent;
button.focus(); button.click();
const before=[calls.rate,calls.coverage,sheet.open];
const reasons=all('#sheet .check.is-gap b').map(e=>e.textContent);
const escaped=!sheet.querySelector('missing') && sheet.innerText.includes('<missing>');
$('#sheet [data-do="included:counted"]').click();
await until(()=>$('#diagCoverageList').children.length===3);
const first=document.activeElement===$('#diagCoverage summary');
const local=$('#diagCoverage').innerText;
$('#diagOnlyIssues').click();
const filtered=all('#diagCoverageList .diag-item').filter(shown).map(e=>e.textContent);
$('#diagOnlyIssues').click();
const allAgain=all('#diagCoverageList .diag-item').filter(shown).length;
$('#diagnosticsBackBtn').click();
finish();
await wait(30);
const returned=document.activeElement===button && !state.diagnosticsOpen && !sheet.open;
report({label,before,reasons,escaped,first,local,filtered,allAgain,calls,returned});
""",
        data=data,
        api="""
window.calls={rate:0,coverage:0};
api.refresh_pricing=async()=>{calls.rate++;return {ok:true}};
api.get_diagnostics_data=()=>new Promise(resolve=>{window.finish=()=>resolve({ok:true,health:{}})});
api.get_usage_coverage=async()=>{
  calls.coverage++;
  const zero={events:0,tokens:0,pendingRateEvents:0,incompleteEvents:0,collection:'success'};
  const gap={...zero,events:10,tokens:23000,pendingRateEvents:4,pendingRateTokens:4000};
  return {ok:true,report:{scope:'local',days:7,total:gap,sources:[
    {...zero,source:'codex_local',reasons:{unfinished_tail:3}},
    {...gap,source:'claude_local'},
    {...zero,source:'qoder_local',collection:'failed'}
  ]}};
};
""",
    )
    r = probe(html, 340, tmp_path)
    assert r["label"] == "May be incomplete" and r["before"] == [0, 0, True]
    # All 5,000 tokens for that model must not be claimed as the two missing events.
    assert r["reasons"][:2] == ["1 event without a price", "1 event with incomplete token counts"] and r["escaped"]
    assert "last 7 days" in r["local"] and "unfinished lines" in r["local"]
    assert len(r["filtered"]) == 2 and r["allAgain"] == 3
    assert all("unfinished" not in item for item in r["filtered"])
    assert r["calls"] == {"rate": 0, "coverage": 1}
    assert r["first"] and r["returned"]


def test_scope_switch_failure_hides_mismatched_amount_and_retry_recovers(tmp_path):
    html = page("""
const api=window.pywebview.api, original=api.fetch_usage, before=$('#heroValue').textContent;
let release;
api.fetch_usage=()=>new Promise(resolve=>{release=()=>resolve({ok:false,error:'Read failed'})});
selectScope('other');
const busy=!shown($('#heroValue')) && !shown($('#providerList')) && shown($('#reportNotice'));
release();await settled();
const failed=shown($('#retryReport')) && !shown($('#heroValue')) && !shown($('#glanceUrgentBadge'));
api.fetch_usage=async(...args)=>{
  const r=await original(...args);
  return {...r,report:{...r.report,total:{...r.report.total,valueUsd:15.75}}};
};
$('#retryReport').click();await settled();
const after=$('#heroValue').textContent;
report({before,busy,failed,after,machine:state.machine,
    recovered:shown($('#providerList')) && !shown($('#reportNotice')) && !shown($('#errorBanner'))});
""")
    r = probe(html, 380, tmp_path)
    assert r["busy"] and r["failed"] and r["recovered"]
    assert (
        r["before"] == "$127.34" and r["after"] == "$15.75" and r["machine"] == "other"
    )


@pytest.mark.parametrize("width", [320, 480, 960])
def test_spend_model_search_sort_missing_last_and_one_control_per_result(
    tmp_path, width
):
    fixture = _partial_coverage_fixture()
    summary = fixture["summariesAll"]["1d"]
    models = summary["models"]
    more = [
        dict(
            models[0],
            key=f"local-{i}",
            name=f"Local model {i}",
            tokens=500 + i,
            value=float(i),
        )
        for i in range(10)
    ]
    models.extend(more)
    models.append(
        dict(models[0], key="mystery-model", name="Mystery Model", value=None)
    )
    data = demo_report()
    data["tools"] = [
        dict(data["tools"][0], key=key, name=key, models=[dict(m, valueUsd=m["value"], complete=m["value"] is not None) for m in rows])
        for key in dict.fromkeys(m["toolKey"] for m in models)
        if (rows := [m for m in models if m["toolKey"] == key])
    ]
    html = page(
        """
const named=e=>e.dataset.do.split(':').slice(3).join(':');
select('spend');await settled();
const before=reads(), rows=()=>all('.h9-model-row');
const initial=[rows().length,shown($('#showMoreModels'))];
$('#showMoreModels').click();
const expanded=[rows().length,document.activeElement===rows()[8]];
key(document,'f',{ctrlKey:true});
const query=$('#modelQuery'), focus=document.activeElement===query;
type(query,'CLAUDE local-7');
const found=rows().map(named);
type(query,'no match for this');
const empty=rows().length===0 && shown($('#resetModels'));
key(query,'Escape');
$('#showMoreModels').click();
$('#modelDirection').click();
const asc=[named(rows()[0]), named(rows().at(-1))];
$('#modelDirection').click();
const desc=[named(rows()[0]), named(rows().at(-1))];
$('#breakdownTabs [data-group="details"]').click();
await until(()=>shown($('#findUnpriced')));
$('#findUnpriced').click();
await wait(20);
const gaps=rows().map(named);
const inside=shown(rows()[0]) && $('#unpricedOnly').getAttribute('aria-pressed')==='true';
rows()[0].scrollIntoView({block:'start'});
const pinned=$('#dragHeader').getBoundingClientRect().top===0 && $('#dockWrap').getBoundingClientRect().bottom===innerHeight;
report({initial,expanded,focus,found,empty,asc,desc,gaps,inside,pinned,
   overflow:scrollRoot('spend').scrollWidth-scrollRoot('spend').clientWidth,extra:reads()-before});
""",
        fixture=fixture,
        data=data,
    )
    r = probe(html, width, tmp_path)
    assert r["initial"] == [8, True] and r["expanded"] == [len(models), True]
    assert r["focus"] and r["found"] == ["local-7"] and r["empty"]
    assert r["asc"] == ["local-0", "mystery-model"]
    assert r["desc"] == ["gpt-6.3-astra", "mystery-model"]
    assert r["gaps"] == ["mystery-model"] and r["inside"]
    # Only the longer analysis may read anything more, and only once.
    assert r["extra"] <= 1 and r["pinned"] and r["overflow"] <= 1


def test_timeline_modes_read_the_right_total_and_take_one_tab_stop(tmp_path):
    html = page("""
select('spend');
$('#breakdownTabs [data-group="details"]').click();
await until(()=>$('#h9ChartHits button'));await settled();
const bars=$('#h9StackedPlot'), line=$('#h9CumulativePlot');
const initial=shown(bars) && !shown(line);
const switcher=$('[data-mode=stacked]');
key(switcher,'ArrowRight');
const switched=!shown(bars) && shown(line) && document.activeElement===$('[data-mode=cumulative]');
const buttons=all('#h9ChartHits button');
buttons[0].focus();key(buttons[0],'End');
const end=buttons.at(-1), top=document.activeElement===end && end.tabIndex===0;
const latest=$('#h9HoverValue').textContent;
const expected=fmtTokens(state.h9Summary.series.reduce((n,b)=>n+b.total,0))+' tokens';
end.click();
const pinned=end.getAttribute('aria-pressed');
key(end,'Escape');const released=$('#h9ChartTooltip').hidden;
key(end,'Home');
const home=document.activeElement===buttons[0] && buttons.filter(b=>b.tabIndex===0).length===1;
key(buttons[0],'ArrowRight');
const next=document.activeElement===buttons[1] && buttons[0].tabIndex===-1;
const marker=$('#h9ChartTooltip').getBoundingClientRect();
const fits=marker.left>=0 && marker.right<=innerWidth;
$('#h9LegendCards button').click();
await until(()=>$('#h9DetailHits button'));
const detail=all('#h9DetailHits button');
detail[0].focus();key(detail[0],'End');
const detailEnd=document.activeElement===detail.at(-1) && detail.filter(b=>b.tabIndex===0).length===1;
report({initial,switched,top,latest,expected,pinned,released,home,next,fits,detailEnd});
""")
    r = probe(html, 304, tmp_path, height=540)
    assert r["initial"] and r["switched"] and r["top"]
    assert r["latest"] == r["expected"] and r["pinned"] == "true"
    assert r["released"] and r["home"] and r["next"] and r["fits"] and r["detailEnd"]


def test_source_finder_uses_display_names_and_leaves_a_draft_alone(tmp_path):
    data = {"ok": True, **DemoClient().request("/api/connections")}
    row = next(c for c in data["connections"] if c["source"] == "openrouter")
    row.update(state="not_connected", detail="opaque-location-that-should-never-match")
    html = page(
        """
await openSettings('sources');
const query=$('#sourceQuery');
const groups=()=>all('#sourceGroups > div').filter(shown);
const hasBadge=$('#cfg_openrouter').closest('.source-row').querySelector('.state-badge').classList.contains('ok');
const count=groups().length;
key(document,'f',{ctrlKey:true});
const focused=document.activeElement===query;
type(query,'opaque-location');
const empty=groups().length===0 && shown($('#sourceEmpty'));
type(query,'OpenRouter');
const match=groups().length===1 && shown($('#cfg_openrouter'));
$('#cfg_openrouter').click();
const field=$('#srcInput_openrouter');
field.focus();
type(field,'synthetic draft');
await refreshSettingsData();
const held=document.activeElement===field && field.value==='synthetic draft' && !shown(query);
key(field,'Escape');
const restored=document.activeElement===$('#cfg_openrouter') && shown(query) && groups().length===1;
key(document,'Escape');
const cleared=groups().length===count && document.activeElement===query && !query.value;
const fit=$('#sheetBody').scrollWidth-$('#sheetBody').clientWidth;
key(query,'Escape');
report({hasBadge,focused,empty,match,held,restored,cleared,fit,closed:!state.settingsOpen});
""",
        settings=data,
    )
    r = probe(html, 304, tmp_path, height=520)
    assert r["focused"] and not r["hasBadge"]
    assert r["empty"] and r["match"] and r["held"]
    assert r["restored"] and r["cleared"] and r["closed"] and r["fit"] <= 1


def test_an_open_card_and_the_grid_pick_up_new_telemetry_without_remounting(tmp_path):
    html = page("""
const cells=all('#providerList .provider-item'), first=cells[0], second=cells[1];
const data=structuredClone(state.report);
const prov=data.providers.find(p=>p.key===first.dataset.key);
const changed=data.providers.find(p=>p.key===second.dataset.key);
const before=all('.model-row').length;
prov.models=[{name:'New reading',tokens:12000,valueUsd:1.23,complete:false}];
prov.tokens=12000;prov.unclassified=1234;
changed.inUse=!changed.inUse;
const button=first.querySelector('.provider-row');
button.focus({preventScroll:true});
button.click();
const sheet=$('#sheet'), old=sheet.textContent.includes('New reading');
sheet.querySelector('.usage-line summary').click();
renderReport(data);
const stable=first.isConnected && !second.isConnected && sheet.open && sheet.contains(document.activeElement);
const open=sheet.querySelector('.usage-line').open;
const digits=sheet.querySelector('.model-row').textContent, exposed=sheet.textContent.includes('Unclassified');
sheet.querySelector('[data-close-dialog]').click();
await wait(20);
report({before,old,stable,open,digits,exposed,closed:all('.model-row').length,focus:document.activeElement===button || document.activeElement.outerHTML.slice(0,200)});
""")
    r = probe(html, 380, tmp_path, height=520)
    assert r["stable"] and r["open"] and r["exposed"] and not r["old"]
    assert r["before"] == r["closed"] == 0 and r["focus"] is True, r
    assert "New reading" in r["digits"] and "$1.23+" in r["digits"]


def test_spoke_never_relabels_account_analytics_as_local_or_unavailable(tmp_path):
    html = page("""
select('spend');
$('#breakdownTabs [data-group="details"]').click();
await until(()=>state.h9Summary);await settled();
const api=window.pywebview.api;
const original=api.fetch_usage, analytics=api.fetch_analytics_summary;
const first=state.h9SummaryScope;
const loaded=()=>!$('#h9AnalyticsSection').hidden && shown($('#h9ChartCard')) && shown($('.h9-legend-card'));
let mode='local-fallback';
api.fetch_usage=async(...args)=>{
  const reply=await original(...args);
  return {...reply,report:{...reply.report,scope:mode,warning:'Check the connection'}};
};
await loadUsage(false,{background:true});await settled();
const mismatched=[shown($('#h9ChartCard')),shown($('#retryAnalysis')),$('#scopeLabel').textContent];
api.fetch_analytics_summary=async(...args)=>{
  const response=await analytics(...args);
  response.summary.scope=mode;
  return response;
};
$('#retryAnalysis').click();await settled();
const local=state.h9SummaryScope!==first && loaded() && !shown($('#analysisNotice'));
mode='unavailable';
await loadUsage(false,{background:true});await settled();
const blocked=shown($('#retryReport')) && !shown($('#heroValue')) && !shown($('#h9ChartCard')) &&
  !shown($('#providerList')) && !shown($('#glanceUrgentBadge')) && !document.querySelector('#providerList .ob');
mode='all-computers';$('#retryReport').click();await settled();
report({mismatched,local,blocked,online:loaded() &&
  !shown($('#reportNotice')) && $('#scopeLabel').textContent==='All computers' && state.h9SummaryScope===first});
""")
    r = probe(html, 440, tmp_path)
    assert r["mismatched"] == [False, True, "This computer"]
    assert r["local"] and r["blocked"] and r["online"]


def test_a_tools_card_filters_spend_and_plans_keep_a_period_of_their_own(tmp_path):
    html = page(
        """
openToolCard('claude-code');
$('#sheet [data-do^="usage:"]').click();await settled();
const filter=[h9ActiveTab(),state.tool,shown($('#heroToolReset')),$('#sheet').open];
select('limits');
const everyTool=all('#providersCard [data-tool]').length===state.report.providers.length;
select('spend');
$('#heroToolReset').click();await settled();
const cleared=[state.tool,shown($('#heroToolReset'))];
const title=$('#heroTitle').textContent;
select('plans');await settled();
const asked=()=>window.__calls.filter(c=>c[0]==='fetch_plans').map(c=>c[1]);
await until(()=>asked().length===1);
const period=$('[data-plan-period=week]');
period.click();await until(()=>asked().length===2);
report({filter,everyTool,cleared,asked:asked(),selected:period.getAttribute('aria-pressed'),
    spend:state.period,title:$('#heroTitle').textContent===title});
""",
        api="""
api.fetch_plans=async period=>{
  window.__calls.push(['fetch_plans',period]);
  return {ok:true,report:{...REPORT,period}};
};
""",
    )
    r = probe(html, 440, tmp_path, height=740)
    assert r["filter"] == ["spend", "claude-code", True, False]
    assert r["everyTool"] and r["cleared"] == ["all", False]
    assert r["asked"] == ["month", "week"] and r["selected"] == "true"
    assert r["spend"] == "today" and r["title"]


def test_an_unpriced_timeline_offers_tokens_and_preserves_credit_precision(tmp_path):
    data = demo_report()
    data["total"].update(
        valueUsd=None,
        pricedEvents=0,
        unpricedEvents=data["total"]["events"],
        complete=False,
        creditEvents=2,
        credits=1.25,
        billedCredits=None,
    )
    for point in data["series"]:
        point.update(cumulativeUsd=None, bucketUsd=None)
    html = page(
        """
select('spend');await settled();
const unit=$('#chartUnit'), chart=$('#chartWrap');
const disabled=$('[data-chart-unit=usd]').disabled;
key(chart,'Home');
const ctx=$('#chartTip').textContent;
key(chart,'Escape');
report({unit:chart._unit,shown:shown(unit),disabled,ctx,value:$('#heroValue').textContent,
    button:$('#includedBtn').innerText.trim(),credits:$('#heroCredits').innerText});
""",
        data=data,
    )
    r = probe(html, 304, tmp_path)
    assert r["value"] == "Unpriced" and r["button"] == "Why unpriced?"
    assert (
        r["unit"] == "tokens" and r["disabled"] and r["shown"] and r["ctx"].endswith(" tokens")
    )
    assert r["credits"] == "1.25 list credits · Billed amount unknown"
