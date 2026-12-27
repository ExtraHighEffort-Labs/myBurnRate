/* The public image receives a fixed numeric projection, never the private rankings. */
function wlWeek(r) {
  const c = r.current;
  const a = r.ledger;
  const b = r.previousLedger;
  const bill = (x,k) => x[k] == null ? "—" : (k === "billed" && x.partial ? "≥" : "") + fmtMoney(x[k]);
  const extra = [["Accrued plan fees",bill(a,"fees"),wlDiff(a,b,"fees",fmtMoney)],
    ["Reported charges",bill(a,"billed"),wlDiff(a,b,"billed",fmtMoney,a.partial || b.partial)]];
  const title = `<div class="wl-between">${wlButton("prev","‹",false,'aria-label="Earlier week" ' + (work.offset <= -12 ? "disabled" : ""))}
    <b>${esc(wlSpan(r))}</b>${wlButton("next","›",false,'aria-label="Later week" ' + (work.offset === 0 ? "disabled" : ""))}</div>`;
  const top = [["project","Projects"],["agent","Agent sessions"],["provider","Providers / tools"]].map(([key,label]) =>
    `<details><summary>${label}</summary>${r.groups[key].map(x => datum(x.name,wlMoney(x) + " · " + wlMarked(x) + " tokens")).join("") || wlNote("No attributed usage.")}</details>`).join("");
  const unusual = r.unusual.map(u => wlNote(wlDate(u.date) + " reached " + u.factor.toFixed(1) + "× last week’s median active day. " +
    u.tool + " accounted for " + wlPct(u.share) + " of recorded tokens.",true)).join("");
  const utilization = r.utilization.map(w => datum((w.label || w.provider) + " · " + w.limit,wlPct(w.peak))).join("");
  const drivers = (r.drivers || []).map(d => datum((d.group === "project" ? "Project · " : "Provider · ") + d.name,
    (d.delta>0 ? "+" : "−") + fmtTokens(Math.abs(d.delta)) + " tokens")).join("");
  const coverage = [
    c.unpriced && c.unpriced.toLocaleString() + " events without API rates",
    c.unassigned && "Some sessions could not be identified",
    c.lateEvents && c.lateEvents.toLocaleString() + " events recorded or revised more than a day later"
  ].filter(Boolean);
  const options = work.share;
  return title +
    (c.events ? `<div class="wl-box"><h2 class="verdict">${esc(wlMarked(c))} tokens</h2>
      ${wlNote(wlMoney(c) + " API equivalent · " + (c.sessions || "No attributed") + " sessions")}</div>` : wlNote("No usage recorded during this week.")) +
    wlNote("Changes compare the previous Monday–Sunday. ≥ marks a subtotal. Missing data stays blank.") +
    wlCompare(c,r.previous,extra) +
    (coverage.length ? wlNote(coverage.join(" · ") + ". Events count on the day of use.",true) : "") +
    wlNote("Published rates estimate API value. Reported charges include only complete provider billing periods. Fees accrue from saved plans.") +
    (c.events ? wlTrend(r) + `<h3>Highest API value</h3>${top}` : "") +
    (drivers ? `<h3>Largest changes</h3>${drivers}${wlNote("Compared across both weeks using complete token counts. These groups overlap.")}` : "") +
    `<h3>What stood out</h3>${unusual || wlNote(r.baselineDays < 4
      ? "Only " + r.baselineDays + " prior days had complete token counts. A comparison needs 4."
      : "No comparable day reached twice the prior median.")}
    <details><summary>Peak measured utilization</summary>${utilization || wlNote("No comparable account readings.")}
    ${wlNote("Highest recorded percentage per window. A low peak alone cannot establish waste.")}</details>
    ${r.tips.length ? `<h3>Next steps</h3>${r.tips.map(t => wlNote(t)).join("")}` : ""}
    ${c.events ? `<h3 id="wlShare" tabindex="-1">Share a snapshot</h3>
    <div class="wl-fields">${wlPick("metric","Headline",[["tokens","Tokens"],["usd","API value"],["sessions","Sessions"]],options.metric)}
      ${wlPick("tone","Accent",[["fuel","Cobalt"],["mint","Mint"],["ember","Ember"]],options.tone)}
      ${wlPick("shape","Format",[["wide","Landscape"],["square","Square"]],options.shape)}
      <label class="wl-check"><input type="checkbox" name="cache" ${options.cache ? "checked" : ""}>Cache reuse</label></div>
    <canvas id="wlPreview" role="img"></canvas>
    ${wlNote("Only the preview is copied. Names, projects, plan prices and identifiers stay private.")}
    <div class="actions">${wlButton("copy","Copy image",true)}</div><p id="wlCopyResult" role="status"></p>` : ""}`;
}

function wlCustomize(el) {
  if (!Object.hasOwn(work.share,el.name)) return;
  work.share[el.name] = el.type === "checkbox" ? el.checked : el.value;
  paintWeekPreview();
}

function paintWeekPreview() {
  const canvas = wl("Preview");
  if (!canvas) return;
  const r = work.report;
  const c = r.current;
  const { metric, tone, shape, cache } = work.share;
  const headline = metric === "usd" ? wlMoney(c) : metric === "sessions" ? (c.sessions ? String(c.sessions) : "—") : wlMarked(c);
  const label = metric === "usd" ? "estimated API equivalent" : metric === "sessions" ? "recorded sessions" : "recorded tokens";
  const available = headline !== "—";
  workRoot().querySelector('[data-wl="copy"]').disabled = !available;
  wl("CopyResult").textContent = available ? "" : "This metric is unavailable. Choose another headline.";
  const details = [cache && c.cachePct != null ? wlPct(c.cachePct) + " cache reuse" : "", r.demo ? "Sample data" :
    r.scope === "all-computers" ? "All computers" : "One computer"].filter(Boolean).join("  ·  ");
  const days = r.days.slice(-7).map(d => d.tokens);
  const range = r.from.slice(0,4) === r.through.slice(0,4) ? wlSpan(r) + ", " + r.through.slice(0,4) : r.from + " – " + r.through;
  canvas.setAttribute("aria-label", [range,headline,label,details,"Daily token activity"].join(" · "));
  drawWorkloadCard(canvas,{ headline,label,details,days,range,tone,square:shape === "square" });
}

function drawWorkloadCard(canvas, {headline,label,details,days,range,tone,square}) {
  const style = getComputedStyle(document.documentElement);
  const token = name => style.getPropertyValue("--" + name).trim();
  const accent = token(tone === "fuel" ? "accent" : tone);
  const ink = token("ink");
  const secondary = token("ink-secondary");
  const w = canvas.width = 1200;
  const h = canvas.height = square ? 1200 : 630;
  const x = canvas.getContext("2d");
  const text = (s,left,y,size,weight,color,max) => {
    x.font = weight + " " + size + "px " + token("font");
    x.fillStyle = color;
    x.fillText(s,left,y,max);
  };
  const round = (left,top,width,height,radius,fill) => {
    x.fillStyle = fill; x.beginPath();
    if (x.roundRect) x.roundRect(left,top,width,height,radius);
    else x.rect(left,top,width,height);
    x.fill();
  };
  const bg = x.createLinearGradient(0,0,w,h);
  bg.addColorStop(0,token("bg-canvas")); bg.addColorStop(1,token("press"));
  x.fillStyle = bg; x.fillRect(0,0,w,h);
  x.save(); x.globalAlpha = 0.09;
  for (let i=0; i<7; i++) {
    x.strokeStyle = accent; x.lineWidth = 3; x.beginPath();
    x.arc(w+100,0,205+i*40,0,Math.PI*2); x.stroke();
  }
  x.restore();
  round(72,70,48,48,14,accent);
  text("↗",81,106,33,700,token("bg-canvas"),32);
  text("myBurnRate",140,105,34,700,ink,410);
  x.textAlign = "right"; text(range,w-72,105,27,560,secondary,535); x.textAlign = "left";
  text(headline,68,square ? 355 : 317,square ? 150 : 118,760,ink,square ? 1060 : 575);
  text(label,76,square ? 424 : 383,37,540,accent,575);
  const base = square ? 917 : 395;
  const left = square ? 76 : 680;
  const step = square ? 151 : 65;
  const high = Math.max(1,...days);
  days.forEach((v,i) => {
    const height = square ? 300 : 172;
    const width = step * 0.74;
    const xx = left + i*step;
    round(xx,base-height,width,height,11,token("rail"));
    if (v != null) {
      const amount = Math.max(4,height*v/high);
      round(xx,base-amount,width,amount,11,accent);
    }
    x.textAlign = "center";
    text("MTWTFSS"[i],xx+width/2,base+40,22,600,secondary,width);
    x.textAlign = "left";
  });
  text("DAILY TOKENS",left,base-(square ? 344 : 200),20,650,secondary,350);
  round(76,h-137,w-152,2,0,token("rail"));
  text(details,76,h-69,27,540,secondary,820);
  x.textAlign = "right"; text("WEEKLY",w-76,h-69,24,700,accent,210);
}

async function copyWeekPreview(button) {
  const canvas = wl("Preview");
  const status = wl("CopyResult");
  if (!canvas || work.report.machine !== wlMachine("week")) return;
  button.disabled = true;
  try {
    const res = await window.pywebview.api.copy_image_to_clipboard(canvas.toDataURL("image/png"));
    status.textContent = res?.ok ? "Image copied." : "Could not copy the image.";
  } catch { status.textContent = "Clipboard unavailable."; }
  finally { if (button.isConnected) button.disabled = false; }
}
