/* ---------- Plans: what each subscription returned, against what it cost ----------
   The report compares every plan with the usage recorded while it was paid. Older hubs only send totals. */
const PLAN_CADENCE = { monthly: "/mo", annual: "/yr", yearly: "/yr", quarterly: "/qtr", weekly: "/wk" };
const PLAN_SPAN = { today: "today", week: "in the last 7 days", month: "this month" };
const PLAN_PAUSE_DAYS = 14;

function planPrice(sub) {
  const amount = finiteOrNull(sub.amountUsd);
  if (amount === null) return sub.planState ? String(sub.planState) : "no paid plan";
  return planDollars(amount) + (PLAN_CADENCE[sub.cadence] || (sub.cadence ? "/" + sub.cadence : ""));
}

/* "$200", "$9.99": a price as people say it. */
function planDollars(value) {
  const amount = Math.round(value * 100) / 100;
  return "$" + amount.toLocaleString(undefined, { minimumFractionDigits: amount % 1 === 0 ? 0 : 2, maximumFractionDigits: 2 });
}

/* Whole dollars once cents stop mattering. */
function planMoney(amount) {
  return amount >= 10 ? "$" + Math.round(amount).toLocaleString() : fmtMoney(amount);
}

function planSourceKey(toolKey) {
  // Older servers only send raw keys. New reports supply usageKey on both sides.
  const key = String(toolKey || "").trim().toLowerCase();
  if (key.startsWith("zcode-")) return "opencode";
  for (const family of ["opencode-go", "claude-code", "codex", "grok", "antigravity", "muse", "copilot"]) {
    if (key.startsWith(family + "-")) return family;
  }
  return key === "zcode" ? "opencode" : key === "cursor" ? "grok" : key;
}

const planUsageKey = sub => planSourceKey(sub.usageKey || sub.toolKey);

function matchProviders(toolKey, providers) {
  const tk = planSourceKey(toolKey);
  if (!tk || !Array.isArray(providers)) return [];
  // OpenCode Go is a separate subscription from OpenCode / ZCode.
  return providers.filter(p => p.key !== "cursor" && planSourceKey(p.usageKey || p.key) === tk);
}

/* The ledger includes actual start/end dates and price changes. A legacy
   account total can only be used directly for a single paid plan. */
function planAccruedCost(plans, toolKey, count) {
  const cost = plans?.accruedByTool
    ? finiteOrNull(plans.accruedByTool[planSourceKey(toolKey)])
    : count === 1 ? finiteOrNull(plans?.accruedUsd) : null;
  return cost > 0 ? cost : null;
}

function planAccount(data) {
  return (data?.machine ?? state.machine) === "all" && !["local-fallback", "unavailable"].includes(data?.scope);
}

/* One entry per usage source. Two plans on one source (two Claude accounts) cannot be told apart in the logs,
   so they are compared together: both costs against the usage once. */
function planSources(data, subs, providers) {
  const paid = subs.filter(s => Number(s.amountUsd) > 0);
  // Keep hidden providers in historical amounts when the report supplies an unfiltered tool list.
  const history = Array.isArray(data?.subscriptions) && data.tools?.length
    ? data.tools.filter(t => !t.organization) : providers;
  const groups = new Map();
  for (const sub of paid) {
    const key = planUsageKey(sub);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(sub);
  }
  return Array.from(groups, ([key, plans]) => {
    const rows = matchProviders(key, history);
    const recorded = rows.some(p => p.events > 0 || p.tokens > 0 || p.creditEvents > 0 || p.valueUsd > 0);
    const period = data?.plans?.bySource?.[key];
    if (period) {
      return { key, plans, recorded, compared: period.events > 0, value: finiteOrNull(period.valueUsd),
        partial: !period.complete, cost: finiteOrNull(period.accruedUsd), earlier: period.terms > plans.length };
    }
    const compared = plans.map(s => s.comparison).filter(Boolean);
    if (compared.length === plans.length) {
      const values = compared.filter(c => c.events).map(c => finiteOrNull(c.valueUsd));
      const known = values.filter(v => v !== null);
      const value = known.length ? Math.max(...known) : null;
      return { key, plans, recorded, compared: values.length > 0, value,
        // Plans that started on different days each saw only their part.
        partial: compared.some(c => c.events && !c.complete) || known.some(v => v !== value),
        cost: compared.reduce((n, c) => n + (finiteOrNull(c.accruedUsd) || 0), 0) || null };
    }
    const value = rows.reduce((n, p) => n + Math.max(0, Number(p.valueUsd || 0)), 0);
    const partial = rows.some(p => p.complete === false || (finiteOrNull(p.valueUsd) === null && Number(p.tokens || 0) > 0));
    return { key, plans, recorded, compared: recorded, value: value > 0 || !partial ? value : null, partial,
      cost: planAccruedCost(data?.plans, key, paid.length) };
  });
}

/* The provider can report a limit in use even when this computer has no logs of it. */
function planLimitInUse(key, providers) {
  return matchProviders(key, providers).some(p => (Array.isArray(p.windows) ? p.windows : [])
    .some(w => finiteOrNull(w.remainingPct) !== null && Number(w.remainingPct) < 100));
}

/* The small comparison beside each plan in Settings. */
function planBadge(source, plan) {
  if (source.plans.length > 1) return '<span class="plan-roi-badge">Shared usage</span>';
  // Settings labels a particular term, even when Plans also includes older prices.
  const term = plan.comparison;
  const value = term ? finiteOrNull(term.valueUsd) : source.value;
  const partial = term ? !term.complete : source.partial;
  const cost = term ? finiteOrNull(term.accruedUsd) : source.cost;
  if (!(cost > 0)) return "";
  const missing = term && !term.events;
  const label = missing ? "No comparable usage" : value === null ? "—"
    : value > 0 ? `${fmtMultiple(value / cost)}${partial ? "+" : ""} · ${fmtMoney(value)}` : "0×";
  const tone = missing || value === null ? "" : value >= cost ? " is-good" : " is-warn";
  return `<span class="plan-roi-badge${tone}">${esc(label)}</span>`;
}

/* What a plan costs in a month, whatever it is billed by. */
const PLAN_MONTHS = { monthly: 1, annual: 12, yearly: 12, quarterly: 3, weekly: 12 / 52 };
function planMonthly(sub) {
  const known = finiteOrNull(sub.monthlyEquivalent);
  const amount = finiteOrNull(sub.amountUsd);
  return known ?? (amount !== null && PLAN_MONTHS[sub.cadence] ? amount / PLAN_MONTHS[sub.cadence] : null);
}

const planLogoKey = sub => /z\.?ai|glm/i.test(sub.name) ? "zcode" : planUsageKey(sub);
const planId = sub => sub.planId != null ? "plan-" + sub.planId : [sub.toolKey, sub.name, sub.amountUsd].join("|");
const plansAreEditable = () => !state.demo && apiHas("get_plan_settings");

/* ---- the report behind this view ----
   Plans keep a period of their own, always for every computer, so a one-day Spend view never judges a monthly fee. */
const PLAN_FRESH_MS = 60000;
const planBook = { period: "", at: 0, report: null, loading: "", failed: "", request: 0 };
const pauseTest = { ids: new Set(), draft: new Set() };
const planPeriodNow = () => apiHas("fetch_plans") ? state.planPeriod : state.period;

function planReport() {
  const main = state.report;
  const period = planPeriodNow();
  if (!apiHas("fetch_plans")) return usageScopeChanging ? null : main;
  if ((main?.period === period && state.machine === "all" && (main.machine ?? "all") === "all")) return main;
  return planBook.period === period ? planBook.report : null;
}

function dropPlanReport() {
  planBook.request++;
  Object.assign(planBook, { period: "", at: 0, report: null, loading: "", failed: "" });
}

async function loadPlanReport(force = false) {
  const period = planPeriodNow();
  if (!state.report || !apiHas("fetch_plans") || planBook.loading === period || planReport() === state.report ||
      (!force && planBook.period === period && Date.now() - planBook.at < PLAN_FRESH_MS)) return;
  const request = ++planBook.request;
  planBook.loading = period;
  planBook.failed = "";
  renderPlans();
  let res = null;
  try { res = await window.pywebview.api.fetch_plans(period); } catch { res = null; }
  if (request !== planBook.request) return;
  if (planBook.loading === period) planBook.loading = "";
  // An answer for another account never replaces this one's.
  if (res?.ok && res.report && (res.viewEpoch ?? null) === usageViewEpoch) Object.assign(planBook, { period, at: Date.now(), report: res.report });
  else if (period === planPeriodNow()) planBook.failed = period;
  renderPlans();
  refreshCard();
}

/* Everything the view, its cards and the pause test read. */
function planFacts() {
  const data = planReport();
  if (!data) return null;
  const providers = state.report ? getNormalizedProviders(state.report).filter(p => !p.organization) : [];
  const subs = (Array.isArray(data.subscriptions) ? data.subscriptions
    : (!state.h9SummaryScope || state.h9SummaryScope === h9ScopeKey()) && Array.isArray(state.h9Summary?.subscriptions) ? state.h9Summary.subscriptions : [])
    .filter(s => s && s.name);
  const pending = !!data.plans?.pending;
  const sources = pending ? [] : planSources(data, subs, providers);
  // "Unused" is a claim about money, so it needs every computer, a source BURNRATE can count and no sign of use.
  const idle = !planAccount(data) || data.hubCached || data.warning ? [] : sources.filter(s =>
    PLAN_TOOLS.includes(s.key) && s.plans.every(p => p.comparison && p.toolKey !== "cursor") &&
    !s.compared && !s.recorded && !planLimitInUse(s.key, providers));
  const days = (Date.parse(data.generatedAt) - Date.parse(data.activeFrom)) / HZ_DAY;
  const spare = idle.flatMap(s => s.plans).map(planMonthly);
  return { data, subs, providers, pending, sources, idle, days, paid: sources.flatMap(s => s.plans),
    // A quiet day or week says little. Only a longer stretch is worth acting on.
    spare: idle.length && days >= PLAN_PAUSE_DAYS && spare.every(n => n !== null) ? spare.reduce((a, b) => a + b, 0) : 0 };
}

/* ---- the list ---- */
function planEntry({ logo, name, note = "", cost, value = null, fee = null, scale = 0, todo = "", detail = "", ratio = "", tone = "" }) {
  const at = n => (scale > 0 ? Math.min(100, n / scale * 100) : 0).toFixed(2);
  const bar = scale > 0 && (value !== null || fee > 0)
    ? `<span class="bar"><i style="width:${at(value || 0)}%"></i>${fee > 0 ? `<u style="left:${Math.min(99.6, at(fee))}%"></u>` : ""}</span>` : "";
  const meta = detail || ratio ? `<span class="plan-meta"><span>${esc(detail)}</span>${ratio ? `<span class="plan-return ${tone}">${esc(ratio)}</span>` : ""}</span>` : "";
  const inside = `<span class="entry-top">${logo}<b>${esc(name)}</b>${note ? `<small>${esc(note)}</small>` : ""}${cost}</span>${meta}${bar}`;
  return todo ? `<button type="button" class="entry" data-do="${esc(todo)}" aria-haspopup="dialog">${inside}</button>` : `<div class="entry is-plain">${inside}</div>`;
}

function recurringPrice(plans) {
  const monthly = plans.map(planMonthly);
  return monthly.length && monthly.every(n => n !== null && n > 0) ? monthly.reduce((sum, n) => sum + n, 0) : null;
}

function planSourceEntry(source, scale) {
  const { key, plans, value, partial, cost, compared, recorded } = source;
  const amount = !compared ? key === "custom" ? "Check provider" : recorded ? "Not comparable" : "No usage" : value === null ? "Unpriced" : planMoney(value) + (partial ? "+" : "");
  const under = compared && cost > 0 && value !== null && !partial && value < cost;
  const paused = plans.filter(p => pauseTest.ids.has(planId(p))).length;
  const monthly = recurringPrice(plans);
  const price = plans.length === 1 ? planPrice(plans[0]) : monthly === null ? "" : planDollars(monthly) + "/mo";
  const detail = [price, plans.length > 1 && `${plans.length} plans · shared usage`,
    source.earlier && "Includes history", paused && (paused < plans.length ? "Part paused" : "Paused")].filter(Boolean).join(" · ");
  const ratio = compared && cost > 0 && value !== null ? fmtMultiple(value / cost) + (partial ? "+" : "") : "";
  return planEntry({ logo: sizedLogo(planLogoKey(plans[0]), 25), name: plans.map(s => s.name).join(" + "),
    detail, ratio, tone: under ? "below" : value >= cost ? "above" : "",
    cost: `<span class="cost${under ? " is-under" : ""}${compared && value !== null ? "" : " is-unpriced"}">${esc(amount)}${cost > 0 ? ` <small>/ ${esc(planMoney(cost))}</small>` : ""}</span>`,
    value: compared ? value : null, fee: cost, scale: compared && value !== null ? scale : 0, todo: "plan:" + key });
}

/* Without a price list, the plans the sources name themselves. A tool whose plan nobody named is still listed. */
function namedPlans(providers) {
  const named = new Map();
  for (const p of providers) {
    if (p.isPayg || p.remaining?.kind === "usage_only") continue;
    const name = p.profile ? `${p.name} · ${p.profile}` : p.name;
    if (!named.has(`${name}|${p.plan}`)) named.set(`${name}|${p.plan}`, { p, name });
  }
  const scale = Math.max(0, ...Array.from(named.values(), n => Number(n.p.valueUsd || 0)));
  return Array.from(named.values(), ({ p, name }) => {
    const value = Number(p.valueUsd || 0);
    return planEntry({ logo: sizedLogo(p.key, 18), name, note: p.plan || "Plan not recorded", value: value > 0 ? value : null, scale, todo: "tool:" + p.key,
      cost: value > 0 ? `<span class="cost">${esc(planMoney(value))}${p.complete === false ? "+" : ""}</span>` : "" });
  });
}

function renderPlans() {
  const canManage = plansAreEditable();
  document.getElementById("managePlansBtn").hidden = !canManage;
  document.querySelectorAll("[data-plan-period]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.planPeriod === planPeriodNow())));
  if (!state.report) return;
  const facts = planFacts();
  paintUnsavedPlans(facts);
  const list = document.getElementById("plansList");
  const empty = document.getElementById("plansEmpty");
  const save = document.getElementById("savePlan");
  const notes = document.getElementById("planNotes");
  const history = document.getElementById("planHistoryNote");
  const simulate = document.getElementById("simulateBtn");
  if (!facts) {
    history.hidden = simulate.hidden = true;
    document.getElementById("planMetrics").hidden = true;
    const failed = planBook.failed === planPeriodNow();
    document.getElementById("planSummary").hidden = document.getElementById("planKey").hidden = save.hidden = notes.hidden = true;
    putHtml(list, "");
    putHtml(empty, failed ? 'Plan costs could not be loaded. <button type="button" class="link-btn" data-do="plans-retry">Try again</button>' : "Loading plan costs…");
    empty.hidden = false;
    return;
  }
  const { data, subs, providers, pending, sources, idle, spare } = facts;
  for (const id of pauseTest.ids) if (!facts.paid.some(p => planId(p) === id) && !pending) pauseTest.ids.delete(id);
  const shown = sources.filter(s => !idle.includes(s)).sort((a, b) => (b.value ?? -1) - (a.value ?? -1));
  const scale = Math.max(0, ...shown.map(s => Math.max(s.value || 0, s.cost || 0)));
  const rows = shown.map(s => planSourceEntry(s, scale));
  // An ended plan can still have fees and usage inside the selected period.
  for (const [key, period] of Object.entries(!pending && planAccount(data) && data.plans?.bySource || {})) {
    if (sources.some(s => s.key === key)) continue;
    rows.push(planEntry({ logo: sizedLogo(key, 18), name: diagDisplayName(key), note: "Earlier fees",
      cost: `<span class="cost">${esc(planValueText({ compared: period.events, value: period.valueUsd, partial: !period.complete }))} <small>/ ${esc(planMoney(period.accruedUsd))}</small></span>` }));
  }
  for (const s of subs) {
    if (pending || !(Number(s.amountUsd) > 0)) rows.push(planEntry({ logo: sizedLogo(planLogoKey(s), 18), name: s.name, cost: `<span class="cost is-unpriced">${esc(planPrice(s))}</span>` }));
  }
  if (!subs.length && !canManage) rows.push(...namedPlans(providers));
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.do : null;
  if (putHtml(list, rows.join("")) && focused) Array.from(list.children).find(el => el.dataset.do === focused)?.focus({ preventScroll: true });

  const any = rows.length + idle.length > 0;
  empty.hidden = any;
  if (!any) putHtml(empty, pending ? "Refresh usage to see the updated plans." : data.scope === "unavailable" ? "Plan usage is unavailable."
    : canManage ? "Add what your subscriptions cost to compare them with your usage." : "No plan details available for this selection.");
  document.getElementById("planKey").hidden = pending || !rows.length || !data.plans?.accruedUsd;
  simulate.hidden = !facts.paid.length;
  const ended = data.plans?.endedPlans;
  history.hidden = pending || !canManage || !planAccount(data) || !(ended?.count > 0 && ended?.accruedUsd > 0);
  if (!history.hidden) {
    const label = `${ended.count} ended ${ended.count === 1 ? "plan" : "plans"}`;
    putHtml(history, `${icon("clock", 15)}<span>Fees include <b>${esc(fmtMoney(ended.accruedUsd))}</b> from ${esc(label)}</span>${icon("right", 14)}`);
  }

  const paused = facts.paid.filter(p => pauseTest.ids.has(planId(p)));
  const saving = paused.reduce((n, p) => n + (planMonthly(p) || 0), 0);
  save.hidden = !facts.paid.length || (!paused.length && !idle.length);
  document.getElementById("saveTitle").textContent = paused.length ? `Preview · ${planDollars(saving)} less per month` : spare ? `Review ${planDollars(spare)}/mo` : "Review plan costs";
  const unused = idle.reduce((n, s) => n + s.plans.length, 0);
  document.getElementById("saveNote").textContent = paused.length ? "See which tools would be unavailable"
    : spare ? `No usage recorded for ${unused} ${unused === 1 ? "plan" : "plans"} ${planSpanWords(data)}` : "Try pausing a subscription";
  putHtml(notes, idle.flatMap(s => s.plans.map(p =>
    `<button type="button" class="text-btn" data-do="plan:${esc(s.key)}" aria-haspopup="dialog">${sizedLogo(planLogoKey(p), 15)}${esc(p.name)} · ${esc(planPrice(p))}</button>`)).join("") +
    (paused.length ? '<button type="button" class="link-btn" data-do="undo-pause">Undo preview</button>' : ""));
  notes.hidden = !notes.childElementCount;
  paintPlanSummary(facts, any);
  if (state.settingsOpen && state.settingsTab === "plans") refreshPlanBadges();
}

/* "this month", "since March 4". */
function planSpanWords(data) {
  const period = data.period || state.period;
  if (PLAN_SPAN[period]) return PLAN_SPAN[period];
  const from = Date.parse(data.activeFrom || "");
  if (!Number.isFinite(from)) return "so far";
  const sameYear = new Date(from).getFullYear() === new Date().getFullYear();
  return "since " + new Date(from).toLocaleDateString("en-US", { month: "long", day: "numeric", ...(sameYear ? {} : { year: "numeric" }) });
}

function paintPlanSummary({ data, pending, paid }, any) {
  const plans = data.plans;
  const accrued = finiteOrNull(plans?.accruedUsd);
  const total = plans?.reference || data.total;
  const visible = data.scope !== "unavailable" && !!total && (pending || any || accrued > 0);
  document.getElementById("planSummary").hidden = !visible;
  const metrics = document.getElementById("planMetrics");
  metrics.hidden = true;
  if (!visible) return;
  const account = planAccount(data);
  const scope = account ? "All computers" : data.scope === "local-fallback" ? "Local copy" : "This computer";
  const period = { today: "Today", week: "Last 7 days", month: "This month", all: "All time" }[data.period];
  document.getElementById("planScope").textContent = [scope, period, data.hubCached && "Saved copy"].filter(Boolean).join(" · ");
  const value = finiteOrNull(total.valueUsd);
  const partial = total.complete === false || plans?.basis === "lower_bound";
  const multiple = account && accrued > 0 && value !== null && total.events !== 0 ? finiteOrNull(plans?.multiple) : null;
  const amount = value === null ? "" : heroMoney(value) + (partial ? "+" : "");
  let say, unit = "", line;
  if (pending) {
    say = "Your plans changed";
    line = "Refresh usage to compare the updated plans.";
  } else if (multiple !== null) {
    say = fmtMultiple(multiple) + (partial ? "+" : "");
    unit = "plan cost";
    line = `${amount} at API rates · ${planMoney(accrued)} in fees`;
  } else if (!account) {
    say = value === null ? "Nothing to compare yet" : amount;
    unit = value === null ? "" : "of usage";
    line = data.scope === "local-fallback" ? "Reconnect to your sync server to compare plan costs." : "Select All computers to compare with plan costs.";
  } else if (value > 0) {
    say = amount;
    unit = "of usage";
    line = accrued > 0 ? "The comparison is not available yet." : "No plan cost to compare it with in this period.";
  } else {
    say = "Nothing to compare yet";
    line = accrued > 0 ? `${planMoney(accrued)} in fees ${planSpanWords(data)}. ${total.events > 0 ? "The usage has no price yet." : "No usage to set against it."}`
      : `No plan cost ${planSpanWords(data)}.`;
  }
  const head = document.getElementById("planSay");
  head.classList.toggle("is-words", !unit);
  putHtml(head, esc(say) + (unit ? `<em> ${unit}</em>` : ""));
  const caption = document.getElementById("planLine");
  metrics.hidden = pending || !account || !(accrued > 0);
  caption.hidden = !metrics.hidden && multiple !== null;
  caption.textContent = line;
  if (!metrics.hidden) {
    const monthly = Array.isArray(data.subscriptions) ? recurringPrice(paid) : null;
    const priceKnown = total.events !== 0 && value !== null;
    document.getElementById("planValue").textContent = priceKnown ? amount : total.events > 0 ? "Unpriced" : "—";
    document.getElementById("planFees").textContent = fmtMoney(accrued);
    document.getElementById("planRecurring").textContent = monthly === null ? "—" : planDollars(monthly);
  }
}

document.getElementById("planPeriods").addEventListener("click", event => {
  const period = event.target.closest("[data-plan-period]")?.dataset.planPeriod;
  if (!period) return;
  if (!apiHas("fetch_plans")) return document.querySelector(`#periodBar [data-period="${period}"]`)?.click();
  state.planPeriod = period;
  renderPlans();
  loadPlanReport();
});

/* ---- one plan ---- */
const planValueText = ({ compared, value, partial, recorded, key }) => !compared ? key === "custom" ? "Check provider" : recorded ? "Not comparable" : "No usage" : value === null ? "Unpriced" : fmtMoney(value) + (partial ? "+" : "");

function planView(key) {
  const facts = planFacts();
  const source = facts?.sources.find(s => s.key === key);
  if (!source) return null;
  const { plans, value, partial, cost } = source;
  const idle = facts.idle.includes(source);
  const { lead, gap, cover } = leadInfo();
  const covers = gap && cover && plans.some(p => planTool(p, plans, facts.providers) === cover.key);
  const note = key === "custom" ? "Check the provider under Settings → Plans. Choose Correct to link an existing entry to its usage."
    : idle ? `Nothing was recorded ${planSpanWords(facts.data)}. Check ${plans.length > 1 ? "they are" : "it is"} connected before you pause.`
    : plans.length > 1 ? "These plans share one source. The logs cannot tell them apart, so they are compared together."
    : covers ? `If ${lead.label} runs out, you could use this plan instead.`
    : value === null || !(cost > 0) ? "There is not enough to compare in this period."
    : partial ? "Part of this usage has no known price, so its real value is higher."
    : value >= cost ? "API value is at least as high as the plan cost." : "API value is below the plan cost for this period.";
  const period = { today: "Today", week: "Last 7 days", month: "This month", all: "All time" }[facts.data.period] || "This period";
  return { title: plans.map(p => p.name).join(" + "), sub: `${period} · ${planAccount(facts.data) ? "All computers" : "This computer"}`, logo: sizedLogo(planLogoKey(plans[0]), 27),
    body: `${source.compared && value !== null && cost > 0 ? `<div class="answer"><div><strong>${fmtMultiple(value / cost)}${partial ? "+" : ""}</strong> <span>plan cost</span></div></div>` : ""}
    ${versusHtml([{ name: "API value", value: source.compared ? value : null, text: planValueText(source) }, { name: "Cost so far", value: cost, text: cost > 0 ? fmtMoney(cost) : "—", kind: "is-before" }])}
    <p>${esc(note)}</p>${source.earlier ? "<p>Includes earlier prices or ended plans for this provider. The current price is shown below.</p>" : ""}
    ${plans.map((p, i) => plansAreEditable() && i === plans.length - 1
      ? `<div class="datum"><span>${esc(plans.length > 1 ? p.name : "Full price")}</span><strong>${esc(planPrice(p))}</strong><button type="button" class="text-btn" data-do="settings:plans" aria-label="Edit price">${icon("edit", 13)}Edit</button></div>`
      : datum(plans.length > 1 ? p.name : "Full price", planPrice(p))).join("")}${cardActions(cardAction("other-price:" + key, "Try another price", "quiet") + cardAction("simulate", "What if I pause it?", "quiet"))}` };
}

function openPlanCard(key) {
  showCard(planView(key), () => planView(key));
}

function planBasisView() {
  const facts = planFacts();
  const partial = facts?.data.plans?.basis === "lower_bound" || facts?.data.plans?.reference?.complete === false;
  return { title: "How plan costs work", body: `<h3>API value</h3><p>What the usage recorded on each plan would cost at public API prices. It is an estimate, not a bill.</p>
    <h3>Period fees</h3><p>Each price is spread over the days it applied, including earlier prices and ended plans. The line on each bar marks these fees. All bars use the same scale.</p>
    <h3>Monthly rate</h3><p>Today’s active fees, with quarterly and yearly prices averaged by month. This stays the same when you change periods.</p>
    ${partial ? "<h3>The plus sign</h3><p>Part of the usage has no known price, so the real value is higher.</p>" : ""}
    ${facts?.sources.some(s => s.plans.length > 1) ? "<h3>Plans on one source</h3><p>The logs cannot tell two plans on the same source apart, so they are compared together.</p>" : ""}
    ${cardActions(cardAction("close", "Done"))}` };
}

/* ---- what pausing would do. Nothing here changes a subscription. ---- */
/* The tool a plan pays for, or "" when several accounts could be meant. */
function planTool(plan, siblings, providers) {
  const found = matchProviders(planUsageKey(plan), providers);
  if (found.length < 2) return found[0] ? String(found[0].key) : "";
  const named = found.filter(p => p.plan && plan.name.toLowerCase().includes(String(p.plan).toLowerCase()));
  if (named.length === 1) return String(named[0].key);
  return siblings.length === 1 && found.some(p => p.key === plan.toolKey) ? plan.toolKey : "";
}

/* The tools that stop when these plans are paused, and the plans that cannot be tied to one. */
function pausedTools(ids, facts) {
  const keep = new Set(), stop = new Set(), unsure = [];
  for (const source of facts?.sources || []) {
    for (const plan of source.plans) {
      const tool = planTool(plan, source.plans, facts.providers);
      const off = ids.has(planId(plan));
      if (tool) (off ? stop : keep).add(tool);
      else if (off) unsure.push(plan.name);
    }
  }
  return { stop: new Set([...stop].filter(key => !keep.has(key))), unsure };
}

const isPausedTool = key => pauseTest.ids.size > 0 && pausedTools(pauseTest.ids, planFacts()).stop.has(key);

/* What the current route loses. Measured against every tool, whatever is already paused in the preview. */
function pauseImpact(ids, facts) {
  const { stop, unsure } = pausedTools(ids, facts);
  const { lead: heldLead, cover: heldCover } = forecast;
  const held = forecast.tools.map(t => t.paused);
  forecast.tools.forEach(t => { t.paused = false; });
  forecast.lead = leadTool();
  const { lead, gap, cover, eligible } = leadInfo();
  forecast.tools.forEach(t => { t.paused = stop.has(t.key); });
  const nextLead = leadTool();
  forecast.tools.forEach((t, i) => { t.paused = held[i]; });
  Object.assign(forecast, { lead: heldLead, cover: heldCover });
  const lines = [];
  if (!ids.size) lines.push("Choose a plan to see what you would lose.");
  else if (lead && stop.has(lead.key)) lines.push(`You would lose your primary tool, ${lead.label}.${nextLead ? ` ${nextLead.label} would lead instead.` : ""}`);
  else if (gap && cover && stop.has(cover.key)) {
    const next = eligible.find(t => !stop.has(t.key));
    const span = Number.isFinite(gap.to) ? hzGap(gap) + " gap" : "gap";
    lines.push(next ? `${next.label} would replace ${cover.label} for the ${span}.` : `The ${span} would be uncovered.`);
  } else if (lead) lines.push("Your current route stays available.");
  const lost = forecast.tools.filter(t => stop.has(t.key) && t !== lead).map(t => t.label);
  if (lost.length) lines.push(`Unavailable: ${lost.join(", ")}.`);
  if (unsure.length) lines.push(`Which account ${unsure.join(" and ")} ${unsure.length > 1 ? "pay" : "pays"} for is not known, so ${unsure.length > 1 ? "their" : "its"} effect on cover is not shown.`);
  return lines.join(" ");
}

function openPauseTest() {
  const facts = planFacts();
  if (!facts?.paid.length) return showToast("Add a subscription price to try this.");
  pauseTest.draft = new Set(pauseTest.ids.size ? pauseTest.ids : facts.spare ? facts.idle.flatMap(s => s.plans).map(planId) : []);
  const idle = new Set(facts.idle.flatMap(s => s.plans).map(planId));
  const cover = leadInfo().cover?.key;
  const rows = facts.sources.flatMap(s => s.plans.map(p => {
    const tag = idle.has(planId(p)) ? "No recorded usage" : cover && planTool(p, s.plans, facts.providers) === cover ? "Backup" : "";
    return `<label class="pay-line"><input type="checkbox" name="pause" value="${esc(planId(p))}"${pauseTest.draft.has(planId(p)) ? " checked" : ""}>${sizedLogo(planLogoKey(p), 19)}<span>${esc(p.name)}${tag ? `<small>${tag}</small>` : ""}</span><b>${esc(planPrice(p))}</b></label>`;
  })).join("");
  showCard({ title: "Try pausing plans", body: `<div class="effects" id="pauseEffects" aria-live="polite"></div><div class="savings-list" id="pauseList">${rows}</div>
    <p class="disclaimer">Preview only. Check a source’s activity before you cancel a plan.</p>
    ${cardActions(cardAction("undo-pause", "Reset", "quiet") + cardAction("apply-pause", "Apply preview"))}` });
  paintPauseEffects();
}

function paintPauseEffects() {
  const facts = planFacts();
  if (!facts) return;
  const { draft } = pauseTest;
  const month = facts.paid.map(p => [planMonthly(p), draft.has(planId(p))]);
  const bill = month.reduce((n, [fee]) => n + (fee || 0), 0);
  const saving = month.reduce((n, [fee, off]) => n + (off ? fee || 0 : 0), 0);
  putHtml(document.getElementById("pauseEffects"), `<div class="between"><strong>${esc(planDollars(bill))} → ${esc(planDollars(bill - saving))}/mo</strong><b>${esc(planDollars(saving * 12))} less per year</b></div><p>${esc(pauseImpact(draft, facts))}</p>`);
  document.querySelector('#sheet [data-do="apply-pause"]').disabled = draft.size === facts.paid.length;
}
document.getElementById("sheet").addEventListener("change", e => {
  if (e.target.name !== "pause") return;
  if (e.target.checked) pauseTest.draft.add(e.target.value);
  else pauseTest.draft.delete(e.target.value);
  paintPauseEffects();
});

function setPaused(ids) {
  pauseTest.ids = new Set(ids);
  closeCard();
  const stop = pausedTools(pauseTest.ids, planFacts()).stop;
  forecast.tools.forEach(t => { t.paused = stop.has(t.key); });
  if (forecast.tools.length) paintOverview();
  renderPlans();
  announce(pauseTest.ids.size ? document.getElementById("saveTitle").textContent : "Every plan is back in the forecast");
}
function applyPause() {
  setPaused(pauseTest.draft);
}

function undoPause() {
  setPaused([]);
}
