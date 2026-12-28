/* A menu in the browser's top layer: Escape and a click outside close it, and focus goes back to its button. */
function bindPopMenu(buttonId, menuId, up) {
  const button = document.getElementById(buttonId);
  const menu = document.getElementById(menuId);
  menu.addEventListener("beforetoggle", e => {
    if (e.newState !== "open") return;
    closeScopePopover(false);
    closeH9RangePopover(false);
    const box = button.getBoundingClientRect();
    const width = Math.min(216, window.innerWidth - 16);
    menu.style.left = Math.max(8, Math.min(box.right - width, window.innerWidth - width - 8)) + "px";
    menu.style.top = up ? "auto" : box.bottom + 5 + "px";
    menu.style.bottom = up ? window.innerHeight - box.top + 6 + "px" : "auto";
    menu.style.maxHeight = (up ? box.top : window.innerHeight - box.bottom) - 14 + "px";
  });
  menu.addEventListener("toggle", e => {
    const open = e.newState === "open";
    button.setAttribute("aria-expanded", String(open));
    syncUiBusy();
    if (open) (menu.querySelector('[aria-checked="true"]') || menu.querySelector("button:not([hidden], :disabled)"))?.focus();
  });
  menu.addEventListener("keydown", e => {
    const items = Array.from(menu.querySelectorAll('button:not([role="radio"], :disabled)')).filter(el => el.getClientRects().length);
    const at = items.indexOf(document.activeElement);
    const next = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[e.key];
    if (at < 0 || next === undefined) return;
    e.preventDefault();
    items[(next + items.length) % items.length].focus();
  });
  window.addEventListener("resize", () => { if (menu.matches(":popover-open")) menu.hidePopover(); });
  return menu;
}

/* Rows inside the closed "…" menu cannot take focus back, so the menu's own button does. */
function focusShown(el) {
  (el?.getClientRects().length ? el : document.getElementById("moreBtn")).focus({ preventScroll: true });
}

/* The menu's button carries whatever its hidden items want to say. */
function paintMoreDot() {
  const button = document.getElementById("moreBtn");
  const sources = document.getElementById("diagBtn").matches(".has-warn, .has-alarm");
  const update = document.getElementById("settingsBtn").classList.contains("has-update");
  if (sources || update) button.dataset.dot = sources ? "warn" : "update";
  else delete button.dataset.dot;
  button.setAttribute("aria-label", "More" + (sources ? ", sources need attention" : update ? ", update available" : ""));
}

/* Wire UI Controls */
const MENU_ACTIONS = {
  menuSearch: openSearch,
  menuRefresh: () => loadUsage(true),
  menuScope: toggleScopePopover,
  menuAlerts: openReminders,
  menuPrices: () => openSettings("plans"),
  menuTheme: toggleTheme,
  menuFocus: toggleFocusView,
  menuMini: openMini
};
document.getElementById("moreBtn").addEventListener("click", openMenu);
const opsMenu = document.getElementById("opsMenu");
// The menu closes first, so whatever opens next gets the focus.
opsMenu.addEventListener("click", e => {
  const item = e.target.closest(".ops-pill");
  if (item && item.id !== "pinBtn") opsMenu.close();
}, true);
opsMenu.addEventListener("click", e => MENU_ACTIONS[e.target.closest(".ops-pill")?.id]?.());
opsMenu.addEventListener("close", () => {
  document.getElementById("moreBtn").setAttribute("aria-expanded", "false");
  syncUiBusy();
});
document.getElementById("searchBtn").addEventListener("click", openSearch);
document.getElementById("themeBtn").addEventListener("click", toggleTheme);
document.getElementById("basisBtn").addEventListener("click", () => showCard(basisView()));
document.getElementById("planBasisBtn").addEventListener("click", () => showCard(planBasisView()));
document.getElementById("simulateBtn").addEventListener("click", () => openPauseTest());
document.getElementById("savePlan").addEventListener("click", () => openPauseTest());
bindPopMenu("toolFilterBtn", "toolFilterMenu", false).addEventListener("click", e => {
  // Arrow keys move the choice and keep the menu; a real press or Enter also closes it.
  if (e.isTrusted && e.target.closest('[role="radio"]')) document.getElementById("toolFilterMenu").hidePopover();
});
document.getElementById("scopeBtn").addEventListener("click", toggleScopePopover);
document.getElementById("pinBtn").addEventListener("click", async () => {
  await window.toggleTopmost();
  paintMenu();
});
document.getElementById("scopeBackdrop").addEventListener("click", () => closeScopePopover(true));
document.getElementById("refreshBtn").addEventListener("click", () => loadUsage(true));
document.getElementById("settingsBtn").addEventListener("click", () => openSettings("sources"));
document.getElementById("managePlansBtn").addEventListener("click", (event) => openSettings("plans", event.currentTarget));
document.getElementById("planHistoryNote").addEventListener("click", event => {
  state.planSettings.showEnded = !state.planSettings.editor;
  openSettings("plans", event.currentTarget);
});
document.getElementById("settingsDoneBtn").addEventListener("click", () => closeSettings(true));
document.querySelectorAll(".sheet-tab").forEach(btn => {
  btn.addEventListener("click", () => setSettingsTab(btn.dataset.tab));
});
document.getElementById("sheetBody").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button || state.settingsTab !== "plans") return;
  if (button.id === "reloadPlansBtn") loadPlanSettings();
  else if (button.id === "cancelPlanEditBtn") cancelPlanEdit();
  else if (button.id === "usePlanName") {
    const values = state.planSettings.editor.values;
    const name = planNameSuggestion(values);
    if (name) {
      values.name = document.getElementById("plan-name").value = name;
      document.getElementById("planNameHint").replaceChildren();
      document.getElementById("plan-name").focus();
    }
  }
  else if (button.id === "filterDuplicates") filterPlanDuplicates(button);
  else if (button.id === "clearPlanSelection") updatePlanSelection(true);
  else if (button.dataset.bulk) editPlanSelection(button.dataset.bulk);
  else if (button.dataset.planAction) editPlan(button.dataset.planAction, Number(button.dataset.planId), Number(button.dataset.termId));
});
document.getElementById("sheetBody").addEventListener("change", event => {
  if (event.target.name === "pickPlan") updatePlanSelection();
  if (event.target.id === "plan-preset") applyPlanPreset(event.target.value);
  const hint = document.getElementById("planNameHint");
  if (hint && event.target.form?.id === "planEditor" && ["name", "amount_usd", "cadence"].includes(event.target.name)) {
    putHtml(hint, planNameHint(state.planSettings.editor.values));
  }
});
document.getElementById("sheetBody").addEventListener("input", (event) => {
  const editor = state.planSettings.editor;
  if (editor && event.target.form?.id === "planEditor") editor.values[event.target.name] = event.target.value;
});
document.getElementById("sheetBody").addEventListener("submit", (event) => {
  if (event.target.id !== "planEditor") return;
  event.preventDefault();
  submitPlanEdit(event.target);
});
document.querySelector(".sheet-tabs").addEventListener("keydown", (e) => {
  const tabs = Array.from(document.querySelectorAll(".sheet-tab"));
  const at = tabs.indexOf(document.activeElement);
  if (at < 0) return;
  let next = -1;
  if (e.key === "ArrowRight") next = (at + 1) % tabs.length;
  else if (e.key === "ArrowLeft") next = (at - 1 + tabs.length) % tabs.length;
  else if (e.key === "Home") next = 0;
  else if (e.key === "End") next = tabs.length - 1;
  if (next < 0) return;
  e.preventDefault();
  setSettingsTab(tabs[next].dataset.tab);
  tabs[next].focus();
});
document.getElementById("sheetBody").addEventListener("keydown", (e) => {
  const group = e.target.closest && e.target.closest('[role="radiogroup"]');
  if (!group || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
  const radios = Array.from(group.querySelectorAll('[role="radio"]'));
  const at = radios.indexOf(document.activeElement);
  if (at < 0) return;
  e.preventDefault();
  const step = (e.key === "ArrowRight" || e.key === "ArrowDown") ? 1 : -1;
  const nextRadio = radios[(at + step + radios.length) % radios.length];
  nextRadio.focus();
  nextRadio.click();
});

/* Escape closes the topmost layer: scope menu, then an open editor or form, then the settings sheet. */
document.addEventListener("keydown", (e) => {
  // An open dialog closes itself.
  if (e.key !== "Escape" || e.defaultPrevented || document.querySelector("dialog[open]")) return;
  const menu = document.querySelector(".pop-menu:popover-open");
  if (menu) { e.preventDefault(); menu.hidePopover(); return; }
  if (closeCpSelect(true)) { e.preventDefault(); return; }
  if (closeScopePopover(true)) { e.preventDefault(); return; }
  if (closeH9RangePopover(true)) { e.preventDefault(); return; }
  if (state.diagnosticsOpen && !state.settingsOpen) { e.preventDefault(); closeDiagnostics(true); return; }
  if (state.settingsOpen) {
    e.preventDefault();
    if (state.settingsTab === "plans") {
      if (state.planSettings.editor) cancelPlanEdit();
      else closeSettings(true);
      return;
    }
    if (state.settingsTab === "sources" && state.editingSource) {
      const src = state.editingSource;
      state.editingSource = null;
      state.editingProfile = null;
      renderSettingsBody();
      document.getElementById("cfg_" + src)?.focus();
    } else if (state.settingsTab === "sources" && state.addingProvider) {
      const src = state.addingProvider;
      state.addingProvider = null;
      state.addDraft = null;
      renderSettingsBody();
      document.getElementById("addProfBtn_" + src)?.focus();
    } else if (state.settingsTab === "sources" && document.getElementById("sourceQuery").value) {
      resetSourceSearch();
    } else if (state.settingsTab === "computers" && state.removeConfirmId) {
      state.removeConfirmId = null;
      renderSettingsBody();
    } else if (state.settingsTab === "computers" && state.changePwOpen) {
      if (state.changePwBusy) return;
      state.changePwOpen = false;
      state.changePwError = null;
      renderSettingsBody();
      document.getElementById("h5ChangePwToggleBtn")?.focus();
    } else {
      closeSettings(true);
    }
    return;
  }
  const ob = state.onboarding;
  const onboardingActive = setupShown();
  if (ob && ob.expanded) {
    const src = ob.expanded;
    ob.expanded = null;
    ob.error = "";
    ob.draft = { source: "", value: "" };
    if (onboardingActive) {
      e.preventDefault();
      rebuildOnboarding({ force: true });
      focusOnboardingToggle(src);
      return;
    }
  }
  if (!state.diagnosticsOpen && state.h9Pinned != null && state.h9View !== "detail") {
    e.preventDefault();
    state.h9Pinned = null;
    if (state.h9Summary) renderH9ChartHover(state.h9Summary);
    return;
  }
  if (!state.diagnosticsOpen && state.h9DetailPinned != null && state.h9View === "detail") {
    e.preventDefault();
    state.h9DetailPinned = null;
    if (state.h9EntityData) renderH9DetailHover(state.h9EntityData);
    return;
  }
  if (!state.diagnosticsOpen && state.h9View === "detail") {
    e.preventDefault();
    closeH9Detail(true);
  }
});
let rangeSaveFailed = false;
function saveSelectedRange() {
  // Modern hosts persist analyticsWindow and its matching period atomically.
  const full = apiHas("save_analytics_window");
  if (!full && !apiHas("save_period")) return;
  const warning = "Range not saved. Select it again to retry.";
  rangeSaveFailed = false;
  return savePreference("analyticsWindow", null, full ? state.analyticsWindow : state.period,
    full ? "save_analytics_window" : "save_period", (saved, result) => {
      rangeSaveFailed = !result?.ok;
      if (rangeSaveFailed) showToast(warning);
      else if (document.querySelector("#toast.show")?.textContent === warning) showToast("Range saved.");
    });
}

document.querySelectorAll(".period-pill").forEach(btn => {
  btn.addEventListener("click", () => {
    const nextPeriod = btn.dataset.period;
    const nextWindow = h9WindowForPeriod(nextPeriod);
    if (nextPeriod === state.period && nextWindow === state.analyticsWindow &&
        state.report?.period === nextPeriod && !usageScopeChanging && !isMoreWindowActive()) {
      if (rangeSaveFailed) saveSelectedRange();
      return;
    }
    state.period = nextPeriod;
    state.analyticsWindow = nextWindow;
    document.querySelectorAll(".period-pill").forEach(b => {
      const on = b === btn;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", String(on));
    });
    saveSelectedRange();
    renderH9Ranges();
    loadUsage(false, { fromSwitch: true });
  });
});
document.getElementById("tabBtn").addEventListener("click", openMini);
document.getElementById("closeBtn").addEventListener("click", () => {
  if (apiAvailable()) window.pywebview.api.close_window();
});
document.querySelectorAll(".rz").forEach(el => {
  el.addEventListener("mousedown", (e) => {
    if (e.button === 0 && apiAvailable()) {
      e.preventDefault();
      window.pywebview.api.begin_resize(el.dataset.edge);
    }
  });
});

let _segResizeRaf = 0;
window.addEventListener("resize", () => {
  if (document.getElementById("scopePopover").classList.contains("open")) positionScopePopover();
  if (document.getElementById("h9RangePopover")?.classList.contains("open")) positionH9RangePopover();
  if (!_segResizeRaf) {
    _segResizeRaf = requestAnimationFrame(() => {
      _segResizeRaf = 0;
      refitPanes();
      const acctCard = document.getElementById("h5AccountCard");
      if (acctCard && state.settingsOpen && state.settingsTab === "computers") h5SyncSegThumbs(acctCard, false);
      const obPanel = document.querySelector("#providerList .h5-ob-account");
      if (obPanel && !obPanel.hidden) h5SyncSegThumbs(obPanel, false);
    });
  }
});

bindChartScrub();
bindProviderInteractions();
bindForecast();
bindOnboarding();
