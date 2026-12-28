/* Scope Popover */
function closeScopePopover(returnFocus = true) {
  const pop = document.getElementById("scopePopover");
  if (!pop.classList.contains("open")) return false;
  pop.classList.remove("open");
  document.getElementById("scopeBackdrop").classList.remove("open");
  pop.inert = true;
  const trigger = document.getElementById("scopeBtn");
  trigger.setAttribute("aria-expanded", "false");
  syncUiBusy();
  if (returnFocus) trigger.focus();
  return true;
}

/* Anchor the menu to whichever edge of the trigger keeps it on screen. In the
   narrow layout the trigger wraps to the left of a second row, so right-edge
   anchoring would push the 194px menu past the window's left edge. */
function fitMenuHeight(pop, rect, alignLeft = false) {
  const height = document.documentElement.clientHeight || window.innerHeight;
  const below = Math.max(0, Math.floor(height - rect.bottom - 13));
  const above = Math.max(0, Math.floor(rect.top - 13));
  const flip = above > below && pop.scrollHeight + 2 > below;
  const available = Math.min(340, flip ? above : below);
  pop.style.maxHeight = available + "px";
  pop.style.overflowY = "auto";
  pop.style.top = flip ? "auto" : Math.round(rect.bottom + 5) + "px";
  pop.style.bottom = flip ? Math.round(height - rect.top + 5) + "px" : "auto";
  pop.style.transformOrigin = (flip ? "bottom " : "top ") + (alignLeft ? "left" : "right");
}

function positionScopePopover() {
  const pop = document.getElementById("scopePopover");
  const btnRect = document.getElementById("scopeBtn").getBoundingClientRect();
  const margin = 8;
  const viewW = document.documentElement.clientWidth || window.innerWidth;
  const width = Math.min(194, viewW - margin * 2);
  const alignLeft = btnRect.left + btnRect.width / 2 < viewW / 2;
  const preferred = alignLeft ? btnRect.left : btnRect.right - width;
  const left = Math.max(margin, Math.min(Math.round(preferred), viewW - width - margin));
  pop.style.width = `${width}px`;
  pop.style.left = `${left}px`;
  pop.style.right = "auto";
  fitMenuHeight(pop, btnRect, alignLeft);
}

function toggleScopePopover() {
  closeH9RangePopover(false);
  const pop = document.getElementById("scopePopover");
  const back = document.getElementById("scopeBackdrop");
  if (pop.classList.contains("open")) {
    closeScopePopover(true);
    return;
  }
  const machines = state.report?.machines || [];
  const items = [{ id: "all", name: "All computers", online: true }, ...machines];
  pop.innerHTML = items.map(m => `
    <button class="scope-opt ${state.machine === m.id ? "selected" : ""}" type="button" role="menuitemradio" aria-checked="${state.machine === m.id}" data-scope-id="${esc(m.id)}">
      <span>
        ${m.id !== "all" ? `<span class="scope-dot ${m.online === false ? "offline" : ""}" aria-hidden="true"></span>` : ""}
        ${esc(m.name || m.id)}
      </span>
      ${state.machine === m.id ? '<span aria-hidden="true">✓</span>' : ""}
    </button>
  `).join("");
  positionScopePopover();
  pop.inert = false;
  pop.classList.add("open");
  back.classList.add("open");
  document.getElementById("scopeBtn").setAttribute("aria-expanded", "true");
  syncUiBusy();
  (pop.querySelector(".scope-opt.selected") || pop.querySelector(".scope-opt"))?.focus();
}

document.getElementById("scopePopover").addEventListener("keydown", (e) => {
  const opts = Array.from(document.querySelectorAll("#scopePopover .scope-opt"));
  const at = opts.indexOf(document.activeElement);
  let next = -1;
  if (e.key === "ArrowDown") next = (at + 1) % opts.length;
  else if (e.key === "ArrowUp") next = (at - 1 + opts.length) % opts.length;
  else if (e.key === "Home") next = 0;
  else if (e.key === "End") next = opts.length - 1;
  else if (e.key === "Tab") { e.preventDefault(); closeScopePopover(true); return; }
  if (next >= 0) {
    e.preventDefault();
    opts[next].focus();
  }
});

window.selectScope = function(machineId) {
  if (machineId !== state.machine && state.h9View === "detail") resetH9DetailData();
  state.machine = machineId;
  closeScopePopover(true);
  loadUsage(false, { fromSwitch: true });
};

/* Settings Sheet */
window.openSettings = async function(tab = "sources", trigger = null) {
  closeScopePopover(false);
  closeH9RangePopover(false);
  const sheet = document.getElementById("settingsSheet");
  const wasOpen = state.settingsOpen;
  if (!wasOpen) {
    state.settingsTrigger = trigger;
    document.getElementById("sourceQuery").value = "";
    directoryBook.query.settings = "";
  }
  state.settingsOpen = true;
  syncUiBusy();
  setSettingsTab(tab, false);
  sheet.inert = false;
  const shellEl = document.getElementById("appShell");
  shellEl.inert = true;
  shellEl.classList.add("sheet-open");
  sheet.classList.add("open");
  if (!wasOpen) {
    (sheet.querySelector(".sheet-tab.active") || document.getElementById("settingsDoneBtn")).focus();
  }
  await refreshSettingsData();
};

function rememberPlanDraft() {
  const { editor, saving } = state.planSettings;
  const form = document.getElementById("planEditor");
  if (form && editor && !editor.preview && !saving) {
    Object.assign(editor.values, Object.fromEntries(new FormData(form)));
  }
}

window.closeSettings = function(returnFocus = true) {
  if (!state.settingsOpen) return;
  rememberPlanDraft();
  /* H11 settings */
  state.settingsOpen = false;
  h11StopScanPollIfIdle();
  settingsRequest++;
  state.forceReauthSignIn = false;
  const sheet = document.getElementById("settingsSheet");
  sheet.classList.remove("open");
  sheet.inert = true;
  const shellEl = document.getElementById("appShell");
  shellEl.inert = false;
  shellEl.classList.remove("sheet-open");
  syncUiBusy();
  if (returnFocus) focusShown(state.settingsTrigger || document.getElementById("settingsBtn"));
  state.settingsTrigger = null;
};

function setSettingsTab(tab, rerender = true) {
  const changed = tab !== state.settingsTab;
  if (state.settingsTab === "plans") rememberPlanDraft();
  state.settingsTab = tab;
  const tabBar = document.querySelector(".sheet-tabs");
  const tabs = Array.from(document.querySelectorAll(".sheet-tab"));
  const idx = Math.max(0, tabs.findIndex(b => b.dataset.tab === tab));
  if (tabBar) tabBar.dataset.idx = String(idx);
  tabs.forEach(b => {
    const on = b.dataset.tab === tab;
    b.classList.toggle("active", on);
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;
  });
  if (rerender || state.settingsOpen) renderSettingsBody();
  if (changed) {
    const body = document.getElementById("sheetBody");
    if (body) {
      body.scrollTop = 0;
      body.classList.remove("tab-switch");
      void body.offsetWidth;
      body.classList.add("tab-switch");
    }
  }
  if (tab === "plans" && !state.planSettings.editor) loadPlanSettings();
  /* H11 settings */
  h11EnsureSettingsTabExtras(tab, true);
}

function sourcesEditorHasActiveDraft() {
  if (!state.settingsOpen || state.settingsTab !== "sources") return false;
  if (!state.editingSource && !state.addingProvider) return false;
  const body = document.getElementById("sheetBody");
  if (!body) return false;
  const active = document.activeElement;
  const inputs = [];
  if (state.editingSource) {
    const srcInp = document.getElementById("srcInput_" + state.editingSource);
    const profInp = document.getElementById("profName_" + state.editingSource);
    if (srcInp && body.contains(srcInp)) inputs.push(srcInp);
    if (profInp && body.contains(profInp)) inputs.push(profInp);
  }
  if (state.addingProvider) {
    const addPath = document.getElementById("addPath_" + state.addingProvider);
    const addName = document.getElementById("addName_" + state.addingProvider);
    if (addPath && body.contains(addPath)) inputs.push(addPath);
    if (addName && body.contains(addName)) inputs.push(addName);
  }
  for (const inp of inputs) {
    if (!inp || inp.hidden || inp.disabled) continue;
    if (active === inp) return true;
    const val = String(inp.value ?? "");
    const def = String(inp.defaultValue ?? "");
    if (val !== def) return true;
    if (inp.id.startsWith("srcInput_") && inp.type === "password" && val.trim() !== "") return true;
  }
  return false;
}

let settingsRequest = 0;
let settingsRepaintDue = false;
async function refreshSettingsData() {
  if (!apiAvailable()) return;
  const request = ++settingsRequest;
  let res = null;
  try {
    res = await window.pywebview.api.get_settings_data();
  } catch (err) {
    if (request === settingsRequest) showToast("Could not load settings.");
    return;
  }
  if (request !== settingsRequest) return;
  if (res && res.ok) {
    state.settingsData = res;
    if (state.settingsOpen && state.settingsTab !== "plans" && !sourcesEditorHasActiveDraft()) {
      // A repaint would close a menu under the pointer. closeCpSelect does it instead.
      if (document.querySelector("#sheetBody .cp-select.open")) settingsRepaintDue = true;
      else renderSettingsBody();
    }
  } else if (res && res.error) {
    showToast(res.error);
  }
  /* H11 settings */
  if (state.settingsOpen) h11EnsureSettingsTabExtras(state.settingsTab);
}

// Limit search to the display names. Keep paths, detected folders, connection
// details, and the contents of any editor out of the search index.
function filterSources(resetScroll = false) {
  const finder = document.getElementById("sourceFinder");
  const groups = document.getElementById("sourceGroups");
  const conns = state.settingsData?.connections || [];
  if (state.settingsTab !== "sources" || !groups || !conns.length) {
    finder.hidden = true;
    return;
  }
  const input = document.getElementById("sourceQuery");
  const editing = !!(state.editingSource || state.addingProvider);
  const profiles = conns.map(connectionProfiles);
  const many = profiles.reduce((count, items) => count + items.length, 0) >= 4;
  if (!many) input.value = "";
  finder.hidden = !many || editing;
  const terms = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  let visible = 0;
  conns.forEach((c, i) => {
    const row = groups.children[i];
    if (!row) return;
    const names = [c.name, ...profiles[i].map(p => p.name)].filter(Boolean).join(" ").toLowerCase();
    const active = state.editingProfile?.source === c.source || state.addingProvider === c.source;
    row.hidden = !active && !terms.every(term => names.includes(term));
    if (!row.hidden) visible++;
  });
  document.getElementById("sourceMatches").textContent = terms.length ? visible + " of " + conns.length : "";
  document.getElementById("clearSources").hidden = !input.value;
  document.getElementById("sourceEmpty").hidden = visible !== 0;
  if (resetScroll) document.getElementById("sheetBody").scrollTop = 0;
}

function resetSourceSearch() {
  const input = document.getElementById("sourceQuery");
  input.value = "";
  filterSources(true);
  input.focus({ preventScroll: true });
}
document.getElementById("sourceQuery").addEventListener("input", () => filterSources(true));
document.getElementById("clearSources").addEventListener("click", resetSourceSearch);
document.addEventListener("keydown", e => {
  if (!state.settingsOpen || state.settingsTab !== "sources" || document.getElementById("sourceFinder").hidden ||
      !(e.ctrlKey || e.metaKey) || e.altKey || e.key.toLowerCase() !== "f") return;
  e.preventDefault();
  const input = document.getElementById("sourceQuery");
  input.focus();
  input.select();
});

function renderSettingsBody() {
  const body = document.getElementById("sheetBody");
  const active = document.activeElement;
  let focusId = null;
  let focusIdx = -1;
  if (body.contains(active)) {
    if (active.id) focusId = active.id;
    else focusIdx = Array.from(body.querySelectorAll("button, input, a")).indexOf(active);
  }
  paintSettingsBody();
  filterSources();
  let target = null;
  if (focusId) target = document.getElementById(focusId);
  else if (focusIdx >= 0) target = body.querySelectorAll("button, input, a")[focusIdx];
  if (target && state.settingsOpen) target.focus({ preventScroll: true });
  if (focusId === "dirQuery_settings") target?.setSelectionRange(active.selectionStart, active.selectionEnd);
}

function switchRow(id, title, desc, on, action, disabled) {
  return `
    <div class="toggle-row">
      <div>
        <div class="source-name" id="${id}Label">${title}</div>
        <div class="source-meta" id="${id}Desc">${desc}</div>
      </div>
      <button class="switch ${on ? "on" : ""}" id="${id}" type="button" role="switch" aria-checked="${on ? "true" : "false"}" aria-labelledby="${id}Label" aria-describedby="${id}Desc" data-switch-action="${esc(action)}"${disabled ? " disabled" : ""}></button>
    </div>`;
}

/* Glass window: what the switch shows for the current glass state.
   Unsupported (or no bridge method): off and disabled with the reason.
   Enabled but not active on a supported PC with a reason: on, with the reason text (never pretend glass is on). */
const GLASS_DESC = "Blur what is behind the window. Small text looks slightly softer.";
const GLASS_REASONS = {
  "windows-too-old": "Needs Windows 11 version 22H2 or later",
  "transparency-off": "Turn on Transparency effects in Windows settings to use this",
  "not-windows": "Available on Windows 11",
  "apply-failed": "Could not turn glass on. Try again.",
  "pending": "Turning on…"
};
function glassSwitchView() {
  const g = state.glass;
  const reasonText = GLASS_REASONS[g.reason] || "Not available on this PC";
  if (!apiHas("set_glass_window") || !g.supported) {
    return { on: false, disabled: true, desc: apiHas("set_glass_window") ? reasonText : "Not available on this PC" };
  }
  if (g.enabled && !g.active && g.reason) return { on: true, disabled: false, desc: reasonText };
  return { on: !!g.enabled, disabled: false, desc: GLASS_DESC };
}
/* Auto-fade is paused by the host while glass is active; the saved setting is untouched. */
function autoFadeDesc() {
  return state.glass.active ? "Paused while Glass window is on" : "Fade when the pointer leaves, including while pinned";
}
function syncGlassSwitch() {
  const fadeDesc = document.getElementById("sw_autofadeDesc");
  if (fadeDesc) fadeDesc.textContent = autoFadeDesc();
  const el = document.getElementById("sw_glass");
  if (!el) return;
  const v = glassSwitchView();
  el.classList.toggle("on", v.on);
  el.setAttribute("aria-checked", v.on ? "true" : "false");
  el.disabled = v.disabled;
  const desc = document.getElementById("sw_glassDesc");
  if (desc) desc.textContent = v.desc;
}

function updateProgressHtml(progress) {
  if (!progress) return "";
  const phase = String(progress.phase || "Working").replace(/^./, c => c.toUpperCase());
  const pct = Number(progress.percent);
  if (progress.percent === null || progress.percent === undefined || !Number.isFinite(pct)) {
    return `<span class="update-progress" role="status">${esc(phase)}\u2026</span>`;
  }
  const clamped = Math.max(0, Math.min(100, Math.round(pct)));
  return `<span class="update-progress" role="status">${esc(phase)} ${clamped}%<span class="update-bar" aria-hidden="true"><span style="width:${clamped}%"></span></span></span>`;
}

function updatesHtml() {
  const u = state.update || {};
  const info = state.updateInfo;
  const chk = state.updateCheck;
  const kind = u.kind || "";
  const kindLabel = ({ installer: "Installed app", portable: "Portable copy", source: "Source install", wheel: "Managed Python runtime" })[kind] || "";
  const ver = state.version || u.current || "";
  const canCheck = apiHas("check_for_update");
  const busy = chk.status === "checking" || chk.status === "installing" || chk.status === "restarting";
  let body = "";
  const showLastErr = !!(u.lastError && chk.status === "idle");
  if (chk.error || showLastErr) body += `<div class="setting-note err" role="alert">${esc(chk.error || u.lastError)}</div>`;
  if (chk.status === "restarting") {
    body += `<div class="setting-note" role="status">Restarting myBurnRate to finish the update\u2026</div>`;
  } else if (info && info.available) {
    const notes = String(info.notes || "").trim();
    body += `
      <div class="update-actions">
        <span class="source-name">Version ${esc(info.version || "")} available</span>
        ${info.canInstall
          ? `<button class="btn-primary" id="updInstallBtn" type="button" onclick="installUpdate()" ${busy ? "disabled" : ""}>${chk.status === "installing" ? "Installing\u2026" : "Install &amp; restart"}</button>${updateProgressHtml(info.progress)}`
          : (info.pageUrl ? `<a class="btn-secondary" id="updPageLink" href="${esc(info.pageUrl)}" target="_blank" rel="noopener" onclick="return openUpdatePage(this.href)">Open download page</a>` : "")}
      </div>
      ${notes ? `<div class="setting-note">${esc(notes.length > 280 ? notes.slice(0, 277) + "\u2026" : notes)}</div>` : ""}`;
  } else if (chk.status === "done" && !chk.error) {
    body += `<div class="setting-note" role="status">${info && info.turnedOff ? "Update checks are turned off on this computer." : "You&#8217;re up to date."}</div>`;
  }
  if (kind === "source") {
    body += `<div class="setting-note">This copy updates through pip or git.</div>`;
  }
  return `
    <div class="update-block">
      <div class="update-head">
        <div>
          <div class="source-name">Updates</div>
          <div class="source-meta">${ver ? `Version ${esc(ver)}` : "Version unknown"}${kindLabel ? ` &middot; ${kindLabel}` : ""}</div>
        </div>
        ${canCheck ? `<button class="btn-secondary" id="updCheckBtn" type="button" onclick="checkForUpdates()" ${busy ? "disabled" : ""}>${chk.status === "checking" ? "Checking\u2026" : "Check for updates"}</button>` : ""}
      </div>
      ${body}
    </div>`;
}

function renderOpenPlanSettings() {
  if (state.settingsOpen && state.settingsTab === "plans") renderSettingsBody();
}

async function loadPlanSettings() {
  const settings = state.planSettings;
  if (state.demo || !apiHas("get_plan_settings") || settings.loading || settings.saving) return;
  settings.loading = true;
  settings.error = "";
  renderOpenPlanSettings();
  if (state.settingsOpen && state.settingsTab === "plans") loadPlanReport();
  try {
    const response = await window.pywebview.api.get_plan_settings();
    if (!response?.ok) throw new Error(response?.error || "Could not load plans.");
    settings.data = response.result;
  } catch (error) {
    settings.data = null;
    settings.error = error.message || "Could not load plans.";
  } finally {
    settings.loading = false;
    renderOpenPlanSettings();
    if (settings.showEnded) {
      settings.showEnded = false;
      const ended = document.getElementById("endedPlans");
      if (ended && state.settingsOpen && state.settingsTab === "plans") {
        ended.open = true;
        ended.querySelector("summary")?.focus({ preventScroll: true });
        ended.scrollIntoView({ block: "start" });
      }
    }
  }
}

const TRACKER_NOTE = "These changes only affect myBurnRate. They never change or cancel a vendor subscription.";
const BULK_ACTIONS = { end: "End tracking", exclude: "Exclude mistakes", restore: "Restore to totals" };
const planProvider = key => key === "custom" ? "Custom" : DIAG_SOURCE_DISPLAY_NAMES[key] || key;
const termPrice = t => planPrice({ amountUsd: Number(t.amount_usd), cadence: t.cadence });
const termLabel = t => `${t.name} · ${termPrice(t)} · ${planProvider(t.tool_key)}`;
const displayedTerm = p => p.terms.find(t => t.status === "active") || p.terms.find(t => t.status === "scheduled")
  || p.terms.filter(t => !p.end_date || t.start_date <= p.end_date).at(-1) || p.terms.at(-1);

function planNameSuggestion(term) {
  const tier = /^((?:codex|chatgpt) pro \$?)(\d+)(\s.*)?$/i.exec(term.name);
  const amount = Number(term.amount_usd);
  if (!tier || term.cadence !== "monthly" || !(amount > 0) || !Number.isInteger(amount) || Number(tier[2]) === amount) return "";
  return tier[1] + amount + (tier[3] || "");
}

function planNameHint(values) {
  const name = planNameSuggestion(values);
  return name ? `The amount in the name differs from the price. <button type="button" class="link-btn" id="usePlanName">Use ${esc(name)}</button>` : "";
}

function planField(label, name, control) {
  return `<div class="editor-field"><label class="editor-label" for="plan-${name}">${label}</label>${control}</div>`;
}

function planEditorHtml(editor, data, busy) {
  const { operation, values, preview, term, change, selected } = editor;
  const disable = busy ? "disabled" : "";
  const text = (label, name, attributes = "") => planField(label, name,
    `<input class="text-input" id="plan-${name}" name="${name}" value="${esc(values[name] ?? "")}" ${attributes} ${disable}>`);
  const select = (label, name, options, required = true) => planField(label, name,
    `<select class="text-input" id="plan-${name}" name="${name}" ${required ? "required" : ""} ${disable}>${options.map(([value, title]) =>
      `<option value="${esc(value)}" ${value === values[name] ? "selected" : ""}>${esc(title)}</option>`).join("")}</select>`);
  const bulk = operation === "bulk";
  const schedule = operation === "schedule";
  const title = bulk ? BULK_ACTIONS[change] : { add: "Add plan", schedule: "Change name or price", end: "End tracking", correct: "Correct a saved term" }[operation];
  let fields = "";
  let save = title;
  if (bulk) {
    fields += `<ul class="plan-review">${selected.map(p => `<li>#${Number(p.id)} · ${esc(termLabel(displayedTerm(p)))}<br>${esc(p.terms[0].start_date)}${p.end_date ? " through " + esc(p.end_date) : " onward"} · ${p.terms.length} ${p.terms.length === 1 ? "term" : "terms"}</li>`).join("")}</ul>`;
    const effect = change === "exclude" ? "Exclude only entries that never belonged in totals. This removes all their fees and keeps their history for review and restore."
      : change === "restore" ? "All original dates will count again, including any overlap with other plans."
      : "Fees count through the last active day. Earlier costs stay in your history.";
    fields += `<div class="editor-hint">${esc(effect)}</div>`;
    save = preview ? `Confirm for ${selected.length}` : "Preview changes";
  }
  if (preview) {
    if (bulk && change === "end") fields += `<b>Last active day · ${esc(values.end_date)}</b>`;
    if (!bulk) {
      const next = { ...values, tool_key: values.tool_key || term.tool_key };
      fields += `<div class="source-meta"><b>Was</b> · ${esc(termLabel(term))}<br>From ${esc(term.start_date)} through ${esc(editor.endShown || "ongoing")}</div>
        <div class="source-meta"><b>Will be</b> · ${esc(termLabel(next))}<br>From ${esc(values.start_date)} through ${esc(values.end_date || "ongoing")}</div>`;
      if (editor.endShown && !values.end_date && term === editor.plan.terms.at(-1)) fields += '<b>This reopens the plan.</b>';
      save = "Confirm correction";
    }
    const money = amount => planDollars(Number(amount));
    fields += `<div class="source-meta">${esc(preview.from)} to ${esc(preview.through)}<br>Accrued cost ${money(preview.before_usd)} → ${money(preview.after_usd)}</div>
      <div class="editor-hint">Preview covers only the calendar days shown.</div>`;
  } else {
    if (operation === "add" && data.presets?.length) {
      fields += select("Start with a preset (optional)", "preset", [["", "Enter my own"], ...data.presets.map(p =>
        [p.key, `${p.name} · ${p.amount_usd > 0 ? termPrice(p) : "enter price"}`])], false);
    }
    if (operation === "correct") {
      fields += '<div class="editor-hint">Fix an error for this date range, including past fees. For a new rate, use Change name or price.</div>';
      save = "Preview correction";
    }
    if (operation === "add" || operation === "correct" || (schedule && data.maintenance)) {
      fields += text("Plan name", "name", 'required maxlength="80"');
      if (operation === "add") fields += '<div class="editor-hint">Use distinct names for separate accounts, such as Pro (Work) and Pro (Personal). Check the price against your bill.</div>';
    }
    if (operation === "add" || operation === "correct") {
      const tools = data.tools.map(key => [key, planProvider(key)]);
      if (values.tool_key && !data.tools.includes(values.tool_key)) tools.unshift([values.tool_key, values.tool_key + " (saved)"]);
      fields += select("Match usage from", "tool_key", [["", "Choose a provider"], ...tools]);
    }
    if (!bulk && operation !== "end") {
      fields += text("Price per billing interval (USD)", "amount_usd", 'type="number" inputmode="decimal" required min="0" max="1000000" step="0.01"');
      fields += select("Billing interval", "cadence", data.cadences.map(key => [key, ({ monthly: "Monthly", quarterly: "Quarterly", annual: "Annual" })[key] || key]));
      if (!schedule || data.maintenance) fields += `<div class="editor-hint" role="status" id="planNameHint">${planNameHint(values)}</div>`;
    }
    if (schedule) {
      const last = [term.end_date, editor.plan.end_date].filter(Boolean).sort()[0];
      fields += text("Change starts on", "effective_date", `type="date" required min="${esc(editor.earliest)}" ${last ? 'max="' + esc(last) + '"' : ""}`);
      fields += `<div class="editor-hint">Earlier days keep ${esc(termLabel(term))}. To fix the first day of this term or a past date, use Correct.</div>`;
    } else if (operation === "end" || change === "end") {
      const targets = selected || [editor.plan];
      const first = targets.map(p => p.terms[0].start_date).sort().at(-1);
      const last = targets.map(p => p.end_date).filter(Boolean).sort()[0];
      fields += text("Last active day", "end_date", `type="date" required min="${esc(first)}" ${bulk && last ? 'max="' + esc(last) + '"' : ""}`);
      fields += '<div class="editor-hint">Choose today to move the plan to history now. Its cost accrues through the last active day.</div>';
    } else if (!bulk) {
      fields += text("First active day", "start_date", 'type="date" required');
      fields += text("Last active day (optional)", "end_date", 'type="date"');
    }
    if (editor.duplicate) {
      fields += `<div class="plan-caution" role="alert">Possible duplicate of #${Number(editor.duplicate)}. Both fees will count. Give separate profiles distinct names or cancel and review the existing plan.</div>`;
      save = "Save separate plan";
    }
  }
  return `<div class="wf-card plan-editor-card"><form class="plan-settings-row" id="planEditor" aria-labelledby="planEditorTitle">
    <div class="source-name" id="planEditorTitle">${esc(title)}${editor.name ? " · " + esc(editor.name) : ""}</div>
    ${fields}<div class="editor-hint">${TRACKER_NOTE}</div>
    <div class="editor-actions">
      <button class="btn-secondary" id="cancelPlanEditBtn" type="button" ${disable}>${preview ? "Back" : "Cancel"}</button>
      <button class="btn-primary" type="submit" ${disable}>${busy ? "Working…" : esc(save)}</button>
    </div></form></div>`;
}

function applyPlanPreset(key) {
  const { data, editor } = state.planSettings;
  if (editor?.operation !== "add") return;
  const preset = data.presets.find(p => p.key === key);
  rememberPlanDraft();
  Object.assign(editor.values, { preset: key, tool_key: preset?.tool_key || "", name: preset?.name || "",
    amount_usd: preset?.amount_usd || "", cadence: preset?.cadence || "monthly" });
  editor.duplicate = null;
  renderOpenPlanSettings();
}

function planSettingsBadges(data) {
  const report = planReport();
  const badges = new Map();
  if (!report || !planAccount(report) || usageScopeChanging || report.hubCached || report.plans?.pending) return badges;
  const terms = data.plans.flatMap(plan => plan.terms.filter(t => t.status === "active" && Number(t.amount_usd) > 0));
  const subs = Array.isArray(report.subscriptions) ? report.subscriptions.filter(s => s?.name)
    : terms.map(t => ({ name: t.name, toolKey: t.tool_key, amountUsd: Number(t.amount_usd), cadence: t.cadence }));
  const providers = getNormalizedProviders(report).filter(p => !p.organization);
  const sources = planSources(report, subs, providers);
  for (const term of terms) {
    // The settings and usage reads can straddle a price change. Never show
    // the old term's value against the new price while waiting for usage.
    const sub = subs.find(s => (s.termId == null || s.termId === term.id) && s.toolKey === term.tool_key && s.name === term.name &&
      Number(s.amountUsd) === Number(term.amount_usd) && s.cadence === term.cadence);
    const source = sub && sources.find(s => s.plans.includes(sub));
    if (source) badges.set(String(term.id), planBadge(source, sub));
  }
  return badges;
}

function refreshPlanBadges() {
  const { data, loading, editor } = state.planSettings;
  if (!data || loading || editor) return;
  // Keep the user's focus and expanded history intact on a background refresh.
  const badges = planSettingsBadges(data);
  for (const head of document.querySelectorAll("#sheetBody [data-plan-badge]")) {
    const html = badges.get(head.dataset.planBadge) || "";
    const old = head.querySelector(".plan-roi-badge");
    if ((old?.outerHTML || "") === html) continue;
    old?.remove();
    if (html) head.insertAdjacentHTML("beforeend", html);
  }
}

function planWarnings(plan, term) {
  const notes = [];
  if (plan.duplicate_ids?.length) notes.push("Possible duplicate of " + plan.duplicate_ids.map(id => "#" + Number(id)).join(", ") + ". Check overlapping dates before excluding either entry.");
  if (term.suggested_key) notes.push(`Name suggests ${planProvider(term.suggested_key)}. Check the saved provider.`);
  if (planNameSuggestion(term)) notes.push("The amount in the name differs from the monthly fee. Check the name and price.");
  return notes.length ? `<div class="plan-caution">${esc(notes.join(" "))}</div>` : "";
}

function planSettingsHtml() {
  const { data, loading, saving, editor, error } = state.planSettings;
  if (state.demo || !apiHas("get_plan_settings")) return '<div class="setting-note">Plan editing is unavailable here.</div>';
  const status = error ? `<div class="setting-note err" role="alert">${esc(error)}</div>` : "";
  if (loading) return '<div class="setting-note" role="status">Loading plans…</div>';
  if (!data) return `${status}<div class="settings-foot"><button class="btn-secondary" id="reloadPlansBtn" type="button">Reload plans</button></div>`;
  if (editor) return status + planEditorHtml(editor, data, saving);
  const rows = [], endedRows = [], excludedRows = [];
  const badges = planSettingsBadges(data);
  const flagged = data.plans.filter(p => p.duplicate_ids?.length).length;
  for (const plan of data.plans) {
    const term = displayedTerm(plan);
    const id = Number(plan.id);
    const action = (op, label, item = term) => `<button class="btn-secondary" type="button" data-plan-action="${op}" data-plan-id="${id}" data-term-id="${Number(item.id)}" aria-label="${label} · ${esc(item.name)} · ${esc(item.start_date)} · #${id}">${label}</button>`;
    const where = plan.excluded ? excludedRows : term.status === "ended" ? endedRows : rows;
    const lastDay = [term.end_date, plan.end_date].filter(Boolean).sort()[0];
    const link = term.usage_key && term.tool_key !== term.usage_key ? `${planProvider(term.tool_key)} → ${planProvider(term.usage_key)}` : planProvider(term.tool_key);
    const badgeAttr = term.status === "active" ? ` data-plan-badge="${Number(term.id)}"` : "";
    const canSchedule = term.status === "active" && (!term.end_date || term.end_date > data.today || term.start_date < data.today);
    const label = data.maintenance ? `<input id="pickPlan${id}" type="checkbox" name="pickPlan" value="${id}"><label for="pickPlan${id}" class="source-name">${sizedLogo(term.usage_key || term.tool_key, 23)}<span>${esc(term.name)} <small>#${id}</small></span></label>`
      : `<div class="source-name">${esc(term.name)}</div>`;
    where.push(`<div class="plan-settings-row" data-plan-row="${id}" data-duplicate="${!!plan.duplicate_ids?.length}">
      <div class="plan-settings-head"><div class="plan-picker">${label}</div><strong>${esc(termPrice(term))}</strong></div>
      <div class="plan-settings-facts"${badgeAttr}><span>${esc(link)}</span>${plan.imported ? '<span class="plan-origin">Imported</span>' : ""}${badges.get(String(term.id)) || ""}</div>
      <div class="source-meta"><span class="plan-state">${esc(term.status)}</span> · ${esc(term.start_date)}${lastDay ? " through " + esc(lastDay) : " onward"}</div>
      ${plan.excluded ? "" : planWarnings(plan, term)}
      <div class="editor-actions">${canSchedule ? action("schedule", data.maintenance ? "Change name or price" : "Change price") : ""}${where === rows ? action("end", "End tracking") : ""}${!plan.excluded && (planNameSuggestion(term) || term.suggested_key) ? action("correct", "Correct entry") : ""}</div>
      <details><summary>History${plan.excluded ? "" : " & corrections"}</summary>${plan.terms.map(item => {
        const end = [item.end_date, plan.end_date].filter(Boolean).sort()[0];
        const dates = end && item.start_date > end ? "Outside active dates · " + item.start_date : item.start_date + (end ? " through " + end : " onward");
        return `<div class="editor-actions"><span class="source-meta">${esc(termLabel(item))}<br>${esc(dates)}</span>${plan.excluded ? "" : action("correct", "Correct", item)}</div>`;
      }).join("")}</details>
    </div>`);
  }
  const selection = data.maintenance && data.plans.length ? `<div class="plan-selection">
    <div class="editor-actions"><span id="planCount" role="status">Select entries to edit together</span>
    ${flagged ? `<button type="button" class="link-btn" aria-pressed="false" id="filterDuplicates">Review overlaps (${flagged})</button>` : ""}</div>
    <div class="editor-actions" id="planActions" hidden>
      ${Object.entries(BULK_ACTIONS).map(([change, label]) => `<button type="button" class="btn-secondary" data-bulk="${change}">${label}</button>`).join("")}
      <button type="button" class="link-btn" id="clearPlanSelection">Clear</button>
    </div></div>` : "";
  return `${status}<div class="card-header plan-manager-title">
      <span class="card-title">${data.authority === "local" ? "Plans on this computer" : "Plans on your sync server"}</span>
      <button class="btn-secondary" id="addPlanBtn" type="button" data-plan-action="add">Add plan</button></div>
    <p class="setting-note plan-manager-help">${TRACKER_NOTE}${!data.maintenance && data.authority !== "local" ? " Update the sync server to edit several entries together or schedule name changes." : ""}</p>${selection}
    <div class="wf-card plan-records">${rows.join("") || '<div class="plan-settings-row source-meta">No active or scheduled plans.</div>'}</div>
    ${endedRows.length ? `<details class="wf-card plan-settings-row" id="endedPlans"><summary>Ended plans (${endedRows.length})</summary><p class="editor-hint">Fees through the last active day still count. Exclude an entry only if it was a mistake.</p>${endedRows.join("")}</details>` : ""}
    ${excludedRows.length ? `<details class="wf-card plan-settings-row" id="excludedPlans"><summary>Excluded from totals (${excludedRows.length})</summary>${excludedRows.join("")}</details>` : ""}
    <div class="settings-foot"><button class="btn-secondary" id="reloadPlansBtn" type="button">Reload plans</button></div>`;
}

function selectedPlans() {
  const ids = new Set(Array.from(document.querySelectorAll('#sheetBody [name="pickPlan"]:checked'), el => Number(el.value)));
  return state.planSettings.data.plans.filter(p => ids.has(p.id));
}

function updatePlanSelection(clear = false) {
  if (clear) document.querySelectorAll('#sheetBody [name="pickPlan"]:checked').forEach(el => { el.checked = false; });
  const selected = selectedPlans();
  const anyExcluded = selected.some(p => p.excluded);
  const mixed = anyExcluded && !selected.every(p => p.excluded);
  const count = selected.length;
  document.getElementById("planCount").textContent = mixed ? "Select excluded entries separately" : count > 100 ? "Select up to 100 at once"
    : count ? `${count} selected` : "Select entries to edit together";
  document.getElementById("planActions").hidden = !count;
  document.querySelectorAll("#planActions [data-bulk]").forEach(btn => {
    btn.hidden = mixed || count > 100 || (btn.dataset.bulk === "restore") !== anyExcluded ||
      (btn.dataset.bulk === "end" && selected.some(p => displayedTerm(p).status === "ended"));
  });
}

function filterPlanDuplicates(button) {
  const filter = button.getAttribute("aria-pressed") !== "true";
  updatePlanSelection(true);
  button.setAttribute("aria-pressed", String(filter));
  button.textContent = filter ? "Show all plans" : "Review overlaps";
  for (const row of document.querySelectorAll("#sheetBody [data-plan-row]")) row.hidden = filter && row.dataset.duplicate !== "true";
  for (const group of document.querySelectorAll("#endedPlans,#excludedPlans")) {
    group.hidden = filter && !group.querySelector('[data-duplicate="true"]');
    group.open = filter && !group.hidden;
  }
}

function editPlanSelection(change) {
  const settings = state.planSettings;
  const selected = selectedPlans();
  if (!selected.length || settings.saving || !settings.data.maintenance) return;
  settings.error = "";
  const first = selected.map(p => p.terms[0].start_date).sort().at(-1);
  settings.editor = { operation: "bulk", change, selected, authority: settings.data.authority,
    values: { end_date: first > settings.data.today ? first : settings.data.today } };
  renderOpenPlanSettings();
  document.querySelector('#planEditor input, #planEditor [type="submit"]')?.focus();
}

function editPlan(operation, planId, termId) {
  const settings = state.planSettings;
  if (!settings.data || settings.saving) return;
  const plan = settings.data.plans.find(item => item.id === planId);
  const term = plan?.terms.find(item => item.id === termId);
  if (operation !== "add" && !term) return;
  const today = settings.data.today;
  let effectiveDate = today;
  if (operation === "schedule" && term.start_date === today) {
    const [year, month, day] = today.split("-").map(Number);
    effectiveDate = new Date(Date.UTC(year, month - 1, day + 1)).toISOString().slice(0, 10);
  }
  // "End plan" keeps the last active day on the plan and leaves the last term's own date empty.
  const planEnd = operation === "correct" && term === plan.terms.at(-1) && plan.end_date >= term.start_date ? plan.end_date : "";
  const values = {
    name: term?.name || "", tool_key: term?.tool_key || (settings.data.maintenance ? "" : settings.data.tools[0]),
    amount_usd: term?.amount_usd || "", cadence: term?.cadence || "monthly",
    start_date: term?.start_date || today, effective_date: effectiveDate,
    end_date: operation === "end" ? (term.start_date > today ? term.start_date : today) : ([term?.end_date, planEnd].filter(Boolean).sort()[0] || ""),
  };
  settings.error = "";
  settings.editor = { operation, values, plan, term, name: term?.name, authority: settings.data.authority, endShown: values.end_date, earliest: effectiveDate };
  renderOpenPlanSettings();
  document.getElementById("planEditor").querySelector("input")?.focus();
}

function cancelPlanEdit() {
  const settings = state.planSettings;
  if (!settings.editor || settings.saving) return;
  if (settings.editor.preview) settings.editor.preview = null;
  else settings.editor = null;
  settings.error = "";
  renderOpenPlanSettings();
  (document.querySelector('#planEditor input, #planEditor [type="submit"]') || document.getElementById("addPlanBtn"))?.focus();
}

// A committed edit invalidates the preceding comparison even if both
// follow-up reads fail. Only a fresh usage report can restore the amounts.
function markPlanReportPending() {
  const subscriptions = [];
  planBook.request++;
  planBook.loading = "";
  if (planBook.report) Object.assign(planBook, { at: 0, report: { ...planBook.report, subscriptions, plans: { pending: true } } });
  if (!state.report || state.machine !== "all" ||
      ["local-fallback", "unavailable"].includes(state.report.scope)) {
    renderPlans();
    return;
  }
  if (state.h9Summary) state.h9Summary = { ...state.h9Summary, subscriptions };
  state.report = { ...state.report, subscriptions, plans: { pending: true } };
  document.getElementById("metricPlans").textContent = "—";
  document.getElementById("metricPlansNote").textContent = "refresh needed";
  renderPlans();
}

async function submitPlanEdit(form) {
  const settings = state.planSettings;
  const editor = settings.editor;
  if (!editor || settings.saving) return;
  const { operation, values, plan, term, preview, authority } = editor;
  Object.assign(values, Object.fromEntries(new FormData(form)));
  const { name, tool_key, amount_usd, cadence, start_date, end_date, effective_date } = values;
  const body = { operation };
  if (plan) Object.assign(body, { plan_id: plan.id, expected_version: plan.version });
  if (operation === "bulk") {
    body.change = editor.change;
    body.targets = editor.selected.map(p => ({ plan_id: p.id, expected_version: p.version }));
    if (editor.change === "end") body.end_date = end_date;
  }
  else if (operation === "schedule") {
    Object.assign(body, { effective_date, values: { amount_usd, cadence } });
    if (settings.data.maintenance) {
      body.values.name = name;
      body.term_id = term.id;
    }
  }
  else if (operation === "end") body.end_date = end_date;
  else body.values = { name, tool_key, amount_usd, cadence, start_date, end_date: end_date || null };
  if (operation === "correct" || operation === "bulk") {
    if (operation === "correct") body.term_id = term.id;
    body.preview = !preview;
    if (preview) Object.assign(body, { confirmed: true, preview_token: preview.preview_token });
  }
  const fingerprint = JSON.stringify(body);
  if (operation === "add" && editor.reviewed !== fingerprint) {
    const label = n => n.trim().replace(/\s+/g, " ").toLowerCase();
    const duplicate = settings.data.plans.find(p => !p.excluded && (!p.end_date || p.end_date >= start_date) &&
      p.terms.some(t => label(t.name) === label(name) && (planSourceKey(t.usage_key || t.tool_key) === planSourceKey(tool_key) ||
        t.tool_key === "custom" || tool_key === "custom") && t.cadence === cadence && Number(t.amount_usd) === Number(amount_usd) &&
        (!t.end_date || t.end_date >= start_date) && (!end_date || t.start_date <= end_date)));
    if (duplicate) {
      editor.duplicate = duplicate.id;
      editor.reviewed = fingerprint;
      renderOpenPlanSettings();
      document.querySelector("#planEditor [name=name]")?.focus();
      return;
    }
  }
  if (editor.request?.fingerprint !== fingerprint) {
    editor.request = { fingerprint, id: "desktop-plan-" + crypto.getRandomValues(new Uint32Array(4)).join("-") };
  }
  body.request_id = editor.request.id;
  settings.error = "";
  settings.saving = true;
  renderOpenPlanSettings();
  let saved = false;
  try {
    const response = await window.pywebview.api.change_plan(authority, body);
    if (!response?.ok) throw new Error(response?.error || "Could not save the plan.");
    // A date the form showed and the user emptied reopens the plan. A server that keeps an ended
    // plan ended on an empty date offers that as its own preview; an older server reopens anyway.
    if (body.preview) editor.preview = (editor.endShown && !end_date && response.result.reopen) || response.result;
    else { settings.editor = null; saved = true; }
  } catch (error) {
    settings.error = error.message || "Could not save the plan.";
  } finally {
    settings.saving = false;
    renderOpenPlanSettings();
  }
  if (saved) {
    showToast(operation === "bulk" ? `${body.targets.length} tracker entries updated` : operation === "end" ? "Last active day saved" : "Plan saved");
    clearClientViewCaches();
    markPlanReportPending();
    if (editor.selected) editor.selected.forEach(p => invalidatePlanSuggestion(displayedTerm(p).usage_key));
    else invalidatePlanSuggestion(tool_key);
    checkSuggestedPlan(true);
    loadUsage(false);
    loadPlanReport(true);
    await loadPlanSettings();
    if (settings.data && state.report?.plans?.pending) {
      const subscriptions = settings.data.plans.flatMap(plan => plan.terms
        .filter(item => item.status === "active")
        .map(item => ({ toolKey: item.tool_key, name: item.name, amountUsd: Number(item.amount_usd) || null, cadence: item.cadence })));
      // Only fill the pending main view. The independent Plans period may
      // already have refreshed, or still have a fresh request in flight.
      state.report = { ...state.report, subscriptions };
      if (state.h9Summary) state.h9Summary = { ...state.h9Summary, subscriptions };
      if (planBook.report?.plans?.pending) planBook.report = { ...planBook.report, subscriptions };
      renderPlans();
    }
    if (state.settingsOpen && state.settingsTab === "plans") document.getElementById("addPlanBtn")?.focus();
  } else if (editor.preview && body.preview) {
    document.querySelector('#planEditor button[type="submit"]')?.focus();
  }
}

function paintSettingsBody() {
  const body = document.getElementById("sheetBody");
  const tab = state.settingsTab;

  if (tab === "plans") {
    body.innerHTML = planSettingsHtml();
    return;
  }

  if (tab === "sources") {
    const conns = state.settingsData.connections || [];
    const totalProfiles = conns.reduce((sum, c) => {
      const profs = connectionProfiles(c);
      return sum + profs.filter(p => p.state !== "not_found").length;
    }, 0);
    const hdrSub = `${conns.length} ${conns.length === 1 ? "provider" : "providers"} &middot; ${totalProfiles} ${totalProfiles === 1 ? "profile" : "profiles"}`;
    body.innerHTML = `
      <div class="wf-card">
        <div class="card-header">
          <span class="card-title">Usage &amp; balance sources</span>
          <span class="card-subtitle">${hdrSub}</span>
        </div>
        <div id="sourceGroups">
          ${conns.map(c => renderConnectionGroup(c)).join("")}
        </div>
        <p id="sourceEmpty" hidden>No matching providers. Try a different name.</p>
      </div>
      ${apiHas("get_setup_scan") ? h11SourcesScanCardHtml() : ""}
      ${directoryCardHtml()}
    `;
    return;
  }

  if (tab === "computers") {
    /* <!-- H5 --> */
    const acctInfo = !state.demo ? h5AccountContextData() : null;
    body.innerHTML = `
      ${!state.demo ? `
        <div class="wf-card h5-acct-card" id="h5AccountCard">
          ${h5HubAccountHtml("settings")}
        </div>
      ` : `
        <div class="wf-card">
          <div class="card-header">
            <span class="card-title">Computers</span>
            <span class="card-subtitle">${(state.settingsData.machines || []).length} in view</span>
          </div>
          <div style="padding:0 12px 6px">${h5MachinesListHtml(state.settingsData.machines || [], "", false)}</div>
        </div>
      `}
      ${!state.demo && acctInfo && acctInfo.signedIn && apiHas("trigger_sync") ? `<div id="h11SyncSlot">${h11SyncCardHtml()}</div>` : ""}
    `;
    h5SyncSegThumbs(body, false);
    /* <!-- /H5 --> */
    return;
  }

  const presets = [
    [0.25, "25%"],
    [0.38, "38%"],
    [0.55, "55%"],
    [0.70, "70%"]
  ];
  const themes = [["system", "System"], ["light", "Light"], ["dark", "Dark"]];
  const pref = state.theme;
  const showTray = state.trayAvailable && apiHas("set_close_to_tray");
  const showAlerts = apiHas("set_low_quota_alerts");
  const showQuit = state.trayAvailable && apiHas("quit_app");
  const showUpdates = !!(state.update || state.version || apiHas("check_for_update"));

  body.innerHTML = `
    <div class="wf-card" id="generalSettingsCard">
      <div class="toggle-row wrap">
        <div>
          <div class="source-name" id="themeLabel">Theme</div>
          <div class="source-meta">System follows your Windows setting</div>
        </div>
        <div class="opacity-pills" role="radiogroup" aria-labelledby="themeLabel">
          ${themes.map(([val, lbl]) => `
            <button class="btn-secondary ${pref === val ? "active" : ""}" id="theme_${val}" type="button" role="radio" aria-checked="${pref === val}" tabindex="${pref === val ? 0 : -1}" data-theme-pref="${esc(val)}">${lbl}</button>
          `).join("")}
        </div>
      </div>
      ${(() => { const gv = glassSwitchView(); return switchRow("sw_glass", "Glass window", gv.desc, gv.on, "toggleGlassWindow", gv.disabled); })()}
      ${switchRow("sw_topmost", "Keep window on top", "Pin myBurnRate above your editor and terminal windows", state.topmost, "toggleTopmost")}
      ${switchRow("sw_autofade", "Transparent when not hovered", autoFadeDesc(), state.autoFade, "toggleAutoFade")}
      <div class="cloud-drawer ${state.autoFade ? "open" : ""}" id="idleOpacityDrawer">
        <div class="cloud-drawer-inner">
          <div class="opacity-presets">
            <span class="source-meta" id="idleOpacityLabel">Idle opacity</span>
            <div class="opacity-pills" role="group" aria-labelledby="idleOpacityLabel">
              ${presets.map(([val, lbl]) => `
                <button class="btn-secondary ${Math.abs(state.idleOpacity - val) < 0.05 ? "active" : ""}" id="opacity_${Math.round(val * 100)}" type="button" aria-pressed="${Math.abs(state.idleOpacity - val) < 0.05}" data-idle-opacity="${Number(val)}">${lbl}</button>
              `).join("")}
            </div>
          </div>
        </div>
      </div>
      ${showTray ? switchRow("sw_tray", "Keep running in the tray when closed", "Closing the window keeps myBurnRate running instead of quitting", state.closeToTray, "toggleCloseToTray") : ""}
      ${showTray && apiHas("set_close_to_tab") ? `
        <div class="cloud-drawer ${state.closeToTray ? "open" : ""}" id="closeToTabDrawer">
          <div class="cloud-drawer-inner">
            ${switchRow("sw_close_to_tab", "Keep desktop pill visible when closed", "Closing the taskbar icon shrinks myBurnRate to the floating desktop pill", state.closeToTab, "toggleCloseToTab")}
          </div>
        </div>
      ` : ""}
      ${apiHas("set_hide_from_taskbar") ? switchRow("sw_hide_taskbar", "Hide full window from Windows taskbar", "Keep myBurnRate on your desktop without a taskbar icon", state.hideFromTaskbar, "toggleHideFromTaskbar") : ""}
      ${showAlerts ? switchRow("sw_alerts", "Low-quota notifications", "Warn when a plan or balance is about to run out", h11NotificationView().master, "toggleLowQuotaAlerts") : ""}
      ${showAlerts ? `<div id="alertSyncWarning" ${state.notifications.servicePending ? "" : "hidden"}><div class="h11-card-block">
        <div class="h11-status-line err" role="alert">The notification service may have different settings. Retry to apply this switch to both plan alerts.</div>
        <button type="button" id="retryAlertSync" class="btn-secondary" onclick="retryAlertSyncSave()">Retry sync</button>
      </div></div>` : ""}
      ${apiHas("set_pill_limit") ? `
        <div class="toggle-row wrap">
          <div>
            <div class="source-name" id="pillLimitLabel">Floating pill limit</div>
            <div class="source-meta">Choose which usage limit shows in the corner pill</div>
          </div>
          ${buildCpSelectHtml({
            id: "pillLimitSelect",
            labelledBy: "pillLimitLabel",
            inline: true,
            value: state.pillLimit || "",
            onSelectAction: "pillLimit",
            options: pillLimitOptionsData(),
          })}
        </div>
      ` : ""}
      ${(apiHas("set_quick_peek_hotkey") || apiHas("hotkey_state")) ? `<div id="quickPeekHotkeySlot" data-hk-sig="${esc(quickPeekHotkeySig())}">${quickPeekHotkeyRowHtml()}</div>` : ""}
      ${state.providerOrder.length ? `
        <div class="toggle-row">
          <div>
            <div class="source-name">Custom provider order</div>
            <div class="source-meta">Providers are sorted in your custom drag-and-drop order</div>
          </div>
          <button class="btn-secondary" id="resetOrderBtn" type="button" onclick="resetProviderOrder()">Reset</button>
        </div>
      ` : ""}
      ${showUpdates ? `<div id="generalUpdatesSlot">${updatesHtml()}</div>` : ""}
      ${showQuit ? `
        <div class="toggle-row">
          <div>
            <div class="source-name">Quit myBurnRate</div>
            <div class="source-meta">Close the window and the tray icon. Usage and alerts keep running in the background.</div>
          </div>
          <button class="btn-danger-quiet" id="quitBtn" type="button" onclick="quitApp()">Quit</button>
        </div>
      ` : ""}
    </div>
    <div class="wf-card" id="generalTrayNote" style="padding:7px 12px;font-size:12px;color:var(--ink-secondary);line-height:1.4">
      ${state.trayAvailable && state.closeToTray
        ? (state.closeToTab
          ? "Closing this window removes the taskbar icon, keeps myBurnRate in the tray, and leaves the floating pill on your desktop. Use Quit to exit."
          : "Closing this window keeps myBurnRate in the tray. Background collection and live quota polling continue automatically; use Quit to exit.")
        : "Background collection and live quota polling continue automatically when you close this window."}
    </div>
    ${apiHas("get_notification_settings") ? `<div id="h11NotificationsSlot">${h11NotificationsCardHtml()}</div>` : ""}
    ${(apiHas("get_diagnostics_report") || apiHas("run_diagnostics_health") || apiHas("run_diagnostics_repair") || apiHas("export_support_bundle")) ? `<div id="h11DiagnosticsSlot">${h11DiagnosticsCardHtml()}</div>` : ""}
  `;
}

function patchGeneralSettingsInPlace() {
  if (!state.settingsOpen || state.settingsTab !== "general") return false;
  const card = document.getElementById("generalSettingsCard");
  if (!card) return false;

  const setSw = (id, on) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.toggle("on", !!on);
    el.setAttribute("aria-checked", on ? "true" : "false");
  };

  ["system", "light", "dark"].forEach(val => {
    const btn = document.getElementById(`theme_${val}`);
    if (!btn) return;
    const on = state.theme === val;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-checked", String(on));
    btn.tabIndex = on ? 0 : -1;
  });

  syncGlassSwitch();
  setSw("sw_topmost", state.topmost);
  setSw("sw_autofade", state.autoFade);
  setSw("sw_tray", state.closeToTray);
  setSw("sw_close_to_tab", state.closeToTab);
  setSw("sw_hide_taskbar", state.hideFromTaskbar);
  setSw("sw_alerts", h11NotificationView().master);
  const warning = document.getElementById("alertSyncWarning");
  if (warning) {
    const retry = document.getElementById("retryAlertSync");
    if (!state.notifications.servicePending && document.activeElement === retry) document.getElementById("sw_alerts")?.focus({ preventScroll: true });
    warning.hidden = !state.notifications.servicePending;
    retry.setAttribute("aria-disabled", String(state.notifications.pending.length > 0));
  }

  const opDrawer = document.getElementById("idleOpacityDrawer");
  if (opDrawer) opDrawer.classList.toggle("open", !!state.autoFade);
  card.querySelectorAll("button[data-idle-opacity]").forEach(btn => {
    const val = Number(btn.dataset.idleOpacity);
    const on = Math.abs(state.idleOpacity - val) < 0.05;
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-pressed", String(on));
  });

  const tabDrawer = document.getElementById("closeToTabDrawer");
  if (tabDrawer) tabDrawer.classList.toggle("open", !!state.closeToTray);

  const note = document.getElementById("generalTrayNote");
  if (note) {
    note.textContent = state.trayAvailable && state.closeToTray
      ? (state.closeToTab
        ? "Closing this window removes the taskbar icon, keeps myBurnRate in the tray, and leaves the floating pill on your desktop. Use Quit to exit."
        : "Closing this window keeps myBurnRate in the tray. Background collection and live quota polling continue automatically; use Quit to exit.")
      : "Background collection and live quota polling continue automatically when you close this window.";
  }

  const hkSlot = document.getElementById("quickPeekHotkeySlot");
  if (hkSlot) {
    const nextSig = quickPeekHotkeySig();
    if (hkSlot.dataset.hkSig !== nextSig) {
      const active = document.activeElement;
      const wasFocused = !!(active && hkSlot.contains(active));
      hkSlot.innerHTML = quickPeekHotkeyRowHtml();
      hkSlot.dataset.hkSig = nextSig;
      if (wasFocused) {
        const combo = document.getElementById("quickPeekHotkeySelect");
        if (combo && !combo.disabled) combo.focus({ preventScroll: true });
      }
    }
  }

  const updSlot = document.getElementById("generalUpdatesSlot");
  if (updSlot) updSlot.innerHTML = updatesHtml();
  return true;
}

function profileEditorKey(source, profileKey) {
  return !profileKey || profileKey === "default" ? String(source) : `${source}__${profileKey}`;
}

function connectionProfiles(c) {
  if (Array.isArray(c.profiles) && c.profiles.length) return c.profiles;
  return [{
    key: "default",
    name: c.name || "Default",
    location: c.location || "",
    origin: "default",
    state: String(c.state || "not_found"),
    revision: Number(c.revision || 0),
    plan: null,
    sharesLimitsWith: null
  }];
}

function profileBadgeClass(st) {
  if (["receiving", "receiving_usage", "connected", "active", "ready"].includes(st)) return "ok";
  if (st === "added") return "accent";
  if (st === "error" || st === "needs_attention") return "warn";
  return "";
}

function profileBadgeLabel(st) {
  return String(st || "unknown").replace(/_/g, " ");
}

function suggestProfileNameFromFolder(folder) {
  const raw = String(folder || "").replace(/[\\/]+$/, "");
  const base = raw.split(/[\\/]/).pop() || "";
  const trimmed = base.replace(/^\.+/, "");
  if (!trimmed) return "";
  const dash = trimmed.indexOf("-");
  const token = dash >= 0 ? trimmed.slice(dash + 1) : trimmed;
  if (!token) return trimmed;
  if (/^\d+$/.test(token)) return "Profile " + token;
  return token.charAt(0).toUpperCase() + token.slice(1);
}

function renderApiConnectionRow(c) {
  const st = String(c.state || "unknown");
  const ok = profileBadgeClass(st) === "ok";
  const needsAttn = st === "needs_attention" || st === "error";
  const badgeCls = ok ? "ok" : (needsAttn ? "warn" : "");
  const label = st.replace(/_/g, " ");
  const editing = state.editingSource === c.source;
  const actionLabel = editing ? "Cancel" : (needsAttn ? "Update API key" : "Configure");
  return `
    <div>
      <div class="source-row">
        ${logoHtml(c.source, "source-logo")}
        <div class="source-info">
          <div class="source-name">${esc(c.name)}</div>
          <div class="source-meta">${esc(c.detail || c.location || c.capabilityNote || onboardingApiMeta(c.source))}</div>
        </div>
        <span class="state-badge ${badgeCls}">${esc(label)}</span>
        ${!state.demo && c.kind !== "external" ? `
          <button class="${needsAttn && !editing ? "btn-primary" : "btn-secondary"}" id="cfg_${esc(c.source)}" type="button"
            aria-expanded="${editing}" aria-label="${editing ? "Cancel editing" : actionLabel} ${esc(c.name)}"
            data-source="${esc(c.source)}" data-profile="default"
            onclick="toggleSourceEdit(this.dataset.source, this.dataset.profile)">
            ${actionLabel}
          </button>
        ` : ""}
      </div>
      ${editing ? `
        <form class="inline-editor" autocomplete="off" novalidate
          data-source="${esc(c.source)}" data-kind="${esc(c.kind || "")}" data-revision="${Number(c.revision || 0)}" data-profile="default" data-editor="${esc(c.source)}"
          onsubmit="event.preventDefault();window.saveSource(this.dataset.source, this.dataset.kind, Number(this.dataset.revision), this.dataset.profile, this.dataset.editor)">
          <input class="text-input" id="srcInput_${esc(c.source)}"
            type="password" autocomplete="new-password" spellcheck="false"
            placeholder="${esc(c.credentialHelp || "Paste API or management key")}"
            value=""/>
          <div class="editor-actions">
            <div style="display:flex;gap:5px">
              ${ok ? `<button class="btn-danger-quiet" type="button" data-source="${esc(c.source)}" data-revision="${Number(c.revision || 0)}" data-profile="default" onclick="disconnectSource(this.dataset.source, Number(this.dataset.revision), this.dataset.profile)">Disconnect</button>` : ""}
            </div>
            <button class="btn-primary" type="submit">Test &amp; connect</button>
          </div>
        </form>
      ` : ""}
    </div>
  `;
}

function renderProfileEditor(c, p, isSub) {
  const edKey = profileEditorKey(c.source, p.key);
  const rev = Number(p.revision || 0);
  const canRemove = p.key === "default" ? p.state !== "disabled" : p.state !== "not_found";
  const removeLabel = p.key === "default" ? "Stop tracking" : "Remove";
  return `
    <div class="inline-editor ${isSub ? "sub" : ""}">
      <form autocomplete="off" novalidate
        data-source="${esc(c.source)}" data-kind="${esc(c.kind || "")}" data-revision="${rev}" data-profile="${esc(p.key)}" data-editor="${esc(edKey)}"
        onsubmit="event.preventDefault();window.saveSource(this.dataset.source, this.dataset.kind, Number(this.dataset.revision), this.dataset.profile, this.dataset.editor)">
        <div class="editor-field">
          <label class="editor-label" for="srcInput_${esc(edKey)}">Folder or DB path</label>
          <div class="editor-inline-row">
            <input class="text-input" id="srcInput_${esc(edKey)}"
              type="text" autocomplete="off" spellcheck="false"
              placeholder="Path to usage folder or DB"
              value="${esc(p.location || "")}"/>
            <button class="btn-secondary" type="button" data-editor="${esc(edKey)}" data-kind="${esc(c.kind || "")}" onclick="browseForSource(this.dataset.editor, this.dataset.kind)">Browse&#8230;</button>
          </div>
        </div>
        <div class="editor-actions" style="margin-top:6px">
          <div>
            ${canRemove ? `<button class="btn-danger-quiet" type="button" data-source="${esc(c.source)}" data-profile="${esc(p.key)}" data-revision="${rev}" onclick="removeProfile(this.dataset.source, this.dataset.profile, Number(this.dataset.revision))">${removeLabel}</button>` : ""}
          </div>
          <button class="btn-primary" type="submit">Check and use this folder</button>
        </div>
      </form>
      ${p.state !== "not_found" ? `
        <form autocomplete="off" novalidate
          data-source="${esc(c.source)}" data-profile="${esc(p.key)}" data-revision="${rev}" data-editor="${esc(edKey)}"
          onsubmit="event.preventDefault();window.renameProfile(this.dataset.source, this.dataset.profile, Number(this.dataset.revision), this.dataset.editor)">
          <div class="editor-field">
            <label class="editor-label" for="profName_${esc(edKey)}">Profile name</label>
            <div class="editor-inline-row">
              <input class="text-input" id="profName_${esc(edKey)}"
                type="text" maxlength="40" autocomplete="off" spellcheck="false"
                placeholder="Profile name" value="${esc(p.name || "")}"/>
              <button class="btn-secondary" type="submit">Rename</button>
            </div>
          </div>
        </form>
      ` : ""}
    </div>
  `;
}

function renderProfileRow(c, p, profileByKey, isSub) {
  const edKey = profileEditorKey(c.source, p.key);
  const editing = state.editingSource === edKey;
  const st = String(p.state || "unknown");
  const isMissing = st === "not_found";
  const badgeCls = profileBadgeClass(st);
  const badgeText = profileBadgeLabel(st);
  const canConfigure = !state.demo && c.kind !== "external" && st !== "externally_managed";
  const metaParts = [];
  if (isMissing) {
    metaParts.push("Not found on this PC");
  } else {
    if (p.location) metaParts.push(p.location);
    if (p.plan) metaParts.push(p.plan);
    if (p.sharesLimitsWith) {
      const target = profileByKey.get(p.sharesLimitsWith);
      metaParts.push("Shares limits with " + (target ? target.name : p.sharesLimitsWith));
    }
    if (st === "externally_managed") metaParts.push("Set up outside myBurnRate");
  }
  const metaText = metaParts.join(" · ") || c.detail || "Reads this tool's local files";
  const titleText = isSub ? (p.name || p.key) : c.name;
  const subNameTag = !isSub && p.name && p.name !== "Default" && p.name !== c.name ? ` · ${p.name}` : "";
  const btnText = editing ? "Cancel" : (isMissing && !isSub ? "Choose folder" : "Configure");
  return `
    <div>
      <div class="source-row ${isSub ? "sub" : ""} ${isMissing ? "is-missing" : ""}">
        ${logoHtml(c.source, "source-logo")}
        <div class="source-info">
          <div class="source-name">${esc(titleText)}</div>
          <div class="source-meta">${esc(metaText + subNameTag)}</div>
        </div>
        <span class="state-badge ${badgeCls}">${esc(badgeText)}</span>
        ${canConfigure ? `
          <button class="btn-secondary" id="cfg_${esc(edKey)}" type="button"
            aria-expanded="${editing}" aria-label="${btnText} · ${esc(titleText)}"
            data-source="${esc(c.source)}" data-profile="${esc(p.key)}"
            onclick="toggleSourceEdit(this.dataset.source, this.dataset.profile)">
            ${btnText}
          </button>
        ` : ""}
      </div>
      ${editing && canConfigure ? renderProfileEditor(c, p, isSub) : ""}
    </div>
  `;
}

function renderDetectedRow(c, d, profileByKey) {
  const sameKey = d.sameAccountAs;
  if (sameKey) {
    const matched = profileByKey.get(sameKey);
    const sameName = matched ? matched.name : sameKey;
    const metaParts = ["Same account as " + sameName];
    if (d.plan) metaParts.push(d.plan);
    return `
      <div class="source-row sub">
        ${logoHtml(c.source, "source-logo")}
        <div class="source-info">
          <div class="source-name">${esc(d.folder)}</div>
          <div class="source-meta">${esc(metaParts.join(" · "))}</div>
        </div>
        <span class="state-badge">same account</span>
        ${!state.demo ? `
          <div class="source-actions">
            <button class="btn-secondary" type="button"
              data-source="${esc(c.source)}" data-candidate="${esc(d.candidateId)}"
              onclick="dismissCandidate(this.dataset.source, this.dataset.candidate)">Dismiss</button>
          </div>
        ` : ""}
      </div>
    `;
  }
  const metaParts = ["Detected"];
  if (d.plan) metaParts.push(d.plan);
  return `
    <div class="source-row sub">
      ${logoHtml(c.source, "source-logo")}
      <div class="source-info">
        <div class="source-name">${esc(d.folder)}</div>
        <div class="source-meta">${esc(metaParts.join(" · "))}</div>
      </div>
      <span class="state-badge new">detected</span>
      ${!state.demo ? `
        <div class="source-actions">
          <button class="btn-primary" type="button"
            data-source="${esc(c.source)}" data-candidate="${esc(d.candidateId)}"
            onclick="openAddProfile(this.dataset.source, this.dataset.candidate)">Add</button>
          <button class="btn-secondary" type="button"
            data-source="${esc(c.source)}" data-candidate="${esc(d.candidateId)}"
            onclick="dismissCandidate(this.dataset.source, this.dataset.candidate)">Dismiss</button>
        </div>
      ` : ""}
    </div>
  `;
}

function renderAddProfileEditor(c, detected) {
  const eligible = detected.filter(d => !d.sameAccountAs);
  const draft = state.addDraft || { choice: "__custom__", location: "", name: "", nameTouched: false, busy: false };
  return `
    <form class="add-profile-panel" autocomplete="off" novalidate
      data-source="${esc(c.source)}"
      onsubmit="event.preventDefault();window.submitAddProfile(this.dataset.source)">
      <div class="add-profile-head">
        <span class="add-profile-title">Add a ${esc(c.name)} profile</span>
        <button class="btn-ghost" type="button" onclick="cancelAddProfile()">Cancel</button>
      </div>
      ${eligible.length ? `<div class="editor-hint">Found on this PC and not added yet:</div>` : ""}
      ${eligible.map(d => {
        const checked = draft.choice === d.candidateId;
        return `
          <label class="add-option ${checked ? "sel" : ""}">
            <input type="radio" name="addChoice_${esc(c.source)}" value="${esc(d.candidateId)}" ${checked ? "checked" : ""}
              onchange="selectAddChoice(this.value)"/>
            <div class="source-info">
              <div class="source-name">${esc(d.folder)}</div>
              <div class="source-meta">${esc(["Detected", d.plan].filter(Boolean).join(" · "))}</div>
            </div>
          </label>
        `;
      }).join("")}
      <label class="add-option ${draft.choice === "__custom__" ? "sel" : ""}">
        <input type="radio" name="addChoice_${esc(c.source)}" value="__custom__" ${draft.choice === "__custom__" ? "checked" : ""}
          onchange="selectAddChoice('__custom__')"/>
        <div class="source-info">
          <div class="source-name">Another folder&#8230;</div>
          <div class="source-meta">Choose a profile directory on this PC</div>
        </div>
      </label>
      ${draft.choice === "__custom__" ? `
        <div class="editor-field">
          <label class="editor-label" for="addPath_${esc(c.source)}">Folder or DB path</label>
          <div class="editor-inline-row">
            <input class="text-input" id="addPath_${esc(c.source)}" type="text" autocomplete="off" spellcheck="false"
              placeholder="Path to profile folder or DB"
              value="${esc(draft.location || "")}"
              oninput="if(state.addDraft)state.addDraft.location=this.value"/>
            <button class="btn-secondary" type="button" data-source="${esc(c.source)}" data-kind="${esc(c.kind || "")}"
              onclick="browseForNewProfile(this.dataset.source, this.dataset.kind)">Browse&#8230;</button>
          </div>
        </div>
      ` : ""}
      <div class="editor-field">
        <label class="editor-label" for="addName_${esc(c.source)}">Profile name</label>
        <input class="text-input" id="addName_${esc(c.source)}" type="text" maxlength="40" autocomplete="off" spellcheck="false"
          placeholder="e.g. Work or Personal"
          value="${esc(draft.name || "")}"
          oninput="if(state.addDraft){state.addDraft.name=this.value;state.addDraft.nameTouched=true;}"/>
      </div>
      <div class="editor-hint">Usage from this profile is tracked separately. Duplicate accounts are skipped automatically.</div>
      <div class="editor-actions">
        <button class="btn-secondary" type="button" onclick="cancelAddProfile()">Cancel</button>
        <button class="btn-primary" id="addSubmitBtn_${esc(c.source)}" type="submit" ${draft.busy ? "disabled" : ""}>
          ${draft.busy ? "Adding&#8230;" : "Test &amp; add"}
        </button>
      </div>
    </form>
  `;
}

function renderConnectionGroup(c) {
  if (c.kind === "api") return renderApiConnectionRow(c);
  const profiles = connectionProfiles(c);
  const detected = Array.isArray(c.detected) ? c.detected : [];
  const supportsProfiles = !!c.supportsProfiles;
  const profileByKey = new Map(profiles.map(p => [p.key, p]));
  const grouped = profiles.length > 1 || detected.length > 0;
  const adding = supportsProfiles && !state.demo && c.kind !== "external" && state.addingProvider === c.source;

  let html = "";
  if (grouped) {
    const addedCount = profiles.filter(p => p.state !== "not_found").length;
    const eligibleCount = detected.filter(d => !d.sameAccountAs).length;
    const metaParts = [`${addedCount} ${addedCount === 1 ? "profile" : "profiles"}`];
    if (eligibleCount > 0) metaParts.push(`${eligibleCount} found, not added`);
    else if (detected.length > 0) metaParts.push(`${detected.length} detected`);
    html += `
      <div class="source-row">
        ${logoHtml(c.source, "source-logo")}
        <div class="source-info">
          <div class="source-name">${esc(c.name)}</div>
          <div class="source-meta">${esc(metaParts.join(" · "))}</div>
        </div>
      </div>
    `;
    html += profiles.map(p => renderProfileRow(c, p, profileByKey, true)).join("");
    html += detected.map(d => renderDetectedRow(c, d, profileByKey)).join("");
  } else {
    html += renderProfileRow(c, profiles[0], profileByKey, false);
  }

  if (supportsProfiles && !state.demo && c.kind !== "external") {
    if (adding) {
      html += renderAddProfileEditor(c, detected);
    } else {
      const btnText = profiles.length > 1 ? "+ Add another profile" : "+ Add profile";
      html += `
        <div class="source-add-line">
          <button class="btn-ghost" id="addProfBtn_${esc(c.source)}" type="button" data-source="${esc(c.source)}"
            onclick="openAddProfile(this.dataset.source)">${btnText}</button>
        </div>
      `;
    }
  }
  return `<div>${html}</div>`;
}

window.toggleSourceEdit = function(source, profileKey = "default") {
  const edKey = profileEditorKey(source, profileKey);
  if (state.editingSource === edKey) {
    state.editingSource = null;
    state.editingProfile = null;
  } else {
    state.editingSource = edKey;
    state.editingProfile = { source, profile: profileKey || "default" };
    state.addingProvider = null;
    state.addDraft = null;
  }
  renderSettingsBody();
  if (state.editingSource) {
    const field = document.getElementById("srcInput_" + edKey);
    field?.focus({ preventScroll: true });
    field?.scrollIntoView({ block: "nearest" });
  }
};

window.openUpdateApiKey = async function(sourceKey) {
  const src = String(sourceKey || "").trim();
  if (!src) return;
  if (state.diagnosticsOpen) {
    closeDiagnostics(false);
  }
  state.cloudResetOpen = false;
  try {
    await openSettings("sources");
  } catch (err) {
    showToast("Could not load source settings");
  }
  if (!state.settingsOpen || state.settingsTab !== "sources") return;
  const edKey = profileEditorKey(src, "default");
  if (state.editingSource !== edKey) {
    toggleSourceEdit(src, "default");
  }
  if (!state.settingsOpen || state.settingsTab !== "sources") return;
  const inp = document.getElementById("srcInput_" + src);
  if (inp) {
    const active = document.activeElement;
    const editorForm = inp.closest("form");
    if (editorForm && active && editorForm.contains(active) && (active.tagName === "INPUT" || active.tagName === "TEXTAREA")) {
      return;
    }
    try { inp.scrollIntoView({ block: "nearest" }); } catch (err) {}
    inp.focus();
  }
};

window.browseForSource = async function(editorKey, kind) {
  if (!apiAvailable()) return;
  const picked = await window.pywebview.api.browse_location(kind);
  if (picked) {
    const inp = document.getElementById("srcInput_" + editorKey);
    if (inp) inp.value = picked;
  }
};

window.saveSource = async function(source, kind, revision, profile = "default", editorKey = null) {
  if (!apiAvailable()) return;
  const edKey = editorKey || profileEditorKey(source, profile);
  const inp = document.getElementById("srcInput_" + edKey);
  const val = inp ? inp.value : "";
  const res = await window.pywebview.api.connect_source(source, kind === "api", val, revision, profile || "default");
  if (res && res.ok) {
    state.editingSource = null;
    state.editingProfile = null;
    showToast("Source connected");
    await refreshSettingsData();
    loadUsage(true);
  } else {
    showToast((res && res.error) || "Connection failed");
  }
};

window.disconnectSource = async function(source, revision, profile = "default") {
  if (!apiAvailable()) return;
  let res;
  try {
    res = await window.pywebview.api.disconnect_source(source, revision, profile || "default");
  } catch {
    showToast("Could not disconnect the source. Try again.");
    return;
  }
  if (res && res.ok) {
    state.editingSource = null;
    state.editingProfile = null;
    showToast("Source disconnected");
    await refreshSettingsData();
    loadUsage(false);
  } else {
    showToast((res && res.error) || "Could not disconnect");
  }
};

window.openAddProfile = function(source, candidateId = null) {
  const conns = state.settingsData.connections || [];
  const conn = conns.find(x => x.source === source);
  const detected = (conn && Array.isArray(conn.detected)) ? conn.detected : [];
  const eligible = detected.filter(d => !d.sameAccountAs);
  let choice = "__custom__";
  if (candidateId && eligible.some(d => d.candidateId === candidateId)) {
    choice = candidateId;
  } else if (eligible.length > 0) {
    choice = eligible[0].candidateId;
  }
  const picked = eligible.find(d => d.candidateId === choice);
  state.editingSource = null;
  state.editingProfile = null;
  state.addingProvider = source;
  state.addDraft = {
    choice,
    location: "",
    name: picked ? suggestProfileNameFromFolder(picked.folder) : "",
    nameTouched: false,
    busy: false
  };
  renderSettingsBody();
  const field = document.getElementById("addPath_" + source) || document.getElementById("addName_" + source);
  field?.focus({ preventScroll: true });
  field?.scrollIntoView({ block: "nearest" });
};

window.cancelAddProfile = function() {
  state.addingProvider = null;
  state.addDraft = null;
  renderSettingsBody();
};

window.selectAddChoice = function(choice) {
  if (!state.addDraft) return;
  state.addDraft.choice = choice;
  if (!state.addDraft.nameTouched) {
    if (choice === "__custom__") {
      state.addDraft.name = state.addDraft.location ? suggestProfileNameFromFolder(state.addDraft.location) : "";
    } else {
      const conns = state.settingsData.connections || [];
      const conn = conns.find(x => x.source === state.addingProvider);
      const cand = ((conn && conn.detected) || []).find(d => d.candidateId === choice);
      state.addDraft.name = cand ? suggestProfileNameFromFolder(cand.folder) : "";
    }
  }
  renderSettingsBody();
};

window.browseForNewProfile = async function(source, kind) {
  if (!apiAvailable()) return;
  const picked = await window.pywebview.api.browse_location(kind);
  if (picked && state.addDraft) {
    state.addDraft.location = picked;
    if (!state.addDraft.nameTouched) {
      state.addDraft.name = suggestProfileNameFromFolder(picked);
    }
    if (state.settingsOpen && state.settingsTab === "sources") renderSettingsBody();
  }
};

window.submitAddProfile = async function(source) {
  if (!apiAvailable() || !state.addDraft || state.addDraft.busy) return;
  const nameInp = document.getElementById("addName_" + source);
  const pathInp = document.getElementById("addPath_" + source);
  const draft = state.addDraft;
  const isCustom = draft.choice === "__custom__";
  const candidateId = isCustom ? "" : draft.choice;
  const location = isCustom ? ((pathInp ? pathInp.value : draft.location) || "").trim() : "";
  const name = ((nameInp ? nameInp.value : draft.name) || "").trim();
  if (isCustom && !location) {
    showToast("Choose or enter a profile folder");
    return;
  }
  draft.location = location;
  draft.name = name;
  draft.busy = true;
  if (state.settingsOpen && state.settingsTab === "sources") renderSettingsBody();
  let res = null;
  try {
    res = await window.pywebview.api.add_profile(source, candidateId, location, name);
  } catch (err) {
    res = null;
  }
  if (res && res.ok) {
    state.addingProvider = null;
    state.addDraft = null;
    showToast("Profile added");
    await refreshSettingsData();
    loadUsage(true);
  } else {
    if (state.addDraft) state.addDraft.busy = false;
    if (state.settingsOpen && state.settingsTab === "sources") renderSettingsBody();
    showToast((res && res.error) || "Could not add profile");
  }
};

window.renameProfile = async function(source, profile, revision, editorKey = null) {
  if (!apiAvailable()) return;
  const edKey = editorKey || profileEditorKey(source, profile);
  const inp = document.getElementById("profName_" + edKey);
  const name = (inp ? inp.value : "").trim();
  if (!name) {
    showToast("Enter a profile name");
    return;
  }
  const res = await window.pywebview.api.rename_profile(source, profile, name, revision);
  if (res && res.ok) {
    state.editingSource = null;
    state.editingProfile = null;
    showToast("Profile renamed");
    await refreshSettingsData();
    loadUsage(false);
  } else {
    showToast((res && res.error) || "Could not rename profile");
  }
};

window.removeProfile = async function(source, profile, revision) {
  if (!apiAvailable()) return;
  let res;
  try {
    res = await window.pywebview.api.remove_profile(source, profile, revision);
  } catch {
    showToast("Could not stop tracking the profile. Try again.");
    return;
  }
  if (res && res.ok) {
    state.editingSource = null;
    state.editingProfile = null;
    showToast(res.disabled ? "Stopped tracking profile" : "Profile removed");
    await refreshSettingsData();
    loadUsage(false);
  } else {
    showToast((res && res.error) || "Could not remove profile");
  }
};

window.dismissCandidate = async function(source, candidateId) {
  if (!apiAvailable()) return;
  const res = await window.pywebview.api.dismiss_candidate(source, candidateId);
  if (res && res.ok) {
    showToast("Candidate dismissed");
    await refreshSettingsData();
  } else {
    showToast((res && res.error) || "Could not dismiss candidate");
  }
};
