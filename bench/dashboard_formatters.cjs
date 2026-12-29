// From the repo root after rebuilding the page, run with Node and again with node --jitless.
//   node bench/dashboard_formatters.cjs v0.6.49
// Synthetic JavaScript only. No DOM parsing, layout, paint, network or service.
"use strict";
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { readFileSync } = require("node:fs");

const bundle = "spend_app/wealthfront_ui.html";
const base = process.argv[2] || "v0.6.49";
const hour = 3600000;
const zone = "America/New_York";
class FixedDate extends Date {
  static now() { return Date.UTC(2026, 11, 14, 12); }
}

function load(html) {
  function part(first, last) {
    const a = html.indexOf(first), b = html.indexOf(last, a);
    assert.ok(a >= 0 && b > a, first);
    return html.slice(a, b);
  }
  const script = [
    part("const MONO =", "function findStoreProfileName"),
    part("const workNames =", "function resetWorkloads"),
    part("const wlMarked =", "function wlMapFilter"),
    part("const H9_WINDOWS =", "function h9NiceMax"),
    part("function h9ApplyHeatCell", "function renderH9DetailHover"),
  ].join("\n");
  const elements = {};
  const getElementById = id => elements[id] ??= {
    classList: { toggle() {} }, querySelectorAll() { return this.buttons; },
  };
  const ui = Function("window", "document", "Date", script +
    "\nreturn {work, wlMap, intervalLabel, renderH9Heat};")({}, {getElementById}, FixedDate);
  Object.assign(ui.work, {grain: "hour", metric: "usd", filters: {}});
  return {...ui, getElementById, elements};
}

const pages = [
  load(execFileSync("git", ["show", base + ":" + bundle], {encoding: "utf8", maxBuffer: 8 << 20})),
  load(readFileSync(bundle, "utf8")),
];
console.log(process.version, process.execArgv, Intl.DateTimeFormat().resolvedOptions().locale, base);
function compare(name, action) {
  const samples = [[], []];
  // Three warmups per side, then 15 pairs. Flip the order on each pair.
  for (let i = -3; i < 15; i++) {
    const output = [];
    for (const side of [i & 1, 1 - (i & 1)]) {
      const start = performance.now();
      output[side] = action(pages[side]);
      const elapsed = performance.now() - start;
      if (i >= 0) samples[side].push(elapsed);
    }
    assert.deepStrictEqual(output[1], output[0], name);
  }
  const [a, b] = samples.map(times => times.sort((x, y) => x - y)[7]);
  console.log(name, a.toFixed(3), "->", b.toFixed(3), "ms", (a / b).toFixed(1) + "x", "identical");
}

const cells = Array.from({length: 168}, (_, i) => ({
  key: "2026-12-0" + (1 + Math.floor(i / 24)) + " " + String(i % 24).padStart(2, "0") + ":00",
  usd: i % 7 + 0.17, events: 12,
}));
const opts = n => Object.fromEntries(Array.from({length: n}, (_, i) => ["opt" + i, "Option " + i]));
for (const large of [false, true]) {
  // The report pages projects and agents at 500 options each. The map is always 7 x 24.
  const options = {provider: opts(8), model: opts(32), project: opts(large ? 500 : 12),
    agent: opts(large ? 500 : 28), computer: opts(4)};
  const report = {cells, options, optionSizes: large ? {project: 1200, agent: 13000} : {}};
  compare(large ? "USD map, large" : "USD map", ui => ui.wlMap(report));
}

const weekly = cells.map((_, i) => ({
  weekday: Math.floor(i / 24), hour: i % 24, value: 0.1347 + (i * 23) % 113,
}));
for (const n of [24, 168]) {
  const data = {heatmap: weekly.slice(0, n), window: {key: "1mo"}};
  for (const ui of pages) {
    ui.getElementById("h9Heatmap").buttons = weekly.map((c, i) => ({
      dataset: {label: "hour " + i, value: i < n ? String(c.value) : ""},
    }));
  }
  compare("Spend Details, " + n + " cells", ui => {
    ui.renderH9Heat(data);
    const e = ui.elements;
    return [e.h9Heatmap.innerHTML, e.h9HeatTableBody.innerHTML, e.h9HeatValue.textContent,
      e.h9HeatSpan.textContent, e.h9HeatLabel.textContent, e.h9HeatShare.textContent,
      e.h9HeatWarning.hidden, e.h9HeatUnit.textContent];
  });
}

for (const n of [1, 24, 168]) {
  const start = Date.parse("2026-02-14T16:00:00Z");
  const intervals = Array.from({length: n}, (_, i) => start + i * hour);
  compare(n === 1 ? "1 hover label" : n + " hover labels", ui => intervals.map(t => ui.intervalLabel(t, t + hour, zone)));
}

// Include a cold formatter set when the report's zone changes between hovers.
compare("First hover after switching zones", ui => {
  ui.zone = ui.zone === "UTC" ? zone : "UTC";
  return ui.intervalLabel(FixedDate.now() - hour, FixedDate.now(), ui.zone);
});
