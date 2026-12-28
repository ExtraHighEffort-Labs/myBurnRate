/* ---------- Another price: what a different fee would mean for the same usage ----------
   Arithmetic on the report the Plans view already holds. Nothing here is saved or sent. */
const OTHER_PRICE_MOST = 1000000;
const COMMON_PRICES = [20, 100, 200];
const otherPrice = { key: "", text: "" };

/* A monthly price in dollars, or null when nothing usable is typed. */
function typedPrice(text) {
  const amount = finiteOrNull(String(text).trim());
  return amount !== null && amount >= 0 && amount <= OTHER_PRICE_MOST ? Math.round(amount * 100) / 100 : null;
}

/* Fees build up by the day, so the cost of a period is a number of monthly fees. The other price is charged for the same
   number. Plans on one source are replaced together, so the usage they share counts once. */
function comparePrice(source, price) {
  const fees = source.plans.map(planMonthly);
  const monthly = fees.every(fee => fee > 0) ? fees.reduce((a, b) => a + b, 0) : null;
  // An older hub only sends a cost for the whole source, which can include earlier prices.
  const known = !source.earlier && monthly !== null && source.cost > 0 && source.plans.every(p => finiteOrNull(p.comparison?.accruedUsd) !== null);
  const months = known ? source.cost / monthly : null;
  return { cost: months === null || price === null ? null : price * months,
    breakEven: months === null || source.value === null ? null : source.value / months };
}

/* Why the figures support no conclusion. Empty when price, days and usage are known for the whole period. */
function priceDoubts(source, { data, days }) {
  const { plans, compared, value, partial } = source;
  if (!planAccount(data)) return ["Usage from your other computers is not included."];
  const doubts = [];
  if (data.hubCached || data.warning) doubts.push("This report is a saved copy, so newer usage may be missing.");
  if (!compared) return [...doubts, "No usage was recorded in this period."];
  if (value === null) doubts.push("This usage has no known price.");
  else if (partial && plans.some(p => !p.comparison?.complete)) doubts.push("Part of this usage has no known price, so its real value is higher.");
  if (source.earlier) doubts.push("This period includes earlier prices or plans. Choose a period with just the current price.");
  else if (comparePrice(source, 0).cost === null) doubts.push("The price or cost of this plan is not known.");
  if (plans.length > 1) doubts.push("These plans share one source, and the records do not say which plan paid.");
  // sv-SE writes a date as 2026-12-07, like the plan's own dates.
  const day = iso => new Date(iso).toLocaleDateString("sv-SE", data.timezone ? { timeZone: data.timezone } : {});
  const terms = plans.map(p => p.comparison || {});
  if (terms.some(t => !t.startDate || t.endDate === undefined)) doubts.push("Your sync server does not say which days this price covers.");
  else if (terms.some(t => t.startDate > day(data.activeFrom) || (t.endDate && t.endDate < day(data.generatedAt)))) doubts.push("This price covers only part of the period.");
  if (!(days >= PLAN_PAUSE_DAYS)) doubts.push(`Less than ${PLAN_PAUSE_DAYS} days says little about a usual month.`);
  return doubts;
}

/* The tightest limit as it reads now. No report holds earlier peaks, so this says nothing about the whole period. */
function lowestLimitNow(key, providers) {
  if (state.report?.hubCached) return null;
  return matchProviders(key, providers).flatMap(p => Array.isArray(p.windows) ? p.windows : [])
    .filter(w => finiteOrNull(w.remainingPct) !== null && currentWindow(w) && (!w.readingAge || readingAge(w)?.known && !readingAge(w).flagged))
    .sort((a, b) => a.remainingPct - b.remainingPct)[0] || null;
}

function otherPriceResult(text, bad = false) {
  const facts = planFacts();
  const source = facts?.sources.find(s => s.key === otherPrice.key);
  if (!source) return "<p>Plan costs are not ready. Refresh usage, then try again.</p>";
  const price = typedPrice(text);
  const { cost, breakEven } = comparePrice(source, price);
  const doubts = priceDoubts(source, facts);
  const answer = price > 0 && !doubts.length ? fmtMultiple(source.value / cost) : "";
  const say = price === null ? bad || text.trim() ? `Enter a monthly price from $0 to ${planDollars(OTHER_PRICE_MOST)}.` : "Enter a price to compare it."
    : answer ? `what a ${planDollars(price)} plan would cost` : !doubts.length ? "At $0 a month there is no fee to compare with." : "";
  return (answer ? `<div class="answer"><div><strong>${answer}</strong> <span>${esc(say)}</span></div></div><p>${esc(`Your plan now: ${fmtMultiple(source.value / source.cost)}`)}</p>`
    : say ? `<p id="otherPriceSay">${esc(say)}</p>` : "") +
    versusHtml([{ name: "API value so far", value: source.compared ? source.value : null, text: planValueText(source) },
      { name: source.plans.length > 1 ? "Your plans so far" : "Your plan so far", value: source.cost, text: source.cost > 0 ? fmtMoney(source.cost) : "—", kind: "is-before" },
      ...(price === null ? [] : [{ name: `${planDollars(price)} plan so far`, value: cost, text: cost === null ? "—" : fmtMoney(cost), kind: "is-before" }])]) +
    (breakEven === null ? "" : `<p>At this pace, a fee up to ${source.partial ? "at least " : ""}<b>${fmtMoney(breakEven)}</b> a month costs no more than API prices.</p>`) +
    (doubts.length ? `<div class="notice-line">${icon("info", 14)}<span><b>Not enough for a conclusion.</b> ${esc(doubts.join(" "))}</span></div>` : "");
}

function paintOtherPrice() {
  const input = document.getElementById("otherPrice");
  otherPrice.text = input.value;
  input.setAttribute("aria-invalid", String(typedPrice(input.value) === null && (input.value !== "" || !!input.validity?.badInput)));
  const result = document.getElementById("otherPriceResult");
  putHtml(result, otherPriceResult(input.value, !!input.validity?.badInput));
  // Spoken once the typing stops, and only the answer.
  clearTimeout(otherPrice.say);
  otherPrice.say = setTimeout(() => { if (result.isConnected && (input.value || input.validity?.badInput)) announce(result.querySelector(".answer, p")?.textContent || ""); }, 700);
  const price = typedPrice(input.value);
  document.querySelectorAll('#sheet [data-do^="try-price:"]').forEach(b => b.setAttribute("aria-pressed", String(Number(b.dataset.do.slice(10)) === price)));
}

function tryPrice(price) {
  document.getElementById("otherPrice").value = price;
  paintOtherPrice();
}
document.getElementById("sheet").addEventListener("input", e => {
  if (e.target.id === "otherPrice") paintOtherPrice();
});

/* Opened without a live callback, so a refresh never clears what is being typed. */
function openOtherPrice(key) {
  const plan = planView(key);
  if (!plan) return showToast("Refresh usage to compare prices.");
  const facts = planFacts();
  const { plans } = facts.sources.find(s => s.key === key);
  if (otherPrice.key !== key) Object.assign(otherPrice, { key, text: "" });
  const limit = lowestLimitNow(key, facts.providers);
  const averaged = plans.some(p => p.cadence !== "monthly") ? "Quarterly and yearly prices are averaged by month." : "";
  showCard({ title: "Try another price", sub: `${plan.title} · ${plan.sub}`, logo: plan.logo,
    body: `<label for="otherPrice">${plans.length > 1 ? "One price for these plans together" : "What if it cost"}</label>
    <span class="money-field"><span aria-hidden="true">$</span><input type="number" id="otherPrice" inputmode="decimal" min="0" max="${OTHER_PRICE_MOST}" step="any" autocomplete="off" value="${esc(otherPrice.text)}" aria-describedby="otherPriceUnit otherPriceSay" autofocus><span id="otherPriceUnit">a month</span></span>
    <div class="choices" role="group" aria-label="Common prices">${COMMON_PRICES.map(price => `<button type="button" class="choice" data-do="try-price:${price}" aria-pressed="false">$${price}</button>`).join("")}</div>
    <div class="other-result" id="otherPriceResult"></div>
    <p class="help">The other plan’s limits are not known here. It might not cover this workload. Fees are counted for the same days as the usage. Nothing is saved.</p>
    <details class="later"><summary>What this assumes</summary><ul class="assumptions">
    ${limit ? `<li>On your current plan, the lowest limit now has ${Math.round(limit.remainingPct)}% left (${esc(limitName(limit))}).</li>` : ""}
    ${averaged ? `<li>${averaged}</li>` : ""}
    <li>API value is an estimate at API prices, for usage recorded on your connected computers.</li></ul></details>
    ${cardActions(cardAction("plan:" + key, "Back", "quiet"))}` });
  paintOtherPrice();
}

/* ---- tools in use whose plan has no price ----
   What Settings can save a plan for, as planSourceKey names it. Pay-as-you-go providers have no plan to price. */
const PLAN_TOOLS = ["codex", "claude-code", "grok", "opencode", "opencode-go", "antigravity", "muse", "copilot"];

function unsavedPlans({ data, pending }) {
  // A report without a plan list says nothing about what is saved.
  if (pending || !planAccount(data) || data.hubCached || data.warning || !Array.isArray(data.subscriptions)) return [];
  const tools = (data.tools || []).filter(t => !t.organization).map(t => ({ ...t, brand: t.key }));
  return PLAN_TOOLS.filter(key => !data.subscriptions.some(s => planUsageKey(s) === key || s.providerHint === key) && !(data.plans?.accruedByTool?.[key] > 0))
    .map(key => matchProviders(key, tools)).map(rows => ({ brand: rows[0]?.brand, name: rows.map(t => t.name).join(" + "),
      value: rows.reduce((n, t) => n + (finiteOrNull(t.valueUsd) || 0), 0), partial: rows.some(t => t.complete === false) }))
    .filter(row => row.value > 0).sort((a, b) => b.value - a.value);
}

function paintUnsavedPlans(facts) {
  const box = document.getElementById("unsavedPlans");
  const rows = facts && plansAreEditable() ? unsavedPlans(facts) : [];
  box.hidden = !rows.length;
  putHtml(box, rows.length ? `<div class="between"><h3>No price saved</h3><button type="button" class="link-btn" data-do="settings:plans">Add prices</button></div>
    <p class="help">API value of tools without a plan price.</p><div class="plan-list">${rows.map(row => planEntry({ logo: sizedLogo(row.brand, 18), name: row.name,
      cost: `<span class="cost">${esc(planMoney(row.value))}${row.partial ? "+" : ""}</span>` })).join("")}</div>` : "");
}
