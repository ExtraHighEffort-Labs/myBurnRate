/* ---------- Cards in a native dialog: a tool, the next switch, reminders, search, the "…" menu ----------
   showModal() brings the focus trap, Escape and the return of focus with it. */
const card = { live: null, feed: "" };
const cardOpen = () => document.getElementById("sheet").open;

/* Everything outside an open card is inert, so its messages are spoken from inside it. */
const cardLive = document.createElement("p");
cardLive.className = "sr-only";
cardLive.setAttribute("role", "status");

function fillCard(sheet, markup) {
  sheet.innerHTML = card.markup = markup;
  sheet.append(cardLive);
}

/* What a redraw must find again: an action, a fold by its name, or the Close button. */
const foldName = el => el.dataset.fold || el.querySelector("summary")?.textContent || "";
function cardFocus(el) {
  if (el?.dataset?.do) return root => Array.from(root.querySelectorAll("[data-do]")).find(b => b.dataset.do === el.dataset.do && !b.disabled);
  if (el?.matches?.("summary")) {
    const name = foldName(el.parentElement);
    return root => Array.from(root.querySelectorAll("details")).find(d => foldName(d) === name)?.querySelector("summary");
  }
  return el?.matches?.("[data-close-dialog]") ? root => root.querySelector("[data-close-dialog]") : () => null;
}

function cardHtml({ title, sub = "", logo = "", body }) {
  // The card opens on its name unless it has a field to type in.
  const start = body.includes(" autofocus>") ? "" : " autofocus";
  return `<div class="dialog-head">${logo}<div><h1 id="cardTitle" tabindex="-1"${start}>${esc(title)}</h1>${sub ? `<small>${esc(sub)}</small>` : ""}</div>
    <button class="icon-btn" type="button" data-close-dialog aria-label="Close">${icon("close")}</button></div><div class="dialog-body">${body}</div>`;
}

/* `live` rebuilds the card from fresh readings while it stays open. */
function showCard(view, live = null) {
  const sheet = document.getElementById("sheet");
  if (!view) return closeCard();
  document.getElementById("opsMenu").close();
  fillCard(sheet, cardHtml(view));
  cardLive.textContent = "";
  card.live = live;
  // Bars grow once, when a card opens. Fresh readings change them without a show.
  sheet.classList.add("is-new");
  clearTimeout(card.shown);
  card.shown = setTimeout(() => sheet.classList.remove("is-new"), 700);
  if (!sheet.open) {
    closeScopePopover(false);
    closeH9RangePopover(false);
    sheet.showModal();
    syncUiBusy();
  } else {
    sheet.querySelector("[autofocus]").focus({ preventScroll: true });
  }
  sheet.scrollTop = 0;
}

function refreshCard() {
  const sheet = document.getElementById("sheet");
  if (!sheet.open || !card.live) return;
  const view = card.live();
  if (!view) return closeCard();
  const markup = cardHtml(view);
  if (markup === card.markup) return;
  const again = sheet.contains(document.activeElement) ? cardFocus(document.activeElement) : () => null;
  const open = new Set(Array.from(sheet.querySelectorAll("details")).filter(d => d.open).map(foldName));
  const top = sheet.scrollTop;
  clearTimeout(card.shown);
  sheet.classList.remove("is-new");
  fillCard(sheet, markup);
  sheet.querySelectorAll("details").forEach(d => { d.open = open.has(foldName(d)); });
  sheet.scrollTop = top;
  if (!sheet.contains(document.activeElement)) (again(sheet) || sheet.querySelector("[autofocus]")).focus({ preventScroll: true });
}

function closeCard() {
  document.getElementById("sheet").close();
}

for (const id of ["sheet", "opsMenu"]) {
  const dialog = document.getElementById(id);
  dialog.addEventListener("click", e => {
    if (e.target.closest("[data-close-dialog]")) return dialog.close();
    // Engines without closedby still close on a press outside.
    if ("closedBy" in HTMLDialogElement.prototype || e.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (e.clientX < box.left || e.clientX > box.right || e.clientY < box.top || e.clientY > box.bottom) dialog.close();
  });
  dialog.addEventListener("close", () => {
    if (id === "sheet" && !dialog.open) {
      dialog.replaceChildren();
      card.live = null;
      card.markup = "";
    } else if (id === "opsMenu") {
      document.getElementById("moreBtn").setAttribute("aria-expanded", "false");
    }
    syncUiBusy();
  });
}

const datum = (label, value, cls = "") => `<div class="datum ${cls}"><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`;
const cardRow = (todo, name, lead = "", value = "", cls = "") =>
  `<button type="button" class="item ${cls}" data-do="${esc(todo)}">${lead}<span>${esc(name)}</span>${value ? `<b>${esc(value)}</b>` : ""}${icon("right", 14)}</button>`;
const cardAction = (todo, label, kind = "primary", extra = "") => `<button type="button" class="action ${kind}" data-do="${esc(todo)}" ${extra}>${esc(label)}</button>`;
const cardActions = html => html ? `<div class="actions">${html}</div>` : "";

/* ---- one tool ---- */
const toolByKey = key => forecast.tools.find(t => t.key === key);

/* The usage report can name a tool by its source rather than by the account. */
function usageKeyOf(tool) {
  const rows = (state.report?.tools || []).filter(t => !t.organization);
  return (rows.find(t => t.key === tool.key) || rows.find(t => h9MatchToolKey(tool.key, t.key)))?.key || "";
}

function quotaRow(tool, w, ms) {
  const limit = tool.limits.find(l => l.key === String(w.limitKey || "") && l.name === limitName(w));
  const name = /limit$/i.test(limitName(w)) ? limitName(w) : limitName(w) + " limit";
  if (!limit) {
    const why = String(w.reason || "").trim() || "Awaiting reading";
    return `<div class="quota is-muted" data-limit="${esc(w.limitKey || "")}"><div class="meter-row"><b>${esc(name)}</b><strong>—</strong></div><p class="quota-note">${esc(why)}</p></div>`;
  }
  const at = limitAt(limit, ms);
  const text = !at ? "—" : at.out ? "Out" : `${Math.max(1, Math.round(at.left))}% left`;
  const next = at ? at.next : limit.reset;
  const reset = Number.isFinite(next) && at ? `Resets ${hzWhen(next)}` : "";
  const note = [ms <= forecast.now && w.unit === "credits" && finiteOrNull(w.remainingCredits) !== null ? `${fmtCredits(w.remainingCredits)} credits left` : "",
    ms <= forecast.now ? readingAge(w)?.text || "" : ""].filter(Boolean).join(" · ");
  return `<div class="quota${at?.out ? " is-out" : ""}" data-limit="${esc(limit.key)}">
    <div class="meter-row"><b>${esc(name)}</b><span>${esc(reset)}</span><strong class="${at?.out ? "t-warn" : ""}">${text}</strong></div>
    <span class="bar"><i style="width:${at ? at.left.toFixed(1) : 0}%"></i></span>${note ? `<p class="quota-note">${esc(note)}</p>` : ""}</div>`;
}

function toolView(key) {
  const tool = toolByKey(key);
  if (!tool) return null;
  const { prov, summary } = tool;
  const ms = forecast.now + forecast.cursor * 60000;
  const later = forecast.cursor > 0;
  const plan = prov.plan === "PAYG" ? "Pay as you go" : String(prov.plan || "");
  const speed = { standard: "Standard", fast: "Fast", ultrafast: "Ultrafast" }[prov.configuredSpeed];
  const parts = [];
  if (tool.paused) {
    parts.push("<p>Left out of the forecast while you test pausing its plan.</p>");
  } else if (prov.quotaNote) {
    parts.push(`<p>${esc(prov.quotaNote)}</p>`);
  } else {
    const windows = (Array.isArray(prov.windows) ? prov.windows : []).filter(w => w.unit !== "usd");
    const balance = (Array.isArray(prov.windows) ? prov.windows : []).find(w => w.unit === "usd" && currentWindow(w) && finiteOrNull(w.remainingUsd) !== null);
    if (tool.limits.length) {
      const gap = tool.gaps.find(g => g.to > ms);
      const heading = !gap ? (tool.sure ? "No gap in the next 7 days" : "No pace forecast yet")
        : gap.from <= ms ? (Number.isFinite(gap.to) ? "Back " + hzWhen(gap.to) : "Out, with no refill time") : "Out around " + hzWhen(gap.from);
      const side = gap && gap.from > ms ? gapBack(gap) : !gap && !tool.sure ? "Needs a few readings" : `At ${forecast.pace.toFixed(1)}× pace`;
      parts.push(`<div class="outlook"><h2>${esc(heading)}</h2><span>${esc(side)}</span></div>`);
      parts.push(windows.map(w => quotaRow(tool, w, ms)).join(""));
      const more = tool.gaps.filter(g => g.from > ms && g !== gap && g.from < ms + forecast.hours * HZ_HOUR);
      const families = tool.partial.filter(p => p.to > ms).slice(0, 3);
      if (families.length) parts.push(families.map(p => datum(p.name + " only", p.from <= ms ? gapBack(p) : `Out ${hzWhen(p.from)}`, "is-family")).join(""));
      if (more.length) parts.push(`<details class="later" data-fold="gaps"><summary>${more.length} more ${more.length === 1 ? "gap" : "gaps"} ahead</summary>${more.map(g => datum(hzWhen(g.from), gapBack(g))).join("")}</details>`);
    } else if (windows.length) {
      parts.push(windows.map(w => quotaRow(tool, w, ms)).join(""));
    }
    if (balance) {
      parts.push(datum("Prepaid balance", fmtMoney(Number(balance.remainingUsd))));
      const runway = fundsRunwayText(prov, balance);
      if (runway) parts.push(`<p class="help">${esc(runway.charAt(0).toUpperCase() + runway.slice(1))}</p>`);
    } else if (!windows.length) {
      if (summary.head !== "—") parts.push(datum(summary.sub || "Reading", summary.head));
      if (summary.note) parts.push(`<p>${esc(summary.note)}</p>`);
    }
  }
  if (speed) parts.push(datum("Default speed on this PC", speed));
  const period = state.report?.period || state.period;
  const span = { today: "Today", week: "Last 7 days", month: "This month", all: "All time" }[period] || "This period";
  const value = finiteOrNull(prov.valueUsd);
  const spent = value > 0 ? fmtMoney(value) + (prov.complete === false ? "+" : "")
    : prov.tokens > 0 ? `${fmtTokens(prov.tokens)} tokens` : prov.creditEvents ? "Credits" : "No usage";
  parts.push(`<details class="usage-line" data-fold="usage"><summary><span>${span} at API rates</span><strong>${esc(spent)}</strong></summary>${providerDrawerHtml(prov)}</details>`);
  const { lead, cover, gap } = leadInfo();
  if (cover === tool && gap) parts.push(`<div class="backup-note">${icon("check", 14)} Can cover the next gap for ${esc(lead.label)}.</div>`);
  const actions = [
    tool.paused ? cardAction("simulate", "Open the pause test", "quiet")
      : tool.key === state.primaryTool ? cardAction("lead:", "Choose automatically", "quiet")
      : tool.limits.length ? cardAction("lead:" + tool.key, "Make primary", "quiet") : "",
    usageKeyOf(tool) ? cardAction("usage:" + usageKeyOf(tool), "View usage") : cardAction("close", "Done")
  ].join("");
  const sub = [plan, tool.profile !== "Primary" ? tool.profile : "", later ? "At " + hzWhen(ms) : tool.inUse ? "In use now" : "Now"].filter(Boolean).join(" · ");
  return { title: tool.name, sub, logo: sizedLogo(tool.key, 27), body: `<div class="account">${parts.join("")}${cardActions(actions)}</div>` };
}

function openToolCard(key) {
  showCard(toolView(key), () => toolView(key));
}

async function choosePrimary(key) {
  const before = state.primaryTool;
  state.primaryTool = key;
  forecast.cover = "";
  forecast.cursor = 0;
  forecast.all = false;
  closeCard();
  switchReportView("limits");
  paintOverview();
  if (!apiHas("save_primary_tool")) return;
  let res = null;
  try { res = await window.pywebview.api.save_primary_tool(key); } catch { res = null; }
  if (res?.ok) return announce(key ? `${toolByKey(key)?.label || "This tool"} is your primary tool` : "The primary tool is chosen automatically");
  if (state.primaryTool === key) {
    state.primaryTool = before;
    paintOverview();
  }
  showToast(res?.error || "Could not save this choice.");
}

/* ---- the next switch ---- */
/* The fastest pace, at or below the current one, with no gap in the next four hours. */
function easierPace(tool) {
  const pace = forecast.pace;
  let found = null;
  for (let next = Math.round(pace * 10) - 1; next >= 5 && found === null; next--) {
    forecast.pace = next / 10;
    projectTool(tool);
    if (!tool.gaps.some(g => g.from < forecast.now + HOLD)) found = next / 10;
  }
  forecast.pace = pace;
  projectTool(tool);
  return found;
}

function switchView() {
  const { lead, gap, eligible, cover, soon, linked } = leadInfo();
  if (!lead) return null;
  if (!gap) {
    return { title: "Forecast", body: lead.sure
      ? `<h2>${esc(lead.label)} stays available</h2><p>At ${forecast.pace.toFixed(1)}× pace, no gap is projected over the next seven days.</p>${cardActions(cardAction("close", "Done"))}`
      : `<h2>No pace forecast yet</h2><p>${esc(lead.label)} reports what is left. A forecast appears after a few readings of how fast you use it.</p>${cardActions(cardAction("close", "Done"))}` };
  }
  const now = gap.from <= forecast.now;
  const slower = soon && !now ? easierPace(lead) : null;
  const unknown = forecast.tools.filter(t => t !== lead && t.limits.length && !t.paused && !t.sure);
  const steps = [
    now ? datum(`${lead.brief} is out`, "Now") : datum(`Use ${lead.brief}`, "Until " + hzWhen(gap.from)),
    datum(cover ? `Switch to ${cover.brief}` : "No backup", now ? "Now" : hzWhen(gap.from), "t-accent"),
    datum(`Return to ${lead.brief}`, Number.isFinite(gap.to) ? hzWhen(gap.to) : "Not known")
  ].join("");
  return { title: "Next switch", body: `<p>${esc(lead.label)} · ${forecast.pace.toFixed(1)}× pace</p><div class="schedule">${steps}</div>
    ${slower !== null ? `<h3>Stay on ${esc(lead.brief)}</h3>${cardRow("pace:" + slower, "Avoid the gap for 4 hours", icon("speed"), `Try ${slower.toFixed(1)}×`)}` : ""}
    <h3>${gap.to > forecast.now + AHEAD ? "Tools clear for the next 7 days" : `Tools that can cover ${esc(hzGap(gap))}`}</h3>
    ${eligible.map(t => cardRow("cover:" + t.key, t.label, sizedLogo(t.key, 19), readingAt(t, gap.from), t.key === forecast.cover ? "picked" : "")).join("") || "<p>No single tool covers this interval.</p>"}
    ${unknown.length ? `<p class="help">No complete forecast yet: ${esc(unknown.map(t => t.brief).join(", "))}.</p>` : ""}
    <p>You switch tools yourself. This only previews the plan.</p>
    ${cardActions((linked ? cardAction("uncover", "Remove preview", "quiet") : "") + cardAction("reminders", "Remind me"))}` };
}

const openSwitchCard = () => showCard(switchView(), switchView);

/* ---- reminders: the same Windows alerts as in Settings ---- */
const alertKinds = () => h11NotificationView().kinds.filter(k => planAlert(k.key));

function remindersView() {
  const nf = state.notifications;
  const { lead, gap } = leadInfo();
  const kinds = alertKinds();
  const words = { dry: "Before a limit runs out", threshold: "When a limit gets low" };
  const rows = kinds.map(k => `<label class="pay-line"><input type="checkbox" data-alert="${esc(k.key)}" ${k.on ? "checked" : ""} ${nf.pending.some(p => p.key === k.key) ? "disabled" : ""}><span>${esc(words[k.key] || k.label || k.key)}</span></label>`).join("");
  return { title: "Run-out reminders", body: `<p>myBurnRate can send a Windows notification when a plan is forecast to run out before it refills.</p>
    ${rows || `<p>${nf.status === "loading" ? "Reading your settings…" : "Reminders are not available on this computer."}</p>`}
    ${lead && gap && gap.from > forecast.now ? datum(`Next: ${lead.brief}`, "Out around " + hzWhen(gap.from)) : ""}
    ${nf.testStatus ? `<p role="status">${esc(nf.testStatus)}</p>` : ""}
    ${cardActions((apiHas("send_test_notification") && kinds.length ? cardAction("test-alert", nf.testing ? "Sending…" : "Send a test", "quiet", nf.testing ? "disabled" : "") : "") + cardAction("close", "Done"))}` };
}

function openReminders() {
  h11LoadNotifications();
  showCard(remindersView(), remindersView);
}
document.getElementById("sheet").addEventListener("change", e => {
  if (e.target.dataset.alert) saveNotification(e.target.dataset.alert, e.target.checked);
});

/* ---- what the numbers mean ---- */
function basisView() {
  const data = state.report;
  const tools = data ? providerCountText(data.tools?.length ? data.tools : getNormalizedProviders(data)) : "";
  return { title: "Reading the numbers", body: `<h3>API value</h3><p>What your tokens would cost at each provider’s public API prices. It is an estimate, not a bill.</p>
    <h3>Plan costs</h3><p>Your subscription prices, spread over the days each plan was paid. They are always shown apart from API value.</p>
    <h3>Forecasts</h3><p>The first limit to run out sets the time, at the pace you have used it lately. The dial changes that pace on this screen only.</p>
    <h3>Missing readings</h3><p>A dash means there is no reading. A plus sign means part of the usage has no known price.</p>
    ${data ? `<p class="help">${esc([heroMetaText(data), tools].filter(Boolean).join(" · "))}</p>` : ""}${cardActions(cardAction("close", "Done"))}` };
}

/* ---- search ---- */
function searchItems() {
  const items = VIEWS.map(view => ({ name: VIEW_NAMES[view], todo: "page:" + view, lead: icon(VIEW_ICONS[view]), kind: "View" }));
  for (const [key, name] of Object.entries(workNames)) items.push({ name, todo: "workload:" + key, lead: icon("target"), kind: "Workload" });
  for (const t of forecast.tools) items.push({ name: t.label, todo: "tool:" + t.key, lead: sizedLogo(t.key, 18), kind: "Tool" });
  for (const row of reportModels()) items.push({ name: row.name, todo: `entity:model:${row.toolKey}:${row.key}`, lead: sizedLogo(row.toolKey, 18), kind: "Model" });
  for (const p of runsReport()?.projects || []) if (p.project) items.push({ name: p.project, todo: "entity:project::" + p.project, lead: `<span class="repo">${icon("projects", 17)}</span>`, kind: "Project" });
  for (const [tab, name] of [["sources", "Sources"], ["computers", "Computers"], ["plans", "Plan prices"], ["general", "General settings"]]) {
    items.push({ name, todo: "settings:" + tab, lead: icon("settings"), kind: "Settings" });
  }
  return items;
}

function paintMatches() {
  const query = document.getElementById("cardQuery").value.trim().toLowerCase();
  const found = searchItems().filter(i => query.split(/\s+/).every(word => (i.name + " " + i.kind).toLowerCase().includes(word)));
  putHtml(document.getElementById("matches"), found.slice(0, 40).map(i => cardRow(i.todo, i.name, i.lead, i.kind)).join("") || "<p>No matches</p>");
}

function openSearch() {
  showCard({ title: "Search", body: `<label class="sr-only" for="cardQuery">Search tools, models, projects and settings</label>
    <input id="cardQuery" type="search" placeholder="Search tools, models, projects…" autocomplete="off" spellcheck="false" maxlength="120" autofocus><div class="matches" id="matches"></div>` });
  paintMatches();
  document.getElementById("cardQuery").focus();
}
document.getElementById("sheet").addEventListener("input", e => { if (e.target.id === "cardQuery") paintMatches(); });
document.getElementById("sheet").addEventListener("keydown", e => {
  const query = document.getElementById("cardQuery");
  if (!query) return;
  const rows = Array.from(document.querySelectorAll("#matches button"));
  if (e.key === "Enter" && e.target === query) {
    e.preventDefault();
    rows[0]?.click();
  } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const next = rows.indexOf(e.target) + (e.key === "ArrowDown" ? 1 : -1);
    (next < 0 ? query : rows[Math.min(next, rows.length - 1)])?.focus();
  }
});

/* ---- the "…" menu ---- */
const isDark = () => document.documentElement.dataset.theme !== "light";

function paintThemeButton() {
  const label = isDark() ? "Light mode" : "Dark mode";
  const button = document.getElementById("themeBtn");
  putHtml(button, icon(isDark() ? "sun" : "moon"));
  button.title = "Switch to " + label.toLowerCase();
  button.setAttribute("aria-label", button.title);
  const row = document.getElementById("menuTheme");
  row.querySelector("use").setAttribute("href", isDark() ? "#i-sun" : "#i-moon");
  row.querySelector("span").textContent = label;
}

function paintMenu() {
  const put = (id, text) => { document.getElementById(id).textContent = text; };
  put("menuSearchKey", "Ctrl K");
  put("menuUpdated", document.getElementById("liveTime").textContent.replace(/^[·\s]+/, ""));
  put("menuScopeName", document.getElementById("scopeLabel").textContent);
  const alerts = alertKinds();
  put("menuAlertState", alerts.length ? alerts.some(k => k.on) ? "On" : "Off" : "");
  put("pinState", state.topmost ? "On" : "Off");
  put("settingsNote", state.updateInfo?.available ? "Update available" : "");
  const sources = document.getElementById("diagBtn");
  put("menuSources", sources.matches(".has-alarm, .has-warn") ? "Needs a look" : "");
  document.getElementById("menuAlerts").hidden = !apiHas("get_notification_settings");
  document.getElementById("menuPrices").hidden = document.getElementById("managePlansBtn").hidden;
  document.getElementById("menuFocus").hidden = window.innerWidth < 686;
  document.querySelector("#menuFocus span").textContent = panes.focus ? "Show all views" : "Focus one view";
  paintThemeButton();
}

function openMenu() {
  h11LoadNotifications();
  paintMenu();
  closeScopePopover(false);
  closeH9RangePopover(false);
  document.getElementById("opsMenu").showModal();
  document.getElementById("moreBtn").setAttribute("aria-expanded", "true");
  syncUiBusy();
}

const toggleTheme = () => window.selectTheme(isDark() ? "light" : "dark");
const openMini = () => {
  if (apiHas("show_tab")) window.pywebview.api.show_tab();
  else if (apiHas("minimize_window")) window.pywebview.api.minimize_window();
};

/* ---- everything a card, a tool or a suggestion can do ---- */
const CARD_ACTIONS = {
  close: closeCard,
  tool: openToolCard,
  switch: openSwitchCard,
  cover: key => { closeCard(); previewCover(key); },
  uncover: () => { closeCard(); dropCover(); },
  "pace-reset": () => setPace(1),
  pace: value => { closeCard(); forecast.cover = ""; setPace(Number(value)); },
  lead: choosePrimary,
  reminders: openReminders,
  "test-alert": () => window.h11SendTestNotification(),
  "add-source": () => openSettings("sources"),
  settings: tab => { closeCard(); openSettings(tab); },
  page: view => { closeCard(); switchReportView(view); },
  workload: key => openWorkload(key),
  usage: key => { closeCard(); showUsageOf(key); },
  included: fixIncluded,
  entity: openEntityCard,
  detail: openEntityDetail,
  runs: openRuns,
  "runs-retry": () => { loadRuns(true); renderBreakdown(); },
  "runs-page": page => paintRuns(Number(page)),
  "runs-save": saveRuns,
  "changes-by": by => rankChangesBy(by),
  "target-edit": openTargetForm,
  "target-remove": removeTarget,
  "target-retry": retryTargets,
  replay: openReplay,
  "apply-replay": applyReplay,
  "replay-retry": retryReplay,
  basis: () => showCard(basisView()),
  plan: openPlanCard,
  "other-price": openOtherPrice,
  "try-price": tryPrice,
  "plans-retry": () => loadPlanReport(true),
  simulate: openPauseTest,
  "apply-pause": applyPause,
  "undo-pause": undoPause,
  reload: () => loadUsage(true),
  sample: openSampleData,
  logs: openLogsFolder,
  quit: () => window.quitApp(),
  "recovery-file": showRecoveryFile,
  "recovery-dismiss": dismissRecoveryNotice
};
document.addEventListener("click", e => {
  const el = e.target.closest("[data-do]");
  if (!el || el.disabled) return;
  const code = el.dataset.do;
  const at = code.indexOf(":");
  const name = at < 0 ? code : code.slice(0, at);
  if (Object.hasOwn(CARD_ACTIONS, name)) CARD_ACTIONS[name](at < 0 ? "" : code.slice(at + 1), el);
});
document.addEventListener("keydown", e => {
  if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.key.toLowerCase() !== "k") return;
  if (state.settingsOpen || cardOpen() || upgradeStateLatched()) return;
  e.preventDefault();
  openSearch();
});
