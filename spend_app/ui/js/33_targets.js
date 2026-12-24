/* ---------- Usage targets: a monthly API value for one project ----------
   A target is always this month, every tool and every computer, whatever period the card behind it shows. */
const TARGETS_FRESH_MS = 60000;
const TARGET_MOST = 1000000;
const TARGETS_MOST = 40;
const targetBook = { request: 0, at: 0, report: null, loading: false, failed: false };
const TARGET_NOTE = "This does not stop or limit usage. It counts every connected computer and is saved on this one.";
const TARGET_GAPS = {
  unpriced: "Some of this project’s usage has no known price.",
  hub: "Only this computer’s usage was read. The sync server did not answer.",
  old: "The sync server’s last answer is old.",
  sync: "Some usage on this computer has not reached the sync server.",
  collection: "A tool on this computer could not be fully read.",
  computers: "Another computer is not connected now. Its latest usage may be missing.",
  unassigned: "Some usage this month has no project.",
  organization: "Your organization’s API usage is not recorded by project.",
  server: "Your sync server is older and does not say whether other usage is missing.",
  traycer: "Traycer usage is recorded by chat, not by project.",
  early: "It is too early in the month to estimate its end."
};

const targetsReady = () => apiHas("get_project_targets") && apiHas("set_project_target");
const targetOf = project => (targetBook.report?.targets || []).find(t => t.project === project);

/* Also refuses an answer that is still on its way. */
const forgetTargets = () => Object.assign(targetBook, { request: targetBook.request + 1, at: 0, report: null, loading: false, failed: false });

/* Targets are saved by project name, so another account's projects could match. Its amounts never stay.
   A server that only came or went leaves the form and what is typed in it. */
function dropTargets(accountChanged = true) {
  forgetTargets();
  if (accountChanged && cardOpen() && document.getElementById("targetForm")) closeCard();
}

async function loadTargets() {
  if (!targetsReady() || targetBook.loading || Date.now() - targetBook.at < TARGETS_FRESH_MS) return;
  const request = ++targetBook.request;
  targetBook.loading = true;
  let res = null;
  try { res = await window.pywebview.api.get_project_targets(); } catch { res = null; }
  if (request !== targetBook.request) return;
  const ok = !!res?.ok && Array.isArray(res.targets) && (res.viewEpoch ?? null) === usageViewEpoch;
  Object.assign(targetBook, { at: Date.now(), report: ok ? res : null, loading: false, failed: !ok });
  if (viewShown("spend") && state.breakdown === "project") renderBreakdown();
  refreshCard();
}

/* Saved targets whose project is not in the list on screen, so that they can still be seen and removed. */
function otherTargetsHtml(listed) {
  if (!targetsReady()) return "";
  loadTargets();
  const rows = (targetBook.report?.targets || []).filter(t => !listed.has(t.project));
  return rows.length ? `<p class="entries-empty">Targets of projects not listed here</p>` + rows.map(t =>
    `<button type="button" class="entry" data-do="${esc("entity:project::" + t.project)}" aria-haspopup="dialog"><span class="entry-top"><span class="repo">${icon("projects", 17)}</span><b>${esc(t.project)}</b><small>this month</small><span class="cost">${
      h9Finite(t.pct) === null ? "Unpriced" : `${Math.floor(t.pct)}% of ${esc(fmtMoney(t.usd))}`}</span></span></button>`).join("") : "";
}

/* The card of such a project holds only its target. */
const targetOnlyView = project => targetOf(project) ? { title: project, logo: `<span class="repo">${icon("projects", 22)}</span>`,
  body: `<p>This project is not in the list for the period you chose.</p>${targetBlock(project)}${cardActions(cardAction("close", "Done"))}` } : null;

function retryTargets() {
  targetBook.at = 0;
  targetBook.failed = false;
  refreshCard();
}

/* ---- in the project's card ---- */
function targetAlertText() {
  const alerts = targetBook.report?.notifications;
  if (!alerts?.available) return "This computer cannot show notifications. Open the project to see how close it is.";
  return alerts.on ? "You get one notification at the early warning and one at 100%." : "Its notification is off in Settings → General.";
}

function targetState(t, amount, low) {
  const end = h9Finite(t.projectedUsd);
  const pace = usd => `At this pace, ${low ? "at least" : "about"} ${fmtMoney(usd)}`;
  if (t.state === "passed") return "This project passed its target." + (end === null ? "" : ` ${pace(end)} by month end.`);
  if (t.state === "heading_over") return `${pace(end - t.usd)} over the target by month end.`;
  if (t.state === "within") return end === null ? "At this pace, the month stays within the target." : `${pace(end)} by month end, within the target.`;
  if (amount !== null && end !== null) return `${pace(end)} by month end.`;
  return amount === null ? "None of the usage recorded this month has a known price." : `${low ? "At least " : ""}${fmtMoney(amount)} recorded${low ? "" : " so far"}.`;
}

/* Used, where the month is heading, and the target, on one scale. A little track stays free after the longest part. */
function targetMeter({ usd, used, projected }) {
  const spent = used || 0, ahead = Math.max(spent, projected || 0);
  const end = Math.max(usd, ahead) * 1.06;
  const at = n => (n / end * 100).toFixed(1);
  const part = (from, to, kind) => to > from ? `<s${kind} style="left:${at(from)}%;width:${at(to - from)}%"></s>` : "";
  return `<span class="meter" aria-hidden="true">${part(spent, Math.min(ahead, usd), "")}${part(Math.max(spent, usd), ahead, ' class="is-over"')}<i style="width:${at(spent)}%"></i><u style="left:${at(usd)}%"></u></span>`;
}

function targetHtml(t) {
  const used = h9Finite(t.usedUsd), projected = h9Finite(t.projectedUsd), pct = h9Finite(t.pct);
  // An older or damaged answer without its gaps is not a complete one.
  const gaps = Array.isArray(t.gaps) ? t.gaps : ["other"];
  const low = gaps.some(gap => gap !== "early");
  const state = t.state === "within" && gaps.length ? "unknown" : t.state;
  const hot = state === "passed" || state === "heading_over";
  const early = (t.levels || []).find(level => level < 100);
  const why = gaps.map(gap => TARGET_GAPS[gap] || "Some usage may be missing.");
  return `<div class="answer"><div><small>${low && used !== null ? "This month, at least" : "This month so far"}</small><strong>${used === null ? "Unpriced" : fmtMoney(used)}</strong> <span>of ${fmtMoney(t.usd)}</span></div>${
    pct === null ? "" : `<span class="chip${hot ? " is-warn" : ""}">${Math.floor(pct)}%${low ? "+" : ""} of target</span>`}</div>
    ${targetMeter({ ...t, used, projected })}
    <p class="meter-key" aria-hidden="true"><span>Used</span>${projected === null ? "" : "<span>Expected by month end</span>"}<span>Target</span></p>
    <p class="${hot ? "t-warn" : ""}">${esc(targetState({ ...t, state }, used, low))}</p>
    ${early ? `<p class="help">Early warning at ${early}%${h9Finite(t.crossed) >= early ? ", reached" : ""}.</p>` : ""}
    ${low ? `<details class="later" data-fold="missing"><summary>What may be missing</summary><ul class="target-gaps">${why.map(text => `<li>${esc(text)}</li>`).join("")}</ul></details>`
      : why.length ? `<p class="help">${esc(why.join(" "))}</p>` : ""}`;
}

/* The card asks for a target whenever it is drawn. A recent answer is kept, also a failed one. */
function targetBlock(project) {
  if (!targetsReady()) return "";
  loadTargets();
  const { report, failed } = targetBook;
  const target = targetOf(project);
  // One quiet row until there is a target.
  if (report && !target) return cardRow("target-edit:" + project, "Set a monthly target", icon("target", 16));
  const body = failed ? '<p>The target could not be read. <button type="button" class="link-btn" data-do="target-retry">Try again</button></p>'
    : !report ? '<p role="status">Reading the target…</p>' : targetHtml(target);
  return `<section class="target${target?.state === "passed" ? " is-hot" : ""}" aria-labelledby="targetTitle"><div class="between"><h3 id="targetTitle">Monthly target</h3>${
    target ? `<button type="button" class="text-btn" data-do="${esc("target-edit:" + project)}">${icon("edit", 13)}Edit</button>` : ""}</div>${body}</section>`;
}

/* ---- setting it ---- */
/* The form is a card of its own without a live rebuild, so new readings never replace what is typed. */
const TARGET_LEVELS = [50, 70, 80, 90];
function openTargetForm(project) {
  const target = targetOf(project);
  const early = target ? target.levels.find(level => level < 100) ?? 0 : 80;
  // A level saved by another version stays available.
  const levels = [0, ...new Set([...TARGET_LEVELS, ...(early ? [early] : [])])].sort((a, b) => a - b);
  showCard({ title: target ? "Edit monthly target" : "Set a monthly target", sub: project, body: `<form id="targetForm" data-project="${esc(project)}" novalidate>
    <label for="targetUsd">Target for this project, at API prices</label>
    <span class="money-field"><span aria-hidden="true">$</span><input id="targetUsd" name="targetUsd" type="number" autocomplete="off" value="${esc(target?.usd ?? "")}" inputmode="decimal" min="0.01" max="${TARGET_MOST}" step="0.01" required aria-describedby="targetUsdError targetHelp" autofocus><span aria-hidden="true">a month</span></span>
    <p class="t-warn" id="targetUsdError" role="alert"></p>
    <p class="help">${esc(TARGET_NOTE)}</p>
    <fieldset class="levels"><legend>Warn me at</legend><div class="picks">${levels.map(level =>
      `<label><input type="radio" name="targetWarn" value="${level}"${level === early ? " checked" : ""}><span>${level ? level + "%" : "Off"}</span></label>`).join("")}</div></fieldset>
    <p class="help" id="targetHelp">${esc(targetAlertText())}</p>
    ${cardActions((target ? cardAction("target-remove:" + project, "Remove", "quiet is-left") : "") + cardAction("entity:project::" + project, "Cancel", "quiet") + '<button type="submit" class="action primary">Save target</button>')}</form>` });
}

/* What was typed, or why it cannot be used. */
function readTarget(usdField, early) {
  const usd = Math.round(Number(usdField.value) * 100) / 100;
  if (usdField.validity?.badInput || !(usd >= 0.01 && usd <= TARGET_MOST)) return { error: "Enter an amount from $0.01 to $1,000,000." };
  return { usd, levels: early > 0 ? [early, 100] : [100] };
}

function markTargetField(id, error) {
  document.getElementById(id + "Error").textContent = error;
  const field = document.getElementById(id);
  if (error) field.setAttribute("aria-invalid", "true");
  else field.removeAttribute("aria-invalid");
}

/* A saved change is read again before it is shown. False when nothing was saved. */
async function changeTarget(project, usd, levels) {
  let res = null;
  try { res = await window.pywebview.api.set_project_target(project, usd, levels); } catch { res = null; }
  if (res?.ok) forgetTargets();
  else showToast(res?.error || "Could not save this target.");
  return !!res?.ok;
}

async function saveTarget(form) {
  const project = form.dataset.project;
  const field = document.getElementById("targetUsd");
  const draft = readTarget(field, Number(form.querySelector('input[name="targetWarn"]:checked')?.value || 0));
  markTargetField("targetUsd", draft.error || "");
  if (draft.error) return field.focus();
  if (!targetOf(project) && targetBook.report?.targets.length >= TARGETS_MOST) return showToast(`You can set up to ${TARGETS_MOST} targets. Remove one from its project first.`);
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  const saved = await changeTarget(project, draft.usd, draft.levels);
  button.disabled = false;
  if (!saved) return void (button.isConnected && button.focus());
  announce("Target saved");
  // A project outside the list has no card until its target is read again.
  if (!runsReport()?.projects.some(p => p.project === project)) await loadTargets();
  if (cardOpen() && form.isConnected) openEntityCard("project::" + project);
}

async function removeTarget(project, button) {
  button.disabled = true;
  const removed = await changeTarget(project, null);
  button.disabled = false;
  if (!removed) return void (button.isConnected && button.focus());
  announce("Target removed");
  // The person may have moved on while it was removed.
  if (!button.isConnected) return;
  // A project outside the list has no card without its target.
  if (runsReport()?.projects.some(p => p.project === project)) openEntityCard("project::" + project);
  else closeCard();
}
document.getElementById("sheet").addEventListener("submit", e => {
  if (e.target.id !== "targetForm") return;
  e.preventDefault();
  if (!e.target.querySelector("button[type=submit]").disabled) saveTarget(e.target);
});
document.getElementById("sheet").addEventListener("input", e => {
  if (e.target.id === "targetUsd" && e.target.hasAttribute("aria-invalid")) markTargetField("targetUsd", "");
});
