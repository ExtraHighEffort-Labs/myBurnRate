/* ---------- What works with each tool ---------- */
/* The list is shown in Settings and in setup. Both can be on the page at once, so each keeps its own search. */
const directoryBook = { query: { settings: "", setup: "" }, open: new Set() };

function directoryMatches(tools, query) {
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean);
  return new Set(tools.filter(t => {
    const names = [t.name, ...(t.aliases || [])].join(" ").toLowerCase();
    return terms.every(term => names.includes(term));
  }).map(t => t.key));
}

const directoryCount = (query, found, total) =>
  !query.trim() ? "" : found ? `${found} of ${total} tools` : "No matching tools. Try another name.";

function directoryToolHtml(where, t, shown) {
  const facts = [["Usage", t.usage], ["API value", t.prices], ["Limits", t.limitsText], ["Balance", t.balance],
    ["Needs", t.needs], ["Works on", t.platforms]].filter(([, text]) => text);
  return `
    <details class="dir-tool" data-dir-tool="${esc(t.key)}"${shown ? "" : " hidden"}${directoryBook.open.has(`${where}:${t.key}`) ? " open" : ""}>
      <summary id="dirTool_${where}_${esc(t.key)}">
        ${logoHtml(t.brand, "source-logo")}
        <span class="dir-text"><b>${esc(t.name)}</b>${t.experimental ? ' <span class="dir-tag">Experimental</span>' : ""}</span>
        <span class="dir-chips">${(t.limits || []).map(name => `<span class="chip">${esc(name)}</span>`).join(" ")}</span>
        ${OB_CHEVRON}
      </summary>
      ${t.note ? `<p class="dir-note">${esc(t.note)}</p>` : ""}
      ${facts.length ? `<dl class="dir-facts">${facts.map(([name, text]) => `<dt>${name}</dt><dd>${esc(text)}</dd>`).join("")}</dl>` : ""}
    </details>`;
}

/* What a tool gives decides its group, so a tool without limits is never read as one that has them. */
const DIRECTORY_GROUPS = [
  ["Usage and limits", t => t.supported && t.limits?.length > 0],
  ["Usage and balance", t => t.supported && !(t.limits?.length > 0) && !!t.balance],
  ["Usage only", t => t.supported && !(t.limits?.length > 0) && !t.balance],
  ["Not supported", t => !t.supported]
];

function directoryGroupsHtml(where, tools, found) {
  return DIRECTORY_GROUPS.map(([name, belongs]) => {
    const rows = tools.filter(belongs);
    return rows.length ? `<section class="dir-group"${rows.some(t => found.has(t.key)) ? "" : " hidden"}><h4>${name}</h4>${rows.map(t => directoryToolHtml(where, t, found.has(t.key))).join("")}</section>` : "";
  }).join("");
}

function directoryHtml(where, data) {
  const tools = data?.tools || [];
  if (!tools.length) return "";
  const query = directoryBook.query[where];
  const found = directoryMatches(tools, query);
  return `
    <div class="dir">
      <label class="source-search">
        ${icon("search", 14)}
        <input type="search" id="dirQuery_${where}" data-dir-query="${where}" value="${esc(query)}" placeholder="Find a tool" aria-label="Find a tool" aria-controls="dirTools_${where}" autocomplete="off" spellcheck="false" maxlength="100"/>
      </label>
      <p class="dir-count" id="dirCount_${where}" role="status">${directoryCount(query, found.size, tools.length)}</p>
      <div id="dirTools_${where}">${directoryGroupsHtml(where, tools, found)}</div>
      <p class="dir-note">${esc(data.note)}</p>
    </div>`;
}

function directoryCardHtml() {
  const list = directoryHtml("settings", state.settingsData.directory);
  return list && `
    <div class="wf-card" id="directoryCard">
      <div class="card-header"><span class="card-title">What works with each tool</span></div>
      ${list}
    </div>`;
}

function findInDirectory(where, query) {
  directoryBook.query[where] = query;
  const data = where === "setup" ? state.onboarding.data : state.settingsData;
  const tools = data?.directory?.tools || [];
  const found = directoryMatches(tools, query);
  for (const group of document.getElementById("dirTools_" + where).children) {
    const rows = [...group.querySelectorAll("[data-dir-tool]")];
    for (const row of rows) row.hidden = !found.has(row.dataset.dirTool);
    group.hidden = rows.every(row => row.hidden);
  }
  document.getElementById("dirCount_" + where).textContent = directoryCount(query, found.size, tools.length);
}

document.addEventListener("input", e => {
  if (e.target.dataset?.dirQuery) findInDirectory(e.target.dataset.dirQuery, e.target.value);
});
// Escape clears the search first. The next one closes Settings.
document.addEventListener("keydown", e => {
  if (e.key !== "Escape" || !e.target.dataset?.dirQuery || !e.target.value) return;
  e.preventDefault();
  e.target.value = "";
  findInDirectory(e.target.dataset.dirQuery, "");
});
// A row that is open stays open when the list is drawn again. "toggle" does not bubble.
document.addEventListener("toggle", e => {
  const key = e.target.dataset?.dirTool;
  if (!key) return;
  const row = `${e.target.closest("#directoryCard") ? "settings" : "setup"}:${key}`;
  if (e.target.open) directoryBook.open.add(row);
  else directoryBook.open.delete(row);
}, true);
