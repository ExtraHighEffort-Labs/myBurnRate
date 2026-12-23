/* ---------- Overview: when the main tool runs out, and what covers the gap ----------
   Every time here comes from the service's own pace forecast and the provider's own refill time. The pace dial only
   rescales that forecast on this screen. A limit without a forecast stays unknown: it is never drawn as clear. */
const HZ_HOUR = 3600000;
const HZ_DAY = 24 * HZ_HOUR;
const HOLD = 4 * HZ_HOUR;
const AHEAD = 7 * HZ_DAY;
const LANES = 3;
const forecast = { now: Date.now(), hours: 36, before: 0, cursor: 0, all: false, pace: 1, cover: "", tools: [], lead: null };
const HZ_COUNT = ["No", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"];
const HZ_TWELVE = new Intl.DateTimeFormat([], { hour: "numeric" }).resolvedOptions().hour12 !== false;

const icon = (name, size = 16) => `<svg class="i" width="${size}" height="${size}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const sizedLogo = (key, size, inUse = false) => logoHtml(key, "logo-badge", inUse).replace('style="', `style="--sz:${size}px;`);

/* Write only what changed, so focus, hover and screen readers are left alone. */
function putHtml(el, markup) {
  if (el._markup === markup) return false;
  el.innerHTML = markup;
  el._markup = markup;
  return true;
}

/* ---- times in words, on this computer's clock ---- */
function hzClock(ms) {
  return new Date(ms).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }).replace(/\s/g, "\u00a0");
}

function hzDaysAhead(ms) {
  const from = new Date(forecast.now);
  const to = new Date(ms);
  return Math.round((new Date(to.getFullYear(), to.getMonth(), to.getDate(), 12) -
    new Date(from.getFullYear(), from.getMonth(), from.getDate(), 12)) / HZ_DAY);
}

function hzDay(ms, weekday = "short") {
  return new Date(ms).toLocaleDateString("en-US", { weekday });
}

/* "5:32 PM", "Tue 4:10 AM", "Jan 9". */
function hzWhen(ms) {
  const days = hzDaysAhead(ms);
  if (days <= 0) return hzClock(ms);
  if (days < 7) return `${hzDay(ms)}\u00a0${hzClock(ms)}`;
  return new Date(ms).toLocaleDateString("en-US", { month: "short", day: "numeric" }).replace(" ", "\u00a0");
}

/* "45m", "1h 11m", "2d 4h". */
function hzSpan(ms) {
  const mins = Math.max(1, Math.round(ms / 60000));
  if (mins >= 1440) return `${Math.floor(mins / 1440)}d${mins % 1440 >= 60 ? ` ${Math.floor(mins % 1440 / 60)}h` : ""}`;
  if (mins < 60) return `${mins}m`;
  return `${Math.floor(mins / 60)}h${mins % 60 ? ` ${String(mins % 60).padStart(2, "0")}m` : ""}`;
}

const hzGap = gap => gap.to - gap.from < 100 * 60000 ? `${Math.max(1, Math.round((gap.to - gap.from) / 60000))} min` : hzSpan(gap.to - gap.from);

/* ---- one limit through time ---- */
/* A limit's pool: "" for one that stops the whole tool, or the model family it covers
   ("weekly-fable" covers Fable, "gemini-5h" and "gemini-weekly" both cover Gemini). */
function limitPool(limitKey) {
  const key = String(limitKey || "");
  const scoped = key.match(/^(?:5h|daily|weekly|monthly)-(.+)$/) || key.match(/^(.+)-(?:5h|daily|weekly|monthly)$/);
  return scoped ? scoped[1] : "";
}

function poolName(pool) {
  if (pool === "3p") return "Third-party models";
  return pool.replace(/-/g, " ").replace(/\b\w/g, ch => ch.toUpperCase());
}

const LIMIT_SPAN = { "5h": 5 * HZ_HOUR, daily: HZ_DAY, weekly: 7 * HZ_DAY, monthly: 30 * HZ_DAY };

/* dryIn: ms until this limit is empty at today's pace, Infinity when it is not being used, null without a forecast.
   full: how long a whole allowance lasts at that pace, null when the burn is not known. */
function readLimit(w, now) {
  const left = Math.max(0, Math.min(100, Number(w.remainingPct)));
  const reset = Date.parse(w.resetsAt || "");
  const verdict = paceState(w);
  const hours = verdict ? finiteOrNull(w.pace.hoursToDry) : null;
  const named = Date.parse(verdict && w.pace.runsDryAt || "");
  const limit = { key: String(w.limitKey || ""), name: limitName(w), pool: limitPool(w.limitKey), left,
    reset: Number.isFinite(reset) ? reset : Infinity, dryIn: null, full: null,
    span: LIMIT_SPAN[String(w.limitKey || "").match(/(?:^|-)(5h|daily|weekly|monthly)(?:-|$)/)?.[1]] || 0 };
  if (left <= 0) {
    limit.dryIn = 0;
  } else if (hours > 0) {
    limit.dryIn = Number.isFinite(named) ? Math.max(60000, named - now) : hours * HZ_HOUR;
    limit.full = Math.max(60000, hours * HZ_HOUR * 100 / left);
    // The service has already decided this one lasts. Rounding must not say otherwise.
    if (verdict === "safe" && Number.isFinite(limit.reset)) limit.dryIn = Math.max(limit.dryIn, limit.reset - now);
  } else if (verdict === "safe") {
    limit.dryIn = limit.full = Infinity;
  } else if (verdict && hours !== null) {
    limit.dryIn = 60000;
  }
  return limit;
}

/* The stretches this limit has nothing left, at the chosen pace. Each refill starts a full allowance. */
function limitGaps(limit) {
  if (limit.dryIn === null) return [];
  const end = forecast.now + AHEAD;
  const out = [];
  let from = forecast.now + limit.dryIn / forecast.pace;
  let to = limit.reset;
  for (;;) {
    if (from < to && from < end) out.push({ from, to });
    if (!(to < end) || !limit.span || limit.full === null) return out;
    from = to + limit.full / forecast.pace;
    to += limit.span;
  }
}

/* Where a limit stands at one moment, or null when nothing is known about it then. */
function limitAt(limit, ms) {
  let { left, reset: next } = limit;
  let start = forecast.now;
  let until = limit.dryIn === null ? null : start + limit.dryIn / forecast.pace;
  if (ms >= next) {
    if (!limit.span || limit.full === null) return null;
    start = next + Math.floor((ms - next) / limit.span) * limit.span;
    next = start + limit.span;
    until = start + limit.full / forecast.pace;
    left = 100;
  }
  if (until === null) return ms <= forecast.now ? { left, next, until: Infinity, out: false } : null;
  const out = left <= 0 || ms >= until;
  return { next, until, out, left: out ? 0 : until === Infinity ? left : left * (until - ms) / (until - start) };
}

function joinGaps(gaps) {
  const out = [];
  for (const g of [...gaps].sort((a, b) => a.from - b.from)) {
    const last = out[out.length - 1];
    if (last && g.from <= last.to) last.to = Math.max(last.to, g.to);
    else out.push({ from: g.from, to: g.to });
  }
  return out;
}

function sharedGaps(a, b) {
  const out = [];
  for (const x of a) {
    for (const y of b) {
      const from = Math.max(x.from, y.from);
      const to = Math.min(x.to, y.to);
      if (from < to) out.push({ from, to });
    }
  }
  return joinGaps(out);
}

/* ---- one tool ---- */
const TOOL_BRIEF = { "Claude Code": "Claude", "OpenCode Go": "OpenCode Go", "Z.AI Coding Plan": "Z.AI", "Z.AI Coding": "Z.AI" };
const TOOL_CELL = { ...TOOL_BRIEF, "OpenCode Go": "OpenCode", "Muse Code": "Muse", "Grok Build": "Grok", OpenRouter: "Router" };
/* The grid's columns are narrow. The mark beside it already names the tool, so a second account goes by its own name. */
const cellName = (name, account) => /^(?=.*\D)/.test(account) ? account : account && name === "OpenCode Go" ? "Go " + account : (TOOL_CELL[name] || name) + (account && " " + account);

function readTool(prov, summary, now, twin = false) {
  const windows = prov.quotaNote || !Array.isArray(prov.windows) ? [] : prov.windows.filter(w => w.unit !== "usd");
  const measured = w => currentWindow(w) && finiteOrNull(w.remainingPct) !== null;
  const limits = windows.filter(measured).map(w => readLimit(w, now));
  const name = prov.name || "Unknown provider";
  // An older service names the account only in the badge, which otherwise just says where a tool came from.
  const profile = prov.profile || (twin || prov.badge === "Org API" ? prov.badge : "") || "";
  const extra = profile && profile !== "Primary" ? " " + profile : "";
  const short = extra.replace(/^ Profile (?=\d+$)/, " ");
  const tool = {
    key: String(prov.key || ""), name, profile: profile || "Primary", prov, summary, limits,
    blind: windows.some(w => !measured(w) && !limitPool(w.limitKey)),
    level: currentUrgency(prov), inUse: !!prov.inUse, left: summary.head, readable: summary.head !== "—" && summary.head !== NOT_ON,
    label: name + short, brief: (TOOL_BRIEF[name] || name) + short, cell: cellName(name, short.trim()),
    paused: false, gaps: [], partial: [], sure: false, natural: Infinity
  };
  return tool;
}

/* A shared limit stops the tool. Without one, the tool stops only once every model family is out. */
function projectTool(tool) {
  const pools = new Map();
  for (const limit of tool.limits) {
    if (!pools.has(limit.pool)) pools.set(limit.pool, []);
    pools.get(limit.pool).push(...limitGaps(limit));
  }
  const scoped = [...pools].filter(([pool]) => pool).map(([pool, gaps]) => [pool, joinGaps(gaps)]);
  tool.gaps = pools.has("") ? joinGaps(pools.get("")) : scoped.length ? scoped.map(s => s[1]).reduce(sharedGaps) : [];
  tool.partial = scoped.flatMap(([pool, list]) => list.map(g => ({ ...g, name: poolName(pool) })))
    .filter(p => !tool.gaps.some(g => g.from <= p.from && g.to >= p.to)).sort((a, b) => a.from - b.from);
  const deciding = pools.has("") ? tool.limits.filter(l => !l.pool) : tool.limits;
  tool.sure = !tool.blind && deciding.length > 0 &&
    deciding.every(l => l.dryIn !== null && (l.full !== null || !(l.reset < forecast.now + AHEAD)) && (l.span || l.full === Infinity || !(l.reset < forecast.now + AHEAD)));
}

const gapAt = (tool, ms) => tool.gaps.find(g => ms >= g.from && ms < g.to) || null;

/* What a tool has left at a moment: "62% left", "Out", a balance, or a dash when nothing can say. */
function readingAt(tool, ms) {
  if (tool.paused) return "Paused";
  if (!tool.limits.length) return tool.left;
  if (gapAt(tool, ms)) return "Out";
  if (ms <= forecast.now && tool.summary.rem > 0) return tool.left;
  // One model family being out does not stop the others.
  const open = tool.limits.map(l => limitAt(l, ms)).filter(at => !at?.out);
  if (!open.length || open.some(at => !at)) return "—";
  const drying = open.filter(at => at.until < at.next).sort((a, b) => a.until - b.until)[0];
  return `${Math.max(1, Math.round((drying || open.reduce((a, b) => b.left < a.left ? b : a)).left))}% left`;
}

const shortReading = text => text.replace(/ left$/, "");
const readingLevel = text => /%/.test(text) ? parseFloat(text) || 0 : 0;

/* The tool Overview leads with: the chosen one, or the one in use that runs out first. */
function leadTool() {
  const lanes = forecast.tools.filter(t => t.limits.length && !t.paused);
  const soonest = list => list.reduce((a, b) => !a || b.natural < a.natural ? b : a, null);
  const used = lanes.filter(t => t.inUse);
  const next = soonest(used);
  const any = soonest(lanes);
  return lanes.find(t => t.key === state.primaryTool) ||
    (next?.natural < Infinity ? next : any?.natural < forecast.now + HOLD ? any : used[0] || any) || null;
}

/* Tools whose forecast is complete and has room for the whole gap. */
function backupsFor(tool, gap) {
  if (!tool || !gap) return [];
  return forecast.tools.filter(t => t !== tool && !t.paused && t.sure &&
    !t.gaps.some(g => g.to > gap.from && g.from < gap.to))
    .sort((a, b) => Number(b.name === tool.name) - Number(a.name === tool.name) ||
      readingLevel(readingAt(b, gap.from)) - readingLevel(readingAt(a, gap.from)));
}

function leadInfo() {
  const lead = forecast.lead;
  const gap = lead?.gaps[0] || null;
  const eligible = backupsFor(lead, gap);
  if (forecast.cover && !eligible.some(t => t.key === forecast.cover)) forecast.cover = "";
  const cover = eligible.find(t => t.key === forecast.cover) || eligible[0] || null;
  return { lead, gap, eligible, cover, soon: !!gap && gap.from < forecast.now + HOLD, linked: !!(gap && cover && forecast.cover) };
}

/* A forecast only reaches a week ahead, so nothing is promised past it. */
const gapEnd = gap => gap.to > forecast.now + AHEAD ? "for the next 7 days" : "until " + hzWhen(gap.to);
const gapBack = gap => Number.isFinite(gap.to) ? "Back " + hzWhen(gap.to) : "No refill time";

/* ---- the headline ---- */
/* Loading, failure and restart messages share the headline, so Overview never goes silent. */
function sayOverview(lines, thenHtml = "", mode = "message") {
  const list = [].concat(lines).filter(Boolean).map(String);
  const say = document.getElementById("ovSay");
  document.getElementById("providersCard").dataset.state = mode;
  if (putHtml(say, list.map(line => `<span>${esc(line)}</span>`).join(""))) {
    say.dataset.long = String(list.some(line => line.length > 24));
  }
  putHtml(document.getElementById("ovThen"), thenHtml);
}

function paintHeadline() {
  const { lead, gap, soon, linked } = leadInfo();
  const name = lead.label.length > 16 ? lead.brief : lead.label;
  const out = gapAt(lead, forecast.now);
  const family = lead.partial.find(p => p.from < forecast.now + HOLD);
  const left = `<b>${esc(readingAt(lead, forecast.now))}</b>`;
  const warn = family ? `<i>·</i><span class="t-warn">${esc(family.name)} out ${family.from <= forecast.now ? "now" : esc(hzWhen(family.from))}</span>` : "";
  let say, then;
  if (out) {
    say = [`${name} is out`, Number.isFinite(out.to) ? `until ${hzWhen(out.to)}` : "right now"];
    then = `<b>${Number.isFinite(out.to) ? `Back in ${hzSpan(out.to - forecast.now)}` : "No refill time"}</b>${linked ? '<i>·</i><span class="t-mint">covered</span>' : ""}`;
  } else if (soon) {
    say = [`${name} runs out`, `around ${hzClock(gap.from)}`];
    then = `<b>${esc(hzSpan(gap.from - forecast.now))} left</b><i>·</i><span class="${linked ? "t-mint" : "t-warn"}">${
      Number.isFinite(gap.to) ? `${esc(hzGap(gap))} ${linked ? "covered" : "gap"}` : linked ? "covered" : "no refill time"}</span>`;
  } else if (gap) {
    say = [`${name} lasts`, "at least 4 hours"];
    then = `${left}${warn || `<i>·</i>Next gap ${esc(hzWhen(gap.from))}`}`;
  } else if (lead.sure) {
    say = [`${name} is clear`, "for 7 days"];
    then = `${left}${warn || `<i>·</i>${forecast.pace === 1 ? "At this pace" : `At ${forecast.pace.toFixed(1)}× pace`}`}`;
  } else {
    say = [`${name} has`, readingAt(lead, forecast.now)];
    then = warn ? warn.replace("<i>·</i>", "") : "No pace forecast yet";
  }
  sayOverview(say, `<button type="button" data-do="switch" title="Switch options">${then}${icon("right", 12)}</button>`, "ready");
}

function paintDecision() {
  const { lead, gap, cover, soon, linked } = leadInfo();
  let say = "No switch needed in the next 4 hours", todo = "tool:" + lead.key, label = "Details";
  if (soon) {
    todo = "switch";
    say = !cover ? "No backup covers this entire gap"
      : linked ? `<b>${esc(cover.brief)}</b> · ${gap.from <= forecast.now ? "now" : esc(hzWhen(gap.from))} – ${gap.to > forecast.now + AHEAD ? "7 days" : esc(hzWhen(gap.to))}`
      : `Use <b>${esc(cover.brief)}</b> ${esc(gapEnd(gap))}`;
    if (linked) label = "Edit";
    else if (cover) [todo, label] = ["cover:" + cover.key, "Preview"];
  } else if (!gap && !lead.sure) {
    say = "The next 4 hours have no forecast yet";
  } else if (forecast.pace !== 1) {
    [todo, label] = ["pace-reset", "Reset"];
  }
  const button = document.getElementById("ovDecision");
  button.dataset.do = todo;
  button.classList.toggle("covered", linked);
  putHtml(button, `${soon && cover ? sizedLogo(cover.key, 19) : icon(soon ? "clock" : !gap && !lead.sure ? "info" : "check", 16)}<span>${say}</span><b>${label}${icon("arrow", 13)}</b>`);
}

/* A rejected key and an old reading both make the forecast above wrong, so they come with it. */
function paintAlerts() {
  const rows = [];
  for (const { prov, summary, key, label } of forecast.tools) {
    if (prov.authError && prov.sourceKey && !state.demo) {
      rows.push(`<div class="ov-alert" data-key="${esc(key)}">${sizedLogo(key, 19)}<span><b>${esc(label)}</b> rejected its API key</span>
        <button type="button" data-recovery-action="update_api_key" data-source-key="${esc(prov.sourceKey)}">Update API key</button></div>`);
    } else if (summary.age?.flagged) {
      rows.push(`<div class="ov-alert" data-key="${esc(key)}" title="In use, but this reading was taken ${esc(summary.age.span)}. A newer one replaces it as soon as it arrives.">${sizedLogo(key, 19)}<span><b>${esc(label)}</b> is on an old reading, taken ${esc(summary.age.span)}</span></div>`);
    }
  }
  const box = document.getElementById("ovAlerts");
  putHtml(box, rows.join(""));
  box.hidden = !rows.length;
}

/* ---- the pace dial ---- */
const dialPoint = (deg, r) => [64 + Math.cos(deg * Math.PI / 180) * r, 64 + Math.sin(deg * Math.PI / 180) * r].map(n => n.toFixed(2));

function paintGauge() {
  // Turning a dial means nothing until some tool's pace has been measured.
  document.getElementById("paceGauge").hidden = !forecast.tools.some(t => t.sure || t.gaps.length);
  const part = (forecast.pace - 0.5) / 1.5;
  const ticks = Array.from({ length: 49 }, (_, i) => {
    const deg = 147 + i * 246 / 48;
    const [x, y] = dialPoint(deg, 58);
    const [X, Y] = dialPoint(deg, i % 4 ? 51 : 47);
    return `<line x1="${x}" y1="${y}" x2="${X}" y2="${Y}"${i <= 48 * part + 1e-6 ? ' class="lit"' : ""} stroke-width="${i % 4 ? 2 : 2.8}"/>`;
  }).join("");
  const [cx, cy] = dialPoint(147 + 246 * part, 41);
  putHtml(document.getElementById("paceArt"), `<g stroke-linecap="round">${ticks}</g><path d="M${dialPoint(147, 41)} A41 41 0 1 1 ${dialPoint(393, 41)}" fill="none" stroke-width="1.6"/><circle cx="${cx}" cy="${cy}" r="4" fill="var(--fuel)" stroke="none"/>`);
  const dial = document.getElementById("paceDial");
  dial.value = String(forecast.pace);
  dial.setAttribute("aria-valuetext", forecast.pace === 1 ? "Your current pace" : `${forecast.pace.toFixed(1)} times your current pace`);
  document.getElementById("paceValue").textContent = forecast.pace.toFixed(1) + "×";
  document.getElementById("paceReset").hidden = forecast.pace === 1;
  document.querySelector('[data-pace-step="-1"]').disabled = forecast.pace <= 0.5;
  document.querySelector('[data-pace-step="1"]').disabled = forecast.pace >= 2;
}

function setPace(value) {
  const next = Math.max(0.5, Math.min(2, Math.round(value * 10) / 10));
  if (next === forecast.pace) return;
  forecast.pace = next;
  paintOverview();
}

/* ---- the timelines ---- */
function laneOrder() {
  const first = tool => tool.gaps[0]?.from ?? Infinity;
  const at = new Map(forecast.tools.map((t, i) => [t, i]));
  return forecast.tools.filter(t => t.limits.length && !t.paused)
    .sort((a, b) => Number(b === forecast.lead) - Number(a === forecast.lead) || first(a) - first(b) || at.get(a) - at.get(b));
}

function trackHtml(tool, length) {
  const end = forecast.now + length;
  const linked = tool === forecast.lead && !!forecast.cover;
  const known = tool.gaps.length || tool.sure;
  const bars = [...tool.gaps.map((g, i) => ({ ...g, cls: linked && !i ? " linked" : "" })), ...tool.partial.map(g => ({ ...g, cls: " is-part" }))]
    .filter(g => g.from < end).map(g => {
      const x = 100 * Math.max(0, g.from - forecast.now) / length;
      const w = 100 * (Math.min(g.to, end) - Math.max(g.from, forecast.now)) / length;
      return `<span class="gap${g.cls}" style="--from:${x.toFixed(2)}%;--width:${w.toFixed(2)}%${x < 1.2 ? ";--from-px:0px" : ""}"><i></i>${g.to < end && w >= 4 ? "<u></u>" : ""}</span>`;
    }).join("");
  return `<span class="runline${known ? "" : " is-unknown"}">${bars}</span>`;
}

function captionHtml(tool, length) {
  const end = forecast.now + length;
  const inside = tool.gaps.filter(g => g.from < end);
  const { cover } = leadInfo();
  if (tool === forecast.lead && forecast.cover && inside.length) {
    const g = inside[0];
    return `<span class="t-mint">${esc(cover.brief)} covers ${g.from <= forecast.now ? "from now" : esc(hzWhen(g.from))}${g.to > forecast.now + AHEAD ? "" : ` – ${esc(hzWhen(g.to))}`}</span>`;
  }
  const g = inside[0];
  const family = tool.partial.find(p => p.from < end);
  if (g || family) {
    const at = g || family;
    const more = g ? inside.length - 1 : tool.partial.filter(p => p.from < end).length - 1;
    return `<span><b>${g ? "Out" : esc(family.name) + " out"} ${at.from <= forecast.now ? "now" : esc(hzWhen(at.from))}</b><span>${esc(gapBack(at))}</span></span>${more ? `<span class="again">+${more} more</span>` : ""}`;
  }
  if (tool.gaps[0]) return `Clear until ${esc(hzWhen(tool.gaps[0].from))}`;
  return tool.sure ? "No gap in the next 7 days" : "No pace forecast yet";
}

/* The scale's names, left to right. One that would touch its neighbour stays off. */
function tickHtml(width) {
  const length = forecast.hours * HZ_HOUR;
  const at = [];
  if (forecast.hours === 4) {
    for (let h = 1; h <= 4; h++) at.push([h * HZ_HOUR, hzClock(forecast.now + h * HZ_HOUR).replace(/\s?[AP]M$/i, ""), 1]);
  } else {
    const start = new Date(forecast.now);
    const day = (n, hour = 0) => new Date(start.getFullYear(), start.getMonth(), start.getDate() + n, hour).getTime() - forecast.now;
    for (let n = 0; day(n) < length; n++) {
      if (n) at.push([day(n), hzDay(day(n) + forecast.now + HZ_HOUR), 2]);
      if (forecast.hours === 36) {
        for (const [hour, twelve, full] of [[6, "6 AM", "06:00"], [12, "Noon", "12:00"], [18, "6 PM", "18:00"]]) at.push([day(n, hour), HZ_TWELVE ? twelve : full, 1]);
      }
    }
  }
  const taken = [[0, 25]];
  const out = [[0, '<span class="at-start" style="left:0">Now</span>']];
  for (const [ms, text] of at.filter(t => t[0] > 0 && t[0] <= length).sort((a, b) => b[2] - a[2] || a[0] - b[0])) {
    const x = ms / length * width;
    const half = text.length * 3.1 + 2;
    const last = x + half > width;
    if (last && x < width - half * 0.6 && forecast.hours !== 4) continue;
    const box = last ? [x - half * 2, x] : [x - half, x + half];
    if (taken.some(([a, b]) => box[0] < b + 5 && box[1] > a - 5)) continue;
    taken.push(box);
    out.push([x, `<span${last ? ' class="at-end"' : ""} style="left:${(100 * ms / length).toFixed(2)}%">${esc(text)}</span>`]);
  }
  return out.sort((a, b) => a[0] - b[0]).map(t => t[1]).join("");
}

function laneHtml(tool, length) {
  const tag = tool.key === state.primaryTool ? "<small>Primary</small>" : "";
  const label = tool.label.length > 22 ? tool.brief : tool.label;
  return `<button type="button" class="provider-lane" data-do="tool:${esc(tool.key)}" data-tool="${esc(tool.key)}" aria-haspopup="dialog">
    <span class="lane-name">${sizedLogo(tool.key, 18, tool.inUse)}<b>${esc(label)}</b>${tool.inUse ? '<span class="sr-only">Active now</span>' : ""}${tag}<span class="reading"></span></span>
    <span class="track">${trackHtml(tool, length)}</span>
    <span class="gap-caption">${captionHtml(tool, length)}</span></button>`;
}

function railHtml(tool, length) {
  return `<div class="railrow" data-tool="${esc(tool.key)}">
    <button type="button" class="list-name" data-do="tool:${esc(tool.key)}" aria-haspopup="dialog" aria-label="${esc(tool.label)}">${sizedLogo(tool.key, 16)}<span>${esc(tool.cell)}</span></button>
    <div class="track">${trackHtml(tool, length)}<input type="range" data-lane-aim min="0" max="${forecast.hours * 60}" step="1" value="0" aria-label="Inspect ${esc(tool.label)}"></div>
    <span class="reading"></span></div>`;
}

function cellHtml(tool) {
  const speeds = { standard: "Standard", fast: "Fast", ultrafast: "Ultrafast" };
  const risk = LIMIT_TAGS[tool.level] || "";
  return `<div class="provider-item" data-key="${esc(tool.key)}" data-tool="${esc(tool.key)}" data-level="${esc(tool.level)}" data-active="${tool.inUse}"${speeds[tool.prov.configuredSpeed] ? ` data-speed="${esc(tool.prov.configuredSpeed)}"` : ""}>
    <button type="button" class="tool provider-row" data-row-key="${esc(tool.key)}" aria-haspopup="dialog" aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown" title="${esc(tool.label)}">
      <span class="tool-top">${sizedLogo(tool.key, 16, tool.inUse).replace("--sz:16px;", "")}<b class="provider-name">${esc(tool.cell)}</b>${tool.inUse ? '<span class="sr-only">Active now</span>' : ""}${risk ? `<span class="sr-only">${esc(risk)}</span>` : ""}<span class="reading"></span></span>
      ${tool.limits.length ? '<span class="bar"><i></i></span>' : ""}
    </button></div>`;
}

function paintLanes() {
  const map = document.getElementById("ovMap");
  const lanes = document.getElementById("ovLanes");
  const length = forecast.hours * HZ_HOUR;
  const order = laneOrder();
  const shown = forecast.all ? order : order.slice(0, LANES);
  const focused = lanes.contains(document.activeElement) ? document.activeElement.closest("[data-tool]").dataset.tool : null;
  map.dataset.hours = String(forecast.hours);
  map.classList.toggle("is-all", forecast.all);
  if (putHtml(lanes, shown.map(t => forecast.all ? railHtml(t, length) : laneHtml(t, length)).join("")) && focused) {
    Array.from(lanes.children).find(el => el.dataset.tool === focused)?.closest("button, .railrow")?.querySelector("button")?.focus({ preventScroll: true });
    if (!lanes.contains(document.activeElement)) Array.from(lanes.children).find(el => el.dataset.tool === focused)?.focus?.({ preventScroll: true });
  }
  document.getElementById("ovAim").max = String(forecast.hours * 60);
  document.querySelectorAll("#ovZoom button").forEach(b => b.setAttribute("aria-pressed", String(Number(b.dataset.hours) === forecast.hours)));
  const all = document.getElementById("ovAll");
  const label = forecast.all ? "Back to the short list" : `Show all ${order.length} timelines`;
  all.hidden = !forecast.all && order.length <= LANES;
  all.setAttribute("aria-pressed", String(forecast.all));
  all.setAttribute("aria-label", label);
  all.title = label;
  putHtml(all, icon(forecast.all ? "diagnostics" : "usage", 15));
  placeTicks();
  return shown;
}

function placeTicks() {
  const width = document.getElementById("ovAxis").clientWidth;
  if (width) putHtml(document.getElementById("ovTicks"), tickHtml(width));
}

/* Tools without a timeline above. They keep their saved order and can be dragged. */
function paintCells(shown) {
  const list = document.getElementById("providerList");
  const cells = forecast.tools.filter(t => !shown.includes(t));
  const parts = cells.map(t => ({ id: t.key, html: cellHtml(t) }));
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.rowKey : null;
  const previous = list._limitsMarkup;
  const sameShape = previous && previous.length === parts.length && list.children.length === parts.length &&
    parts.every((part, i) => part.id === previous[i].id);
  if (!sameShape) {
    list.innerHTML = parts.map(part => part.html).join("");
  } else {
    // Keep untouched tools and their focus mounted on refresh.
    const current = Array.from(list.children);
    parts.forEach((part, i) => { if (part.html !== previous[i].html) current[i].outerHTML = part.html; });
  }
  list._limitsMarkup = parts;
  document.getElementById("moreTools").hidden = !cells.length;
  if (focused && !list.contains(document.activeElement)) {
    Array.from(list.querySelectorAll(".provider-row")).find(el => el.dataset.rowKey === focused)?.focus({ preventScroll: true });
  }
}

/* Every reading on the page at one moment, `minute` minutes ahead. `driver` is the slider being moved. */
function readAt(minute, driver = null) {
  const card = document.getElementById("providersCard");
  const ready = card.dataset.state === "ready";
  if (!ready && card.dataset.state !== "list") return;
  const map = document.getElementById("ovMap");
  const ms = forecast.now + minute * 60000;
  const at = minute ? hzWhen(ms) : "Now";
  map.classList.toggle("explore", ready && minute > 0);
  map.style.setProperty("--position", Math.min(100, minute * 100 / (forecast.hours * 60)).toFixed(3) + "%");
  const readings = new Map(forecast.tools.map(t => [t.key, readingAt(t, ms)]));
  const out = forecast.tools.filter(t => readings.get(t.key) === "Out");
  const report = out.length === 1 ? `${out[0].brief} out` : out.length ? `${out.length} tools out`
    : forecast.tools.some(t => t.limits.length && readings.get(t.key) === "—") ? "None known to be out" : "All clear";
  const aim = document.getElementById("ovAim");
  if (driver !== aim) aim.value = String(minute);
  aim.setAttribute("aria-valuetext", `${at}, ${report}`);
  document.getElementById("providersTitle").textContent = !ready ? "Your tools" : minute ? at : "Availability";
  document.getElementById("peekTime").textContent = minute ? report : forecast.all ? "Balances & status" : "Other tools";
  document.querySelectorAll("#ovPeek button").forEach(b => b.setAttribute("aria-pressed", String(Number(b.dataset.minute) === minute)));
  for (const el of card.querySelectorAll("[data-tool]")) {
    const tool = forecast.tools.find(t => t.key === el.dataset.tool);
    if (!tool) continue;
    const text = readings.get(tool.key);
    const isOut = text === "Out";
    el.querySelector(".reading").textContent = el.classList.contains("provider-lane") ? text : shortReading(text);
    el.classList.toggle("is-out", isOut);
    el.classList.toggle("is-hot", isOut || (!tool.limits.length && /is-soon/.test(tool.summary.tone)));
    const fill = el.querySelector(".bar i");
    if (fill) fill.style.width = readingLevel(text) + "%";
    const input = el.querySelector("[data-lane-aim]");
    if (input) {
      if (driver !== input) input.value = String(minute);
      input.setAttribute("aria-valuetext", `${at}, ${text}`);
    } else if (el.classList.contains("provider-item")) {
      const speed = { standard: "Standard", fast: "Fast", ultrafast: "Ultrafast" }[tool.prov.configuredSpeed];
      el.firstElementChild.setAttribute("aria-label", [tool.label, text === "—" ? "No reading" : text === NOT_ON ? "Not turned on" : text, minute ? at : "", tool.inUse ? "active now" : "",
        LIMIT_TAGS[tool.level] || "", speed ? `${speed} speed` : ""].filter(Boolean).join(", "));
    }
  }
}

/* Everything Overview shows, from the tools last read. The pace dial and a preview only repaint this. */
function paintOverview() {
  forecast.tools.forEach(projectTool);
  forecast.lead = leadTool();
  if (forecast.lead) {
    paintHeadline();
    paintDecision();
    paintGauge();
  } else {
    forecast.cover = "";
    if (forecast.tools.some(t => t.readable)) sayOverview("No plan limits to forecast", "Balances and usage are listed below.", "list");
    else if (state.report?.quotaStatus === "unavailable") sayOverview("No limits right now", "Your usage is still being recorded.", "list");
    else {
      // One that is not turned on will not report a limit, so only the others are worth waiting for.
      const due = forecast.tools.filter(t => t.left !== NOT_ON);
      const names = (due.length ? due : forecast.tools).map(t => t.label);
      if (names.length && !due.length) sayOverview("No limits to show yet", `${esc(names.length > 2 ? "These plan checks are" : names.join(" and ") + (names.length > 1 ? " are" : " is"))} not turned on. <button type="button" class="link-btn" data-do="add-source">Open Sources</button>`, "list");
      else sayOverview("No limits to show yet", `They appear after ${esc(names.length > 2 ? "a tool" : names.join(" or "))} reports one. <button type="button" class="link-btn" data-do="add-source">Add a source</button>`, "list");
    }
  }
  paintAlerts();
  paintCells(forecast.lead ? paintLanes() : []);
  readAt(forecast.cursor);
}

/* The corner pill names the same backup. It only hears about the real forecast: never a pace or a pause tried out here. */
let sharedBackups = "";
function shareBackups() {
  if (!apiHas("share_backups") || forecast.tools.some(t => t.paused)) return;
  const backups = {};
  for (const tool of forecast.tools) {
    const cover = backupsFor(tool, tool.gaps[0])[0];
    if (cover) backups[tool.key] = { key: cover.key, name: cover.brief };
  }
  const sent = JSON.stringify(backups);
  if (sent === sharedBackups) return;
  sharedBackups = sent;
  Promise.resolve(window.pywebview.api.share_backups(backups)).catch(() => { sharedBackups = ""; });
}

/* Called with one entry per tool, in the shown order. */
function renderForecast(tools) {
  forecast.now = Date.now();
  forecast.tools = tools;
  const pace = forecast.pace;
  forecast.pace = 1;
  // The lead is picked at the real pace, so turning the dial never swaps the tool under it.
  tools.forEach(tool => {
    projectTool(tool);
    tool.natural = tool.gaps[0]?.from ?? Infinity;
    tool.paused = isPausedTool(tool.key);
  });
  shareBackups();
  forecast.pace = pace;
  paintOverview();
}

function clearForecast() {
  forecast.tools = [];
  forecast.lead = null;
  forecast.cursor = 0;
  forecast.cover = "";
}

/* Try a backup on the timeline. Nothing is switched: the person does that in the tool itself. */
function previewCover(key) {
  if (!forecast.cover) forecast.before = forecast.hours;
  forecast.cover = key;
  forecast.hours = leadInfo().gap?.from < forecast.now + HOLD ? 4 : 168;
  forecast.all = false;
  forecast.cursor = 0;
  paintOverview();
}

function dropCover() {
  forecast.cover = "";
  forecast.hours = forecast.before || 36;
  forecast.cursor = 0;
  paintOverview();
}

function bindForecast() {
  const card = document.getElementById("providersCard");
  const dial = document.getElementById("paceDial");
  const map = document.getElementById("ovMap");
  const rest = () => readAt(forecast.cursor);
  const isAim = el => el.id === "ovAim" || el.hasAttribute?.("data-lane-aim");

  // Follow the arc when the pointer is on the rim. Drag the number sideways for small steps.
  let turning = null;
  const turn = e => {
    const { cx, cy, rim, x, pace, width } = turning;
    const angle = (Math.atan2(e.clientY - cy, e.clientX - cx) * 180 / Math.PI + 270) % 360 + 90;
    setPace(rim ? 0.5 + 1.5 * Math.max(0, Math.min(1, (angle - 147) / 246)) : pace + (e.clientX - x) / width * 1.5);
  };
  dial.addEventListener("input", () => setPace(Number(dial.value)));
  dial.addEventListener("pointerdown", e => {
    if (e.button !== 0) return;
    e.preventDefault();
    const box = dial.getBoundingClientRect();
    const cx = box.left + box.width / 2, cy = box.top + box.width / 2;
    turning = { id: e.pointerId, cx, cy, x: e.clientX, pace: forecast.pace, width: box.width, rim: Math.hypot(e.clientX - cx, e.clientY - cy) > box.width * 0.26 };
    if (e.isTrusted) dial.setPointerCapture(e.pointerId);
    dial.focus({ preventScroll: true });
    turn(e);
  });
  dial.addEventListener("pointermove", e => { if (turning?.id === e.pointerId) turn(e); });
  for (const end of ["pointerup", "pointercancel", "lostpointercapture"]) dial.addEventListener(end, () => { turning = null; });
  document.getElementById("paceReset").addEventListener("click", () => {
    setPace(1);
    dial.focus({ preventScroll: true });
  });
  document.querySelectorAll("[data-pace-step]").forEach(b => b.addEventListener("click", () => {
    setPace(forecast.pace + 0.1 * Number(b.dataset.paceStep));
    if (b.disabled) dial.focus({ preventScroll: true });
  }));

  document.getElementById("ovZoom").addEventListener("click", e => {
    const hours = Number(e.target.closest("[data-hours]")?.dataset.hours);
    if (!hours) return;
    forecast.hours = hours;
    forecast.cursor = 0;
    paintOverview();
  });
  document.getElementById("ovAll").addEventListener("click", () => {
    forecast.all = !forecast.all;
    paintOverview();
  });
  document.getElementById("ovPeek").addEventListener("click", e => {
    const button = e.target.closest("[data-minute]");
    if (!button) return;
    forecast.cursor = Number(button.dataset.minute);
    readAt(forecast.cursor);
  });

  // Pointing at a timeline reads it there. Pressing keeps that moment until "Now" or Escape.
  map.addEventListener("input", e => {
    if (!isAim(e.target)) return;
    forecast.cursor = Number(e.target.value);
    readAt(forecast.cursor, e.target);
  });
  map.addEventListener("pointermove", e => {
    if (e.pointerType === "touch") return;
    const track = isAim(e.target) ? e.target : e.target.closest(".provider-lane .track");
    if (!track) return;
    const box = track.getBoundingClientRect();
    const minute = Math.round(Math.max(0, Math.min(1, (e.clientX - box.left) / box.width)) * forecast.hours * 60);
    if (e.buttons && isAim(e.target)) return;
    readAt(minute);
  });
  map.addEventListener("click", e => {
    if (!isAim(e.target)) return;
    forecast.cursor = Number(e.target.value);
    readAt(forecast.cursor, e.target);
  });
  map.addEventListener("pointerout", e => { if (isAim(e.target) || e.target.closest(".provider-lane .track")) rest(); });
  map.addEventListener("keydown", e => {
    if (e.key === "Enter" && e.target.hasAttribute("data-lane-aim")) openToolCard(e.target.closest("[data-tool]").dataset.tool);
  });
  card.addEventListener("keydown", e => {
    if (e.key !== "Escape" || !forecast.cursor) return;
    e.preventDefault();
    e.stopPropagation();
    forecast.cursor = 0;
    rest();
  });
  new ResizeObserver(() => requestAnimationFrame(placeTicks)).observe(document.getElementById("ovAxis"));
}

/* ---- today's money, one line at the bottom of Overview ---- */
function paintCashStrip(data) {
  const strip = document.getElementById("cashStrip");
  const today = data?.today || (data?.period === "today" ? data : null);
  const shown = today || data;
  const total = shown?.total || {};
  const spent = finiteOrNull(total.valueUsd);
  const tokens = finiteOrNull(total.tokens) || 0;
  strip.hidden = !data || data.scope === "unavailable" || !(spent > 0 || tokens > 0 || (today && reportHasTools()));
  if (strip.hidden) return;
  strip.dataset.period = today ? "today" : data.period || state.period;
  const words = { today: "today", week: "in the last 7 days", month: "this month", all: "all time" }[strip.dataset.period] || "";
  document.getElementById("cashValue").textContent = spent > 0 || !(tokens > 0)
    ? fmtMoney(spent || 0) + (total.complete === false ? "+" : "") : `${fmtTokens(tokens)} tokens`;
  document.getElementById("cashLabel").textContent = words;
  strip.title = "API value " + words + ". Open Spend.";
  const series = getSeriesPoints(shown);
  const step = Math.max(1, Math.ceil(series.length / 24));
  const bars = [];
  for (let i = 0; i < series.length; i += step) {
    bars.push(series.slice(i, i + step).reduce((n, p) => n + Math.max(0, Number((spent !== null ? p.bucketUsd : p.tokens) || 0)), 0));
  }
  const top = Math.max(0, ...bars);
  putHtml(document.getElementById("cashBars"), top > 0 ? bars.map(v => `<i style="height:${Math.max(5, v / top * 100).toFixed(1)}%"></i>`).join("") : "");
}
document.getElementById("cashStrip").addEventListener("click", () => {
  const period = document.getElementById("cashStrip").dataset.period;
  if (state.tool !== "all") setH9Tool("all");
  if (state.period !== period || isMoreWindowActive()) document.querySelector(`#periodBar [data-period="${period}"]`)?.click();
  switchReportView("spend");
});
