/* ---------- Usage targets: a monthly API value for one project ----------
   A target is always this month, every tool and every computer, whatever period the card behind it shows. */
const TARGETS_FRESH_MS = 60000;
const TARGET_MOST = 1000000;
const TARGETS_MOST = 40;
const targetBook = { request: 0, at: 0, report: null, loading: false, failed: false };
const TARGET_NOTE = "Saved on this computer. Counts usage from every connected computer. Not a spending limit.";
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
  if (!alerts?.available) return "Notifications are not available here, so check the amount in this card.";
  return alerts.on ? "You get one notification when a warning level is passed." : "Its notification is off in Settings → General.";
}

function targetState(t, amount, low) {
  const early = h9Finite(t.crossed);
  const level = early !== null && early < 100 ? ` It passed the ${early}% warning level.` : "";
  if (t.state === "passed") return "This project passed its target.";
  if (t.state === "heading_over") return "At this month’s average pace, it would end over the target." + level;
  if (t.state === "within") return "The estimate for the month stays within the target." + level;
  return amount === null ? "None of the usage recorded this month has a known price." : `${low ? "At least " : ""}${fmtMoney(amount)} recorded${low ? "" : " so far"}.${level}`;
}

function targetHtml(t) {
  const used = h9Finite(t.usedUsd), projected = h9Finite(t.projectedUsd), pct = h9Finite(t.pct);
  // An older or damaged answer without its gaps is not a complete one.
  const gaps = Array.isArray(t.gaps) ? t.gaps : ["other"];
  const low = gaps.some(gap => gap !== "early");
  const state = t.state === "within" && gaps.length ? "unknown" : t.state;
  return `${datum("Used this month, all tools", (used !== null && low ? "At least " : "") + (used === null ? "Unpriced" : fmtMoney(used)))}
    ${datum("Target", fmtMoney(t.usd) + (pct === null ? "" : ` · ${Math.floor(pct)}% used`))}
    <span class="bar"><i style="width:${Math.min(100, Math.max(0, pct || 0)).toFixed(1)}%"></i></span>
    ${projected === null ? "" : datum("Estimated month end", (low ? "At least " : "") + fmtMoney(projected))}
    <p class="${state === "passed" || state === "heading_over" ? "t-warn" : ""}">${esc(targetState({ ...t, state }, used, low))}</p>
    ${gaps.length ? `<ul class="target-gaps">${gaps.map(gap => `<li>${esc(TARGET_GAPS[gap] || "Some usage may be missing.")}</li>`).join("")}</ul>` : ""}
    ${projected === null ? "" : '<p class="help">The estimate continues this month’s average pace.</p>'}`;
}

/* The card asks for a target whenever it is drawn. A recent answer is kept, also a failed one. */
function targetBlock(project) {
  if (!targetsReady()) return "";
  loadTargets();
  const { report, failed } = targetBook;
  const target = targetOf(project);
  const body = failed ? '<p>The target could not be read. <button type="button" class="link-btn" data-do="target-retry">Try again</button></p>'
    : !report ? '<p role="status">Reading the target…</p>'
    : `${target ? targetHtml(target) : "<p>Choose an API value for one month and see how close this project comes to it.</p>"}
      <p class="help">${esc(TARGET_NOTE)} ${esc(targetAlertText())}</p>
      ${cardActions(target ? cardAction("target-remove:" + project, "Remove target", "quiet") + cardAction("target-edit:" + project, "Edit target", "quiet")
        : cardAction("target-edit:" + project, "Set a target", "quiet"))}`;
  return `<section class="target${target?.state === "passed" ? " is-hot" : ""}" aria-labelledby="targetTitle"><h3 id="targetTitle">Monthly usage target</h3>${body}</section>`;
}

/* ---- setting it ---- */
/* The form is a card of its own without a live rebuild, so new readings never replace what is typed. */
function openTargetForm(project) {
  const target = targetOf(project);
  const early = target ? target.levels.find(level => level < 100) ?? "" : 80;
  const field = (id, value, extra) => `<input id="${id}" name="${id}" type="number" autocomplete="off" value="${esc(value)}" ${extra}>`;
  showCard({ title: "Monthly usage target", sub: project, body: `<form id="targetForm" data-project="${esc(project)}" novalidate>
    <label for="targetUsd">Target in USD, at API prices</label>
    ${field("targetUsd", target?.usd ?? "", `inputmode="decimal" min="0.01" max="${TARGET_MOST}" step="0.01" required aria-describedby="targetUsdError" autofocus`)}
    <p class="t-warn" id="targetUsdError" role="alert"></p>
    <label for="targetWarn">Early warning, in % of the target</label>
    ${field("targetWarn", early, 'inputmode="numeric" min="1" max="99" step="1" aria-describedby="targetWarnHelp targetWarnError"')}
    <p class="help" id="targetWarnHelp">100% always counts. Leave this empty for no early warning.</p>
    <p class="t-warn" id="targetWarnError" role="alert"></p>
    <p class="help">${esc(TARGET_NOTE)} ${esc(targetAlertText())}</p>
    ${cardActions(cardAction("entity:project::" + project, "Cancel", "quiet") + '<button type="submit" class="action primary">Save target</button>')}</form>` });
}

/* What was typed, or the first field that needs another value. */
function readTarget(usdField, warnField) {
  const usd = Math.round(Number(usdField.value) * 100) / 100;
  if (usdField.validity?.badInput || !(usd >= 0.01 && usd <= TARGET_MOST)) return { field: "targetUsd", error: "Enter an amount from $0.01 to $1,000,000." };
  const warn = warnField.value.trim();
  const early = Number(warn);
  if (warnField.validity?.badInput || (warn && !(Number.isInteger(early) && early >= 1 && early <= 99))) {
    return { field: "targetWarn", error: "Enter a whole number from 1 to 99, or leave it empty." };
  }
  return { usd, levels: warn ? [early, 100] : [100] };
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
  const draft = readTarget(document.getElementById("targetUsd"), document.getElementById("targetWarn"));
  for (const id of ["targetUsd", "targetWarn"]) markTargetField(id, draft.field === id ? draft.error : "");
  if (draft.error) return document.getElementById(draft.field).focus();
  if (!targetOf(project) && targetBook.report?.targets.length >= TARGETS_MOST) return showToast(`You can set up to ${TARGETS_MOST} targets. Remove one from its project first.`);
  const button = form.querySelector("button[type=submit]");
  button.disabled = true;
  const saved = await changeTarget(project, draft.usd, draft.levels);
  button.disabled = false;
  if (!saved) return;
  announce("Target saved");
  // A project outside the list has no card until its target is read again.
  if (!runsReport()?.projects.some(p => p.project === project)) await loadTargets();
  if (cardOpen() && form.isConnected) openEntityCard("project::" + project);
}

async function removeTarget(project, button) {
  button.disabled = true;
  const removed = await changeTarget(project, null);
  button.disabled = false;
  if (!removed) return;
  announce("Target removed");
  refreshCard();
}
document.getElementById("sheet").addEventListener("submit", e => {
  if (e.target.id !== "targetForm") return;
  e.preventDefault();
  if (!e.target.querySelector("button[type=submit]").disabled) saveTarget(e.target);
});
document.getElementById("sheet").addEventListener("input", e => {
  if (["targetUsd", "targetWarn"].includes(e.target.id) && e.target.hasAttribute("aria-invalid")) markTargetField(e.target.id, "");
});
