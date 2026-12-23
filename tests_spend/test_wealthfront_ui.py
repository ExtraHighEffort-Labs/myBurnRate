"""Headless-Chrome harness for the native Wealthfront page (spend_app/wealthfront_ui.html).

The page talks to Python only through ``window.pywebview.api``; the harness injects a stub
of that bridge ahead of the page, loads the page the way the host does (``load_ui_html``
plus the saved-theme rewrite) and lets a probe script report back through ``document.title``.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from spend_app.native_desktop import DemoClient, demo_hud, demo_hud_usage
from spend_app.wealthfront.theme import DARK_BACKGROUND, LIGHT_BACKGROUND
from spend_app.wealthfront_window import load_ui_html, merge_provider_entries
from tests_spend.browser_runtime import (
    CHROME,
    _probe,
    base_chrome_flags,
    cdp_dump_dom,
    run_chrome_command,
)

THEME_ATTR = 'data-theme-pref="system"'
REDUCE_MEDIA = "@media (prefers-reduced-motion: reduce)"


def demo_report(period: str = "today") -> dict:
    report = DemoClient().snapshot(period, "all")
    report["providers"] = merge_provider_entries(
        report,
        hud=demo_hud(),
        hud_usage=demo_hud_usage(),
        today_report=report,
        week_report=report,
    )
    return report


def empty_report() -> dict:
    report = demo_report()
    report["providers"] = []
    report["tools"] = []
    report["total"] = {"valueUsd": 0, "tokens": 0, "events": 0, "complete": True}
    return report


DEFAULT_INIT = {
    "period": "today",
    "topmost": False,
    "autoFade": True,
    "idleOpacity": 0.38,
    "providerOrder": [],
    "demo": True,
    "theme": "system",
    "closeToTray": True,
    "lowQuotaAlerts": False,
    "trayAvailable": True,
    "version": "0.5.4",
    "update": {"kind": "installer", "current": "0.5.4", "canAutoUpdate": True},
}

DEFAULT_ONBOARDING = {
    "ok": True,
    "tools": [
        {
            "source": "claude-code",
            "name": "Claude Code",
            "brand": "claude",
            "detected": True,
            "active": True,
            "detail": "Reading ~/.claude sessions",
        },
        {
            "source": "codex",
            "name": "Codex",
            "brand": "codex",
            "detected": True,
            "active": False,
            "detail": "Installed on this computer",
        },
        {
            "source": "opencode",
            "name": "OpenCode",
            "brand": "opencode",
            "detected": False,
            "active": False,
            "detail": "",
        },
    ],
    "apiSources": [
        {
            "source": "openrouter",
            "name": "OpenRouter",
            "brand": "openrouter",
            "connected": False,
            "credentialHelp": "Paste an OpenRouter management key",
            "revision": 3,
        },
        {
            "source": "deepseek",
            "name": "DeepSeek",
            "brand": "deepseek",
            "connected": False,
            "credentialHelp": "Paste a DeepSeek API key",
            "revision": 1,
        },
    ],
    "hubConnected": False,
}

# Stands in for the DesktopBridge. ``api_js`` runs with ``api`` in scope so a test can add,
# replace or delete methods before the page boots.
STUB = """<script>
window.__calls = [];
/* Pin the media queries the page reads so no test depends on the OS this runs on (a CI runner with
   animations off reports prefers-reduced-motion: reduce; a developer machine may be in dark mode). */
(function () {
  var ENV = %(env)s;
  var real = window.matchMedia.bind(window);
  function fake(q, matches) {
    return { matches: matches, media: q, onchange: null, addEventListener: function () {}, removeEventListener: function () {},
             addListener: function () {}, removeListener: function () {}, dispatchEvent: function () { return false; } };
  }
  window.matchMedia = function (q) {
    var s = String(q);
    if (ENV.reduce !== null && /prefers-reduced-motion/.test(s)) return fake(s, /: *reduce/.test(s) ? ENV.reduce : !ENV.reduce);
    if (ENV.dark !== null && /prefers-color-scheme/.test(s)) return fake(s, /: *dark/.test(s) ? ENV.dark : !ENV.dark);
    if (/forced-colors/.test(s)) return fake(s, !/: *active/.test(s));
    if (/prefers-contrast/.test(s)) return fake(s, /: *no-preference/.test(s));
    return real(q);
  };
})();
(function () {
  var REPORT = %(report)s, INIT = %(init)s, ONB = %(onboarding)s, SETTINGS = %(settings)s;
  var api = {
    get_initial_state: async function () { return INIT; },
    fetch_usage: async function () { return { ok: true, report: REPORT }; },
    get_settings_data: async function () { return SETTINGS; },
    save_provider_order: async function (o) { window.__calls.push(["save_provider_order", o]); return { ok: true }; },
    save_period: async function () { return { ok: true }; },
    set_ui_busy: function () {},
    set_topmost: async function (v) { return { ok: true }; },
    set_theme: async function (t) { window.__calls.push(["set_theme", t]); return { ok: true, theme: t }; },
    publish_effective_theme: async function (d) { window.__calls.push(["publish_effective_theme", d]); return { ok: true }; },
    set_close_to_tray: async function (v) { window.__calls.push(["set_close_to_tray", v]); return { ok: true, closeToTray: v }; },
    set_low_quota_alerts: async function (v) { window.__calls.push(["set_low_quota_alerts", v]); return { ok: true, lowQuotaAlerts: v }; },
    quit_app: function () { window.__calls.push(["quit_app"]); },
    close_window: function () { window.__calls.push(["close_window"]); },
    minimize_window: function () {},
    check_for_update: async function () {
      return { ok: true, current: "0.5.4", available: true, version: "0.6.0", notes: "Dark theme, tray, onboarding.",
               pageUrl: "https://example.invalid/download", canInstall: true };
    },
    install_update: async function () { return { ok: true, restarting: true }; },
    connect_source: async function (s, isApi, key, rev) {
      window.__calls.push(["connect_source", s, isApi, key, rev]);
      return { ok: false, error: "Key rejected by the provider." };
    }
  };
  if (ONB !== null) api.get_onboarding_data = async function () { return ONB; };
  %(api_js)s
  window.pywebview = { api: api };
})();
</script>"""


def build_page(
    *,
    pref: str = "light",
    report: dict | None = None,
    init: dict | None = None,
    onboarding: dict | None = DEFAULT_ONBOARDING,
    settings: dict | None = None,
    api_js: str = "",
    probe: str = "",
    extra_css: str = "",
    motion: str | None = "no-preference",
    color_scheme: str | None = "light",
) -> str:
    """The page as the host serves it, with the environment pinned.

    ``motion`` is "no-preference" or "reduce" (both the JS media queries and the stylesheet's
    reduced-motion block follow it, whatever the OS says), or ``None`` to leave it to the browser.
    ``color_scheme`` ("light" or "dark") is what ``prefers-color-scheme`` reports; ``None`` leaves it alone.
    """
    html = load_ui_html()
    assert html.count(THEME_ATTR) == 1, "theme attribute must appear exactly once"
    assert html.count(REDUCE_MEDIA) == 1, (
        "the reduced-motion block must exist exactly once"
    )
    if motion == "no-preference":
        html = html.replace(REDUCE_MEDIA, "@media not all", 1)
    elif motion == "reduce":
        html = html.replace(REDUCE_MEDIA, "@media all", 1)
    env = {
        "reduce": None if motion is None else motion == "reduce",
        "dark": None if color_scheme is None else color_scheme == "dark",
    }
    html = html.replace(THEME_ATTR, f'data-theme-pref="{pref}"', 1)
    stub = STUB % {
        "report": json.dumps(report if report is not None else demo_report()),
        "init": json.dumps(
            {**DEFAULT_INIT, **(init or {}), "theme": (init or {}).get("theme", pref)}
        ),
        "onboarding": json.dumps(onboarding),
        "settings": json.dumps(
            settings
            or {
                "ok": True,
                "connections": [],
                "machines": [],
                "setup": {},
                "hubAvailable": False,
            }
        ),
        "api_js": api_js,
        "env": json.dumps(env),
    }
    html = html.replace("<head>", "<head>" + stub, 1)
    tail = ""
    if extra_css:
        tail += f"<style>{extra_css}</style>"
    if probe:
        tail += (
            f"<script>{PROBE_PRELUDE}\n(async function () {{\n{probe}\n}})();</script>"
        )
    return html.replace("</body>", tail + "</body>")


PROBE_PRELUDE = """
const wait = (ms) => new Promise(r => setTimeout(r, ms));
async function until(fn, tries = 200) { for (let i = 0; i < tries; i++) { if (fn()) return true; await wait(10); } return false; }
function report(obj) { const top = window.parent || window; top.document.title = "PROBE:" + JSON.stringify(obj); }
function setWidth(px) { const f = window.parent.document.getElementById("f"); f.style.width = px + "px"; return wait(60); }
function lum(c) { const [r, g, b] = c.map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; }
function parseColor(s) {
  const m = s.match(/rgba?\\(([^)]+)\\)/);
  if (m) { const p = m[1].split(/[ ,\\/]+/).filter(Boolean).map(Number); return { rgb: p.slice(0, 3), a: p.length > 3 ? p[3] : 1 }; }
  const c = document.createElement("canvas"); c.width = c.height = 1; const x = c.getContext("2d");
  x.fillStyle = s; x.fillRect(0, 0, 1, 1); const d = x.getImageData(0, 0, 1, 1).data;
  return { rgb: [d[0], d[1], d[2]], a: d[3] / 255 };
}
function contrast(fg, bg) { const a = lum(fg), b = lum(bg); return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); }
function over(top, under) { const a = top.a; return { rgb: top.rgb.map((v, i) => v * a + under.rgb[i] * (1 - a)), a: 1 }; }
// Effective background colour behind an element: walk up compositing translucent layers.
function backdrop(el) {
  const stack = [];
  for (let n = el; n; n = n.parentElement) {
    const c = parseColor(getComputedStyle(n).backgroundColor);
    if (c.a > 0) { stack.push(c); if (c.a >= 1) break; }
  }
  let base = { rgb: [255, 255, 255], a: 1 };
  for (let i = stack.length - 1; i >= 0; i--) base = over(stack[i], base);
  return base;
}
function textContrast(el) {
  const bg = backdrop(el);
  const fg = parseColor(getComputedStyle(el).color);
  return contrast(over(fg, bg).rgb, bg.rgb);
}
function smallText() {
  const out = [];
  document.querySelectorAll("body *").forEach(el => {
    if (el.closest("svg")) return;
    const own = Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim());
    if (!own) return;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") return;
    const fs = parseFloat(cs.fontSize);
    if (fs < 10.5) out.push((el.className || el.tagName) + ":" + fs);
  });
  return out;
}
"""


def run_chrome(
    html: str,
    width: int,
    tmp: Path,
    *,
    height: int = 900,
    flags: tuple[str, ...] = (),
    screenshot: Path | None = None,
    name: str = "page",
    budget_ms: int = 8000,
) -> str:
    """Serve ``html`` inside a ``width`` x ``height`` iframe (headless Chrome will not go below
    ~500px wide on its own) and return the dumped DOM, or take a screenshot of the wrapper."""
    wrapper = (
        '<!doctype html><html><body style="margin:0;background:#888">'
        f'<iframe id="f" src="/ui" style="border:0;display:block;width:{width}px;height:{height}px"></iframe>'
        "</body></html>"
    ).encode()
    ui = html.encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            body = ui if self.path.startswith("/ui") else wrapper
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    ).start()
    tmp.mkdir(parents=True, exist_ok=True)
    extra_flags = os.environ.get("BURNRATE_TEST_CHROME_FLAGS", "").split()
    try:
        if screenshot is None and not flags and not extra_flags:
            return cdp_dump_dom(
                f"http://127.0.0.1:{server.server_port}/",
                max(width, 500),
                height,
                budget_ms,
            )
        profile = Path(tempfile.mkdtemp(prefix="p", dir=tmp))
        cmd = [
            *base_chrome_flags(profile, max(width, 500), height, budget_ms),
            "--force-device-scale-factor=1",
            "--lang=en-US",
            "--disable-features=ForcedColors,Translate,OptimizationHints,MediaRouter",
            # BURNRATE_TEST_CHROME_FLAGS imitates an unfriendly host (for example
            # --force-prefers-reduced-motion); the pinned page must not care.
            *extra_flags,
            *flags,
        ]
        if screenshot is not None:
            cmd.append(f"--screenshot={screenshot}")
        else:
            cmd.append("--dump-dom")
        cmd.append(f"http://127.0.0.1:{server.server_port}/")
        returncode, out, stderr = run_chrome_command(cmd, tmp, timeout=60)
    finally:
        server.shutdown()
        server.server_close()
    if screenshot is None and "PROBE:" not in out and returncode != 0:
        raise AssertionError(
            f"chrome failed rc={returncode} stderr={stderr[-1500:]}"
        )
    return out


def probe(html: str, width: int, tmp: Path, **kw) -> dict:
    return _probe(run_chrome(html, width, tmp, **kw))


# ----------------------------------------------------------------------------- tests

import re
import shutil

import pytest

UI_HTML = Path(__file__).resolve().parents[1] / "spend_app" / "wealthfront_ui.html"
FAST = "*{animation:none!important;transition:none!important}"
needs_chrome = pytest.mark.skipif(
    not CHROME.exists(), reason="Google Chrome is needed for native UI evidence"
)
browser = pytest.mark.browser


def _source() -> str:
    return UI_HTML.read_text(encoding="utf-8")


def _block(text: str, start: str) -> tuple[int, int]:
    a = text.index(start)
    return a, text.index("\n}\n", a) + 3


def _outside_token_blocks(text: str) -> str:
    """The page with the two token tables and the brand palette table removed."""
    # The glass token tables (opt-in, html[data-glass="on"]) hold their own literal colours.
    for start in (
        ":root {",
        'html[data-theme="dark"] {',
        'html[data-glass="on"] {',
        'html[data-glass="on"][data-theme="dark"] {',
    ):
        a, b = _block(text, start)
        text = text[:a] + text[b:]
    a = text.index("const MONO = ")
    b = text.index("\n};\n", text.index("const BRAND_STYLES")) + 4
    return text[:a] + text[b:]


# ---- static checks ----------------------------------------------------------------


def test_theme_attribute_is_unique_and_scripts_parse(tmp_path):
    text = _source()
    assert text.count(THEME_ATTR) == 1
    assert re.search(r'<html lang="en" data-theme-pref="system" data-glass="off">', text)
    # The pre-paint theme script must run before the stylesheet is parsed.
    assert text.index("burnrateTheme") < text.index("<style>")
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is needed for the inline script syntax check")
    for i, script in enumerate(re.findall(r"<script>(.*?)</script>", text, re.DOTALL)):
        path = tmp_path / f"inline{i}.js"
        path.write_text(script, encoding="utf-8")
        result = subprocess.run(
            [node, "--check", str(path)], capture_output=True, text=True, check=False
        )
        assert result.returncode == 0, result.stderr


def test_no_literal_colours_outside_token_tables():
    rest = _outside_token_blocks(_source())
    hexes = re.findall(r"(?<![&\w])#[0-9a-fA-F]{3,8}\b", rest)
    assert hexes == [], f"un-tokenised hex colours: {hexes[:12]}"
    functions = re.findall(r"\b(?:rgba?|hsla?)\(", rest)
    assert functions == [], "un-tokenised rgb()/hsl() colours"
    named = re.findall(
        r":\s*(?:white|black|red|blue|green|gray|grey|orange|purple)\s*[;}\"']", rest
    )
    assert named == []


def test_dark_tokens_override_only_defined_tokens_and_cover_surfaces():
    text = _source()
    root = dict(
        re.findall(r"(--[\w-]+):\s*([^;]+);", text[slice(*_block(text, ":root {"))])
    )
    dark = dict(
        re.findall(
            r"(--[\w-]+):\s*([^;]+);",
            text[slice(*_block(text, 'html[data-theme="dark"] {'))],
        )
    )
    assert set(dark) <= set(root), sorted(set(dark) - set(root))
    for token in (
        "--fuel",
        "--rail",
        "--ember",
        "--line",
        "--press",
        "--bg-canvas",
        "--surface",
        "--surface-subtle",
        "--ink",
        "--ink-secondary",
        "--ink-tertiary",
        "--accent",
        "--accent-soft",
        "--on-accent",
        "--mint",
        "--warn",
        "--danger",
        "--border",
        "--row-hover",
        "--track",
        "--switch-off",
        "--toast-bg",
    ):
        assert token in dark, token
    assert (
        dark["--bg-canvas"].strip() == DARK_BACKGROUND.lower()
    )  # the host paints its native window with this hex
    assert root["--bg-canvas"].strip() == LIGHT_BACKGROUND.lower()
    used = set(re.findall(r"var\((--[\w-]+)", text))
    # Glass-only tokens live in the opt-in html[data-glass="on"] tables, not in :root.
    glass = set(
        re.findall(
            r"(--(?:glass-[\w-]+|dock-bg)):",
            text[slice(*_block(text, 'html[data-glass="on"] {'))]
            + text[slice(*_block(text, 'html[data-glass="on"][data-theme="dark"] {'))],
        )
    )
    assert used <= set(root) | glass | {
        # A brand's colour on a light and on a dark background, and the size of its mark.
        "--bl",
        "--bd",
        "--sz",
        # Set by a rule or the script beside the markup: positions on the timeline, and where a dragged row would land.
        "--from",
        "--from-px",
        "--width",
        "--left",
        "--right",
        "--position",
        "--pad",
        "--drop-x",
        "--drop-h",
    }, sorted(used - set(root))


def test_no_font_size_below_the_floor_in_source():
    sizes = [float(v) for v in re.findall(r"font-size:\s*([\d.]+)px", _source())]
    assert sizes and min(sizes) >= 10.5, sorted(set(sizes))[:5]


# ---- browser checks ---------------------------------------------------------------

CONTRAST_PROBE = """
await until(() => document.querySelector('.provider-row'));
const pairs = {
  headline: '#ovSay span', ink_on_surface: '.provider-name', reading: '.tool .reading', caption: '.gap-caption',
  tertiary: '#ovTicks span', family_out: '#ovThen .t-warn',
};
const spend = {
  amount: '#heroValue', eyebrow: '#heroEyebrow', period: '.period-pill.active', period_off: '.period-pill:not(.active)',
  chart_axis: '#chartAxisStart', entry: '#breakdown .entry b', entry_note: '#breakdown .entry small, #breakdown .entry .entry-sub, #breakdown .entry span:last-child',
  what_if: '#whatIfNote', summary: '.summary-label',
};
const out = {};
const measure = map => { for (const [k, sel] of Object.entries(map)) { const el = document.querySelector(sel); out[k] = el ? textContrast(el) : null; } };
measure(pairs);
openToolCard('claude-code');
measure({ card_sub: '#sheet .dialog-head small', card_reset: '#sheet .meter-row span', card_datum: '#sheet .usage-line span' });
closeCard();
switchReportView('spend');
document.querySelector('#breakdownTabs [data-group="details"]').click();
await until(() => document.getElementById('heroSummary').offsetParent);
measure(spend);
await openSettings('general'); await wait(50);
for (const [k, sel] of Object.entries({ done_btn: '#settingsDoneBtn', active_tab: '.sheet-tab.active', pill: '.btn-secondary.active',
    meta: '.source-meta', name: '.source-name', quit: '.btn-danger-quiet', update_meta: '.update-block .source-meta' })) {
  const el = document.querySelector(sel); out[k] = el ? textContrast(el) : null;
}
out.theme = document.documentElement.dataset.theme;
out.canvas = getComputedStyle(document.documentElement).backgroundColor;
report(out);
"""


@needs_chrome
@browser
def test_dark_theme_text_meets_aa_contrast(tmp_path):
    html = build_page(pref="dark", probe=CONTRAST_PROBE, extra_css=FAST)
    result = probe(html, 380, tmp_path, height=700)
    assert result["theme"] == "dark"
    assert result["canvas"] == "rgb(18, 23, 32)"
    required = (
        "headline",
        "ink_on_surface",
        "reading",
        "caption",
        "tertiary",
        "card_sub",
        "card_reset",
        "card_datum",
        "amount",
        "eyebrow",
        "period",
        "period_off",
        "chart_axis",
        "what_if",
        "summary",
        "done_btn",
        "active_tab",
        "pill",
        "meta",
        "name",
        "quit",
    )
    for key in required:
        assert result[key] is not None, f"no element for {key}"
        assert result[key] >= 4.5, (key, result[key])
    assert result["family_out"] is None or result["family_out"] >= 4.5


FONT_PROBE = """
await until(() => document.querySelector('.provider-row'));
const settled = () => until(() => !usageInFlight && !state.h9InFlight);
const out = {};
out.main = smallText();
out.cards = [];
for (const p of state.report.providers) {
  openToolCard(p.key);
  document.querySelectorAll('#sheet details').forEach(d => { d.open = true; });
  out.cards.push(...smallText());
}
out.opened = state.report.providers.length;
closeCard();
for (const view of ['spend', 'plans']) { switchReportView(view); await settled(); out[view] = smallText(); }
for (const tab of ['sources', 'computers', 'general']) {
  await openSettings(tab); await wait(80);
  if (tab === 'sources') { toggleSourceEdit('openrouter'); await wait(30); }
  if (tab === 'general') { await checkForUpdates(); await wait(30); }
  out[tab] = smallText();
}
out.sheetNodes = document.querySelectorAll('#sheetBody *').length;
report(out);
"""

SETTINGS_FIXTURE = {
    "ok": True,
    "connections": [
        {
            "source": "openrouter",
            "name": "OpenRouter balance",
            "kind": "api",
            "state": "connected",
            "detail": "Prepaid credits connected",
            "revision": 2,
        },
        {
            "source": "claude-code",
            "name": "Claude Code",
            "kind": "local",
            "state": "receiving_usage",
            "location": "C:/Users/me/.claude",
            "revision": 1,
        },
    ],
    "machines": [
        {"id": "pc", "name": "Desk PC", "online": True},
        {"id": "lt", "name": "Laptop", "online": False},
    ],
    "setup": {
        "account": {"username": "me"},
        "spokeConfig": {
            "enabled": True,
            "hubConfigured": True,
            "lastSyncError": "Timed out",
        },
        "computerName": "Desk PC",
    },
    "hubAvailable": True,
}


@needs_chrome
@browser
def test_no_computed_font_size_below_10_5px(tmp_path):
    html = build_page(
        pref="dark",
        probe=FONT_PROBE,
        extra_css=FAST,
        settings=SETTINGS_FIXTURE,
        init={"demo": False},
    )
    result = probe(html, 380, tmp_path, height=800)
    assert result["opened"] >= 3
    assert result["sheetNodes"] > 20
    for scene in ("main", "cards", "spend", "plans", "sources", "computers", "general"):
        assert result[scene] == [], (scene, result[scene][:8])


ONBOARDING_FONT_PROBE = """
await until(() => document.querySelector('.ob-group'));
const out = { ready: smallText() };
document.querySelector('[data-ob-toggle=openrouter]').click();
document.getElementById('obKey_openrouter').value = 'sk-test';
await connectOnboardingSource('openrouter');
await wait(30);
out.expanded = smallText();
out.error = !!document.querySelector('.ob-error');
report(out);
"""


@needs_chrome
@browser
def test_onboarding_has_no_small_text_and_shows_inline_error(tmp_path):
    html = build_page(
        pref="dark", report=empty_report(), probe=ONBOARDING_FONT_PROBE, extra_css=FAST
    )
    result = probe(html, 380, tmp_path, height=900)
    assert result["ready"] == [] and result["expanded"] == []
    assert result["error"] is True


ONBOARDING_PROBE = """
await until(() => document.querySelector('.ob-group'));
const out = {};
out.title = document.querySelector('.ob-title').textContent;
out.titles = document.getElementById('providersHead').checkVisibility();
out.restingParts = ['ovAxis', 'ovZoom', 'paceGauge', 'ovDecision'].filter(id => document.getElementById(id).checkVisibility()).length + document.getElementById('ovSay').textContent;
out.groups = [...document.querySelectorAll('.ob-label span:first-child')].map(e => e.textContent);
out.tools = [...document.querySelectorAll('.ob-item')].slice(0, 3).map(e => [
  e.querySelector('.source-name').textContent, e.querySelector('.state-badge')?.textContent.trim() ?? null,
  !!e.querySelector('svg use')]);
out.others = document.querySelector('[data-ob-more=tools]').textContent.replace(/\\s+/g, ' ').trim();
out.hubLink = document.querySelector('[data-ob-hub]').textContent;
out.panelHidden = document.getElementById('obPanel_openrouter').hidden;
document.querySelector('[data-ob-toggle=openrouter]').click();
await wait(20);
const input = document.getElementById('obKey_openrouter');
out.type = input.type;
out.focused = document.activeElement === input;
out.expandedAttr = document.querySelector('[data-ob-toggle=openrouter]').getAttribute('aria-expanded');
input.value = 'sk-bad-key';
document.querySelector('[data-ob-connect=openrouter]').click();
await until(() => document.querySelector('.ob-error'));
out.error = document.querySelector('.ob-error').textContent;
out.keyKept = document.getElementById('obKey_openrouter').value;
out.calls = window.__calls.filter(c => c[0] === 'connect_source');
document.querySelector('[data-ob-hub]').click();
await wait(30);
out.settingsOpen = document.getElementById('settingsSheet').classList.contains('open');
out.settingsTab = state.settingsTab;
report(out);
"""


@needs_chrome
@browser
def test_onboarding_guides_the_first_run(tmp_path):
    html = build_page(
        pref="dark", report=empty_report(), probe=ONBOARDING_PROBE, extra_css=FAST
    )
    result = probe(html, 380, tmp_path, height=900)
    assert result["title"] == "2 AI tools found on this PC" and result["titles"] is False
    assert result["restingParts"] == "0"
    # Only what is on this PC gets a row. The rest is one folded line.
    assert result["groups"] == ["Your tools"]
    assert result["tools"][:2] == [["Claude Code", "Connected", True], ["Codex", "Found", True]]
    assert result["others"].startswith("Other tools it can read") and "OpenCode" in result["others"]
    assert result["hubLink"] == "Connect this one"
    assert result["panelHidden"] is True
    assert (
        result["type"] == "password"
        and result["focused"] is True
        and result["expandedAttr"] == "true"
    )
    assert result["error"] == "Key rejected by the provider."
    assert result["keyKept"] == "sk-bad-key"
    assert result["calls"] == [["connect_source", "openrouter", True, "sk-bad-key", 3]]
    assert result["settingsOpen"] is True and result["settingsTab"] == "computers"


ONBOARDING_SUCCESS_PROBE = """
await until(() => document.querySelector('.ob-group'));
document.querySelector('[data-ob-toggle=deepseek]').click();
document.getElementById('obKey_deepseek').value = 'sk-good';
await connectOnboardingSource('deepseek');
await until(() => window.__usageCalls > 1);
await wait(50);
report({ usageCalls: window.__usageCalls, expanded: state.onboarding.expanded, toast: document.getElementById('toast').textContent });
"""


@needs_chrome
@browser
def test_onboarding_success_refreshes_usage(tmp_path):
    api_js = """
    window.__usageCalls = 0;
    var base = api.fetch_usage;
    api.fetch_usage = async function () { window.__usageCalls++; return base(); };
    api.connect_source = async function () { return { ok: true }; };
    """
    html = build_page(
        pref="light",
        report=empty_report(),
        probe=ONBOARDING_SUCCESS_PROBE,
        api_js=api_js,
        extra_css=FAST,
    )
    result = probe(html, 380, tmp_path, height=900)
    assert result["usageCalls"] >= 2
    assert result["expanded"] is None
    assert "connected" in result["toast"]


FALLBACK_PROBE = """
await until(() => document.querySelector('#providerList .empty-state, #providerList [data-ob-view=failed]'));
await wait(50);
const text = () => document.getElementById('providerList').textContent.replace(/\\s+/g, ' ').trim();
const out = { text: text(), button: !!document.querySelector('#providerList .empty-state button'), ob: !!document.querySelector('.ob') };
const retry = document.querySelector('[data-ob-retry]');
if (retry) {
  out.alert = document.querySelector('#providerList [role=alert]').textContent;
  window.pywebview.api.get_onboarding_data = async function () { return { ok: true, tools: [], apiSources: [], hubConnected: false }; };
  retry.focus();
  retry.click();
  await until(() => document.querySelector('[data-ob-view=empty]'));
  out.after = document.querySelector('.ob-title').textContent;
  out.focus = document.activeElement.className;
}
report(out);
"""


@needs_chrome
@browser
@pytest.mark.parametrize("variant", ["missing", "failing", "bad-shape"])
def test_onboarding_shows_the_real_reason_and_a_retry(tmp_path, variant):
    onboarding = None if variant == "missing" else DEFAULT_ONBOARDING
    api_js = {
        "missing": "",
        "failing": "api.get_onboarding_data = async function () { throw new Error('boom'); };",
        "bad-shape": "api.get_onboarding_data = async function () { return { ok: false, error: 'nope' }; };",
    }[variant]
    html = build_page(
        pref="light",
        report=empty_report(),
        onboarding=onboarding,
        api_js=api_js,
        probe=FALLBACK_PROBE,
        extra_css=FAST,
    )
    result = probe(html, 380, tmp_path, height=700)
    if variant == "missing":
        assert result["text"] == "No AI providers connected yet. Connect a source"
        assert result["button"] is True and result["ob"] is False
        return
    assert "Connect a source" not in result["text"] and "Could not check your tools" in result["text"]
    assert result["alert"] == ("nope" if variant == "bad-shape" else "The background service did not answer.")
    assert result["after"] == "No supported AI tool found on this PC" and result["focus"] == "ob-title"


NOTHING_FOUND = {
    "ok": True,
    "tools": [{**tool, "detected": False, "active": False} for tool in DEFAULT_ONBOARDING["tools"]],
    "apiSources": [],
    "hubConnected": False,
    "setupCompleted": False,
}

FIRST_RUN_API = """
api.run_setup_scan = async function () { window.__calls.push(["run_setup_scan"]); return { ok: true, started: "2026-12-22T10:00:00Z" }; };
api.open_sample_data = async function () { window.__calls.push(["open_sample_data"]); return { ok: true, alreadyOpen: false }; };
api.open_logs_folder = async function () { window.__calls.push(["open_logs_folder"]); return { ok: true }; };
api.restart_service = async function () { window.__calls.push(["restart_service"]); return { ok: true }; };
api.complete_onboarding = async function () { window.__calls.push(["complete_onboarding"]); return { ok: true, setup: { completed: true } }; };
"""

NOTHING_FOUND_PROBE = """
await until(() => document.querySelector('[data-ob-view=empty]'));
await wait(30);
const list = document.getElementById('providerList');
const seen = el => el.checkVisibility();
const out = {
  title: list.querySelector('.ob-title').textContent,
  buttons: [...list.querySelectorAll('.ob-choices button')].map(b => [b.textContent, b.className]),
  rows: list.querySelectorAll('.ob-item').length,
  hero: document.getElementById('heroValue').textContent,
  live: document.getElementById('liveText').textContent,
  gauge: seen(document.getElementById('paceGauge')),
  sums: [...document.querySelectorAll('.app-shell *')].filter(el => !el.children.length && seen(el)).map(el => el.textContent)
    .filter(text => /\\$0\\.00|1\\.0x|1\\.0×/.test(text)),
};
list.querySelector('[data-do=sample]').click();
await until(() => window.__calls.some(c => c[0] === 'open_sample_data'));
await wait(20);
out.sampleToast = document.getElementById('toast').textContent;
list.querySelector('[data-ob-scan]').focus();
list.querySelector('[data-ob-scan]').click();
await until(() => (document.getElementById('obScanStatus') || {}).textContent?.startsWith('Checked at'));
await wait(20);
out.checked = document.getElementById('obScanStatus').textContent;
out.checkFocus = document.activeElement.hasAttribute('data-ob-scan');
list.querySelector('[data-ob-folder]').click();
await until(() => state.settingsOpen);
out.folder = state.settingsTab;
report(out);
"""


@needs_chrome
@browser
def test_first_run_with_no_tool_says_so_and_offers_three_ways_on(tmp_path):
    html = build_page(
        pref="light",
        report=empty_report(),
        init={"demo": False},
        onboarding=NOTHING_FOUND,
        settings=SETTINGS_FIXTURE,
        api_js=FIRST_RUN_API,
        probe=NOTHING_FOUND_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 380, tmp_path, height=700)
    assert r["title"] == "No supported AI tool found on this PC"
    assert r["buttons"] == [
        ["Check again", "btn-primary"],
        ["Choose a folder", "btn-secondary"],
        ["See it with sample data", "btn-secondary"],
    ]
    # Nothing that looks measured: no tool or limit rows, no $0.00, no pace, no "Live".
    assert r["rows"] == 0 and r["sums"] == [] and r["gauge"] is False
    assert r["hero"] == "\u2014" and r["live"] == "No data yet"
    assert r["sampleToast"] == "Sample data opened in its own window."
    assert r["checked"].endswith("Nothing found yet.") and r["checkFocus"] is True
    assert r["folder"] == "sources"


READING_PROBE = """
await until(() => document.querySelector('[data-ob-view=setup]'));
const tool = (source, active) => ({ source, name: source, detected: true, active });
const [a, b] = [tool('codex_local', true), tool('claude_local', true)];
const off = tool('grok_local', false);
const failed = { sourceDetails: { codex_local: { state: 'failed' } } };
report({
  one: onboardingReadingText([a], null), two: onboardingReadingText([a, b], null),
  some: onboardingReadingText([a, off], null), none: onboardingReadingText([off], null), failed: onboardingReadingText([a], failed),
  hero: document.querySelector('.ob-hero, .ob').textContent.replace(/\\s+/g, ' ').trim(),
  mapped: Object.keys(OB_CONSENT_SOURCES),
  agy: [false, true].map(found => {
    state.onboarding.data.scan = { ok: true, consent: [{ key: 'agy', label: 'Read Antigravity limits', enabled: true, found }] };
    return onboardingHtml().includes('Read Antigravity limits');
  }),
  updates: [false, true].map(turnedOff => {
    state.updateInfo = normalizeUpdate({ ok: true, current: '1.0', turnedOff });
    state.updateCheck = { status: 'done', error: '' };
    return new DOMParser().parseFromString(updatesHtml(), 'text/html').querySelector('.setting-note').textContent;
  }),
});
"""


@needs_chrome
@browser
def test_setup_claims_to_be_finished_only_when_every_tool_is_read(tmp_path):
    from spend_app.setup_checks import CONSENT_SWITCHES

    html = build_page(pref="light", report=empty_report(), init={"demo": False}, onboarding=DEFAULT_ONBOARDING,
                      settings=SETTINGS_FIXTURE, api_js=FIRST_RUN_API, probe=READING_PROBE, extra_css=FAST)
    r = probe(html, 380, tmp_path, height=700)
    assert r["one"] == "myBurnRate reads its usage from files on this PC. There is nothing else to set up."
    assert r["two"] == "myBurnRate reads their usage from files on this PC. There is nothing else to set up."
    assert r["some"].endswith("1 of these tools is not being read yet. See below what to do.")
    assert r["none"] == r["failed"] == "myBurnRate is not reading it yet. See below what to do."
    assert "nothing else to set up" not in r["hero"]  # Codex was found but is not connected
    # A switch without an entry shows on every first run, whether or not its tool is here.
    assert set(r["mapped"]) == {switch["key"] for switch in CONSENT_SWITCHES}
    # The agy command can be here without Antigravity, and it is run by default.
    assert r["agy"] == [False, True]
    assert r["updates"] == ["You\u2019re up to date.", "Update checks are turned off on this computer."]


DONE_PROBE = """
await until(() => document.querySelector('[data-ob-complete]'));
const list = document.getElementById('providerList');
const shown = () => ({ setup: !!list.querySelector('.ob'), done: !!list.querySelector('[data-ob-complete]'),
  title: list.querySelector('.ob-title')?.textContent ?? null, note: document.getElementById('obDoneNote')?.textContent ?? null });
const out = { first: shown() };
// The first usage arrives while someone is still reading: the screen stays, and says so.
window.__report = window.__full;
await loadUsage(true);
await wait(40);
out.arrived = shown();
list.querySelector('[data-ob-complete]').focus();
list.querySelector('[data-ob-complete]').click();
await until(() => document.querySelector('.provider-row'));
await wait(40);
out.after = shown();
out.focus = document.activeElement.id;
out.calls = window.__calls.filter(c => c[0] === 'complete_onboarding').length;
// The next refresh does not bring it back.
await loadUsage(true);
await wait(40);
out.later = shown();
report(out);
"""


@needs_chrome
@browser
@pytest.mark.parametrize("finished", [False, True])
def test_setup_stays_until_done_and_never_returns(tmp_path, finished):
    api_js = (
        FIRST_RUN_API
        + f"window.__full = {json.dumps(demo_report())};"
        + "api.fetch_usage = async function () { return { ok: true, report: window.__report || REPORT }; };"
    )
    onboarding = {**DEFAULT_ONBOARDING, "setupCompleted": finished}
    if finished:
        # After a restart: what is still missing is said, without asking for Done again.
        script = """
await until(() => document.querySelector('[data-ob-view=waiting]'));
const list = document.getElementById('providerList');
const out = { title: list.querySelector('.ob-title').textContent, done: !!list.querySelector('[data-ob-complete]') };
window.__report = window.__full;
await loadUsage(true);
await until(() => document.querySelector('.provider-row'));
report({ ...out, setup: !!list.querySelector('.ob') });
"""
    else:
        script = DONE_PROBE
    html = build_page(
        pref="dark",
        report=empty_report(),
        init={"demo": False},
        onboarding=onboarding,
        api_js=api_js,
        probe=script,
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=700)
    if finished:
        assert r == {"title": "You\u2019re all set", "done": False, "setup": False}
        return
    title = "2 AI tools found on this PC"
    waiting = "Reading your usage now. It appears here in about a minute."
    assert r["first"] == {"setup": True, "done": True, "title": title, "note": waiting}
    assert r["arrived"] == {
        "setup": True, "done": True, "title": title, "note": "Your usage is in. Select Done to see it.",
    }
    gone = {"setup": False, "done": False, "title": None, "note": None}
    assert r["after"] == gone and r["later"] == gone
    assert r["focus"] == "ovSay" and r["calls"] == 1


START_FAILED_PROBE = """
await until(() => document.querySelector('[data-ob-view=failed]') || !document.getElementById('errorBanner').hidden);
await wait(60);
const seen = [...document.querySelectorAll('button')].filter(b => b.checkVisibility()
  && /Restart service|Open logs folder|Try again/.test(b.textContent));
const out = {
  buttons: seen.map(b => b.textContent),
  said: [...document.querySelectorAll('#errorBanner, #providerList')].filter(el => el.checkVisibility()).map(el => el.textContent).join(' '),
  hero: document.getElementById('heroValue').textContent,
};
seen.find(b => /logs/.test(b.textContent)).click();
await until(() => window.__calls.some(c => c[0] === 'open_logs_folder'));
seen.find(b => /Restart/.test(b.textContent)).click();
await until(() => window.__calls.some(c => c[0] === 'restart_service'));
report(out);
"""


@needs_chrome
@browser
@pytest.mark.parametrize("scope", ["everything", "setup"])
def test_a_service_that_will_not_start_offers_restart_and_the_logs(tmp_path, scope):
    failure = json.dumps(
        {"ok": False, "code": "APP-901", "error": "myBurnRate could not start its background service. Press Restart."}
    )
    api_js = FIRST_RUN_API + f"api.get_onboarding_data = async function () {{ return {failure}; }};"
    if scope == "everything":
        api_js += f"api.fetch_usage = async function () {{ return {failure}; }};"
    html = build_page(
        pref="light",
        report=empty_report(),
        init={"demo": False},
        api_js=api_js,
        probe=START_FAILED_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 380, tmp_path, height=700)
    # One set of buttons, whichever part of the page reports the failure.
    assert sorted(r["buttons"]) == sorted(set(r["buttons"]))
    assert {"Restart service", "Open logs folder"} <= set(r["buttons"])
    assert "could not start its background service" in r["said"]
    assert "$0.00" not in r["hero"]


SERVER_CHOICE_PROBE = """
await until(() => document.querySelector('.provider-row'));
await openSettings('computers');
await until(() => document.getElementById('hubAccountUser'));
const card = document.getElementById('h5AccountCard');
const out = { cloud: /cloud/i.test(card.textContent), choice: !!document.getElementById('targetCloud'),
              address: !!document.getElementById('customHubUrlInput') };
if (out.address) {
  document.getElementById('hubAccountUser').value = 'owner@example.com';
  document.getElementById('hubAccountPass').value = 'long-valid-password-123';
  document.getElementById('hubSignInBtn').click();
  await until(() => card.querySelector('.h5-err'));
  out.error = card.querySelector('.h5-err').textContent.trim();
  out.focus = document.activeElement.id;
}
report(out);
"""


@needs_chrome
@browser
@pytest.mark.parametrize("available", [False, True])
def test_cloud_sign_in_shows_only_where_cloud_exists(tmp_path, available):
    settings = {
        **SETTINGS_FIXTURE,
        "hasOwnerSession": False,
        "accountEmail": "",
        "hubMode": "cloud" if available else "self_hosted",
        "cloudAvailable": available,
        "setup": {},
    }
    html = build_page(
        pref="light",
        init={"demo": False},
        settings=settings,
        api_js="api.sign_in = async function () { return { ok: true }; }; api.cloud_login = async function () { return { ok: true }; };",
        probe=SERVER_CHOICE_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 380, tmp_path, height=800)
    if available:
        assert r == {"cloud": True, "choice": True, "address": False}
    else:
        assert r == {
            "cloud": False,
            "choice": False,
            "address": True,
            "error": "Enter your sync server's address first.",
            "focus": "customHubUrlInput",
        }


RECOVERY_NOTICE_PROBE = """
await until(() => document.getElementById('recoveryNotice').classList.contains('visible'));
const banner = document.getElementById('recoveryNotice');
const out = { text: banner.querySelector('.notice-text').textContent,
              buttons: [...banner.querySelectorAll('button')].map(b => b.textContent) };
// A refresh does not repaint it away.
await loadUsage(true);
await wait(30);
out.stays = banner.classList.contains('visible');
banner.querySelector('[data-do=recovery-dismiss]').focus();
banner.querySelector('[data-do=recovery-dismiss]').click();
await until(() => !banner.classList.contains('visible'));
out.dismissed = window.__calls.filter(c => c[0] === 'dismiss_recovery_notice');
out.left = banner.textContent;
out.focus = document.activeElement.id;
report(out);
"""


@needs_chrome
@browser
@pytest.mark.parametrize("kind", ["restored", "fresh"])
def test_a_replaced_database_is_said_once_with_what_to_check(tmp_path, kind):
    notice = {
        "id": "2026-12-22T10:00:00Z",
        "kind": kind,
        "backupAt": "2026-12-20T08:15:00+00:00" if kind == "restored" else None,
        "hasFile": True,
    }
    html = build_page(
        pref="dark",
        init={"demo": False},
        api_js=f"""
        api.get_recovery_notice = async function () {{ return {{ ok: true, notice: {json.dumps(notice)} }}; }};
        api.dismiss_recovery_notice = async function (id) {{ window.__calls.push(["dismiss_recovery_notice", id]); return {{ ok: true }}; }};
        """,
        probe=RECOVERY_NOTICE_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 380, tmp_path, height=700)
    assert r["text"].startswith("Your usage database was damaged")
    if kind == "restored":
        assert "restored the backup from December 20" in r["text"]
        assert r["buttons"] == ["Open Settings", "Dismiss"]
    else:
        assert "no usable backup" in r["text"] and "plans and prices again" in r["text"]
        assert r["buttons"] == ["Open Settings", "Show the file", "Dismiss"]
    assert r["stays"] is True
    assert r["dismissed"] == [["dismiss_recovery_notice", notice["id"]]]
    assert r["left"] == "" and r["focus"] == "refreshBtn"


ESCAPE_PROBE = """
await until(() => document.querySelector('.provider-row'));
const esc = () => (document.activeElement || document.body).dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
const sheet = document.getElementById('settingsSheet');
const pop = document.getElementById('scopePopover');
const out = {};
out.initial = { sheetInert: sheet.inert, popInert: pop.inert, sheetVis: getComputedStyle(sheet).visibility,
                popVis: getComputedStyle(pop).visibility, shellInert: document.getElementById('appShell').inert };
// 1. scope popover closes first and hands focus back to its trigger
document.getElementById('scopeBtn').click(); await wait(30);
out.popOpen = { open: pop.classList.contains('open'), inert: pop.inert, focusInPop: pop.contains(document.activeElement),
                expanded: document.getElementById('scopeBtn').getAttribute('aria-expanded'),
                items: [...pop.querySelectorAll('[role=menuitemradio]')].length };
pop.querySelector('.scope-opt').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
out.arrowMoved = document.activeElement !== pop.querySelector('.scope-opt');
esc(); await wait(30);
out.afterPopEsc = { popOpen: pop.classList.contains('open'), popInert: pop.inert, focus: document.activeElement.id };
// 2. settings sheet: focus moves in, editor closes before the sheet does
document.getElementById('settingsBtn').click(); await wait(80);
out.sheetOpen = { open: sheet.classList.contains('open'), inert: sheet.inert, shellInert: document.getElementById('appShell').inert,
                  focusInSheet: sheet.contains(document.activeElement), syncBusy: window.__busy.slice(-1)[0] };
toggleSourceEdit('openrouter'); await wait(30);
out.editing = !!document.querySelector('.inline-editor');
document.getElementById('srcInput_openrouter').focus();
esc(); await wait(30);
out.afterEditorEsc = { editor: !!document.querySelector('.inline-editor'), sheetOpen: sheet.classList.contains('open'),
                       focus: document.activeElement.id };
setSettingsTab('computers'); await wait(30);
esc(); await wait(30);
out.afterSheetEsc = { open: sheet.classList.contains('open'), inert: sheet.inert, shellInert: document.getElementById('appShell').inert,
                      focus: document.activeElement.id, vis: getComputedStyle(sheet).visibility, busy: window.__busy.slice(-1)[0] };
// 3. a popover opened while the sheet is closed, then Escape twice does nothing odd
esc(); await wait(10);
out.idleEsc = document.activeElement.id;
report(out);
"""


@needs_chrome
@browser
def test_escape_closes_layers_in_order_and_closed_layers_are_inert(tmp_path):
    api_js = (
        "window.__busy = []; api.set_ui_busy = function (v) { window.__busy.push(v); };"
    )
    html = build_page(
        pref="light",
        probe=ESCAPE_PROBE,
        extra_css="*{animation:none!important;transition:none!important}",
        settings=SETTINGS_FIXTURE,
        init={"demo": False},
        api_js=api_js,
    )
    r = probe(html, 380, tmp_path, height=700)
    assert r["initial"] == {
        "sheetInert": True,
        "popInert": True,
        "sheetVis": "hidden",
        "popVis": "hidden",
        "shellInert": False,
    }
    assert (
        r["popOpen"]["open"]
        and not r["popOpen"]["inert"]
        and r["popOpen"]["focusInPop"]
    )
    assert r["popOpen"]["expanded"] == "true" and r["popOpen"]["items"] >= 2
    assert r["arrowMoved"] is True
    assert r["afterPopEsc"] == {"popOpen": False, "popInert": True, "focus": "scopeBtn"}
    assert (
        r["sheetOpen"]["open"]
        and not r["sheetOpen"]["inert"]
        and r["sheetOpen"]["shellInert"]
    )
    assert r["sheetOpen"]["focusInSheet"] and r["sheetOpen"]["syncBusy"] is True
    assert r["editing"] is True
    assert r["afterEditorEsc"] == {
        "editor": False,
        "sheetOpen": True,
        "focus": "cfg_openrouter",
    }
    assert r["afterSheetEsc"] == {
        "open": False,
        "inert": True,
        "shellInert": False,
        "focus": "moreBtn",
        "vis": "hidden",
        "busy": False,
    }
    assert r["idleEsc"] == "moreBtn"


SEMANTICS_PROBE = """
await until(() => document.querySelector('.provider-row'));
await openSettings('general'); await wait(60);
const out = {};
out.switches = [...document.querySelectorAll('.switch')].map(b => [b.id, b.getAttribute('role'), b.getAttribute('aria-checked'),
  !!document.getElementById(b.getAttribute('aria-labelledby'))]);
out.theme = [...document.querySelectorAll('#sheetBody [role=radio]')].map(b => [b.textContent.trim(), b.getAttribute('aria-checked')]);
closeSettings(); await wait(20);
const unnamed = [...document.querySelectorAll('button, [role=button], a[href]')].filter(el => {
  if (el.closest('[inert]')) return false;
  const name = (el.getAttribute('aria-label') || el.textContent || '').trim();
  return !name;
}).map(el => el.id || el.className);
out.unnamed = unnamed;
out.rowAttrs = [...document.querySelectorAll('.provider-row')].slice(0, 2).map(r => [r.getAttribute('aria-haspopup'), r.getAttribute('aria-keyshortcuts')]);
out.tabs = [...document.querySelectorAll('.sheet-tab')].map(t => [t.getAttribute('role'), t.getAttribute('aria-selected')]);
out.dialog = [document.getElementById('settingsSheet').getAttribute('role'), document.getElementById('settingsSheet').getAttribute('aria-modal')];
out.focusRule = [...document.styleSheets[0].cssRules].some(r => r.selectorText && r.selectorText.includes(':focus-visible'));
report(out);
"""


@needs_chrome
@browser
def test_controls_expose_roles_names_and_focus_rings(tmp_path):
    html = build_page(pref="light", probe=SEMANTICS_PROBE, extra_css=FAST)
    r = probe(html, 380, tmp_path, height=700)
    assert [s[0] for s in r["switches"]] == [
        "sw_glass",
        "sw_topmost",
        "sw_autofade",
        "sw_tray",
        "sw_alerts",
    ]
    assert all(
        s[1] == "switch" and s[2] in ("true", "false") and s[3] for s in r["switches"]
    )
    assert r["theme"] == [["System", "false"], ["Light", "true"], ["Dark", "false"]]
    assert r["unnamed"] == []
    assert r["rowAttrs"][0] == ["dialog", "Alt+ArrowUp Alt+ArrowDown"]
    assert [t[1] for t in r["tabs"]] == ["false", "false", "false", "true"] and r["tabs"][0][
        0
    ] == "tab"
    assert r["dialog"] == ["dialog", "true"]
    assert r["focusRule"] is True


REORDER_PROBE = """
await until(() => document.querySelector('.provider-row'));
const keys = () => [...document.querySelectorAll('.provider-item')].map(e => e.dataset.key);
const before = keys();
const row = document.querySelector('.provider-row');
row.focus();
row.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', altKey: true, bubbles: true }));
await wait(100);
const after = keys();
const moved = document.activeElement.dataset.rowKey;
const live1 = document.getElementById('liveRegion').textContent;
document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', altKey: true, bubbles: true }));
await wait(30);
report({ before, after, moved, restored: keys(), calls: window.__calls.filter(c => c[0] === 'save_provider_order'),
         live: live1, firstEdge: (() => {
  const first = document.querySelector('.provider-row');
  first.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', altKey: true, bubbles: true }));
  return keys();
})() });
"""


@needs_chrome
@browser
def test_alt_arrows_reorder_providers_and_persist(tmp_path):
    html = build_page(pref="light", probe=REORDER_PROBE, extra_css=FAST)
    r = probe(html, 380, tmp_path, height=800)
    before, after = r["before"], r["after"]
    assert after[0] == before[1] and after[1] == before[0] and after[2:] == before[2:]
    assert r["moved"] == before[0]  # focus stays with the row that moved
    assert r["restored"] == before
    # The whole order is saved, so the tools on a timeline keep their places too.
    saved = [c[1] for c in r["calls"]]
    assert len(saved) == 2 and [[k for k in order if k in before] for order in saved] == [after, before]
    assert len(saved[0]) > len(before)
    assert "moved to position 2" in r["live"]
    assert r["firstEdge"] == before


REDUCED_PROBE = """
await until(() => document.querySelector('.provider-row'));
const cs = (sel) => getComputedStyle(document.querySelector(sel));
const out = { reduced: matchMedia('(prefers-reduced-motion: reduce)').matches };
out.enter = [...document.querySelectorAll('.provider-item, .provider-lane, .track *, #paceArt *, .ch-bar, .status-dot')].map(e => getComputedStyle(e).animationName).filter(n => n !== 'none');
out.sheetTransition = cs('#settingsSheet').transitionDuration;
openToolCard('claude-code');
out.cardMotion = [cs('#sheet').transitionDuration, cs('#sheet').animationName];
closeCard();
out.scroll = cs('#scrollBody').scrollBehavior;
document.getElementById('refreshBtn').classList.add('spinning');
out.spin = getComputedStyle(document.querySelector('#refreshBtn svg')).animationName;
// hero number snaps: no intermediate frames
state.displayedUsd = 0;
const seen = [];
animateHeroMoney(1234.5);
seen.push(document.getElementById('heroValue').textContent);
await wait(120);
seen.push(document.getElementById('heroValue').textContent);
out.hero = seen;
report(out);
"""


@needs_chrome
@browser
def test_reduced_motion_removes_loops_springs_and_counting(tmp_path):
    # The real media query, driven by the browser flag: motion=None leaves it to Chrome.
    html = build_page(pref="light", probe=REDUCED_PROBE, motion=None)
    r = probe(
        html, 380, tmp_path, height=700, flags=("--force-prefers-reduced-motion",)
    )
    assert r["reduced"] is True
    assert r["spin"] == "none" and r["enter"] == []
    assert r["sheetTransition"] == "0s" and r["scroll"] == "auto"
    assert r["cardMotion"] == ["0s", "none"]
    assert r["hero"] == ["$1,235", "$1,235"]


@needs_chrome
@browser
def test_motion_stays_when_not_reduced(tmp_path):
    # Windows CI runners with animations off report "reduce" by default.
    # The page is pinned to no-preference, so its transitions must still run.
    html = build_page(pref="light", probe=REDUCED_PROBE)
    r = probe(html, 380, tmp_path, height=700, flags=("--force-prefers-reduced-motion",))
    assert r["reduced"] is False
    assert r["spin"] != "none" and r["sheetTransition"] != "0s"
    # Lines and bars are drawn whole at once: an entrance could stall and leave one looking cut off.
    assert r["enter"] == []


@needs_chrome
@browser
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_system_theme_uses_the_pinned_scheme_not_the_hosts(tmp_path, scheme):
    probe_js = """
    await until(() => document.querySelector('.provider-row'));
    report({ theme: document.documentElement.dataset.theme,
             dark: matchMedia('(prefers-color-scheme: dark)').matches,
             forced: matchMedia('(forced-colors: active)').matches,
             contrast: matchMedia('(prefers-contrast: more)').matches });
    """
    r = probe(
        build_page(pref="system", probe=probe_js, color_scheme=scheme),
        380,
        tmp_path,
        height=600,
    )
    assert r == {
        "theme": scheme,
        "dark": scheme == "dark",
        "forced": False,
        "contrast": False,
    }


HOST_PROBE = """
await until(() => document.querySelector('.provider-row'));
const out = {};
out.hostKeys = Object.keys(window.burnrateHost).sort();
burnrateHost.openSettings(null); await wait(60);
out.nullTab = [state.settingsTab, document.getElementById('settingsSheet').classList.contains('open')];
closeSettings();
burnrateHost.openSettings('bogus'); await wait(40);
out.bogusTab = state.settingsTab;
burnrateHost.openSettings('general'); await wait(40);
out.generalTab = state.settingsTab;
burnrateHost.notify('Quota is low'); await wait(10);
out.toast = [document.getElementById('toast').textContent, document.getElementById('toast').classList.contains('show')];
out.dotBefore = document.getElementById('settingsBtn').classList.contains('has-update');
burnrateHost.setUpdate({ ok: true, current: '0.5.4', available: true, version: '0.6.0', notes: '', pageUrl: '', canInstall: true,
                         progress: { phase: 'downloading', percent: 42 } });
await wait(30);
out.dotAfter = document.getElementById('settingsBtn').classList.contains('has-update');
out.gearLabel = document.getElementById('settingsBtn').getAttribute('aria-label');
out.progress = (document.querySelector('.update-progress') || {}).textContent || null;
out.install = !!document.getElementById('updInstallBtn');
burnrateHost.setUpdate({ ok: true, current: '0.5.4', available: true, version: '0.6.0', canInstall: true, progress: { phase: 'verifying', percent: null } });
await wait(30);
out.indeterminate = (document.querySelector('.update-progress') || {}).textContent || null;
burnrateHost.setUpdate({ ok: true, current: '0.5.4', available: true, version: '0.6.0', canInstall: false, pageUrl: 'https://example.invalid/d' });
await wait(30);
out.page = (document.getElementById('updPageLink') || {}).textContent || null;
out.hasProgress = !!document.querySelector('.update-progress');
const refreshed = window.__usageCalls || 0;
await burnrateHost.refresh();
out.refreshed = (window.__usageCalls || 0) - refreshed;
report(out);
"""


@needs_chrome
@browser
def test_host_entry_points(tmp_path):
    api_js = """
    window.__usageCalls = 0; var base = api.fetch_usage;
    api.fetch_usage = async function () { window.__usageCalls++; return base(); };
    """
    html = build_page(pref="light", probe=HOST_PROBE, api_js=api_js, extra_css=FAST)
    r = probe(html, 380, tmp_path, height=700)
    assert r["hostKeys"] == ["notify", "openSettings", "refresh", "setGlass", "setUpdate"]
    assert (
        r["nullTab"] == ["sources", True]
        and r["bogusTab"] == "sources"
        and r["generalTab"] == "general"
    )
    assert r["toast"] == ["Quota is low", True]
    assert r["dotBefore"] is False and r["dotAfter"] is True
    assert "update available" in r["gearLabel"]
    assert r["progress"].startswith("Downloading 42%") and r["install"] is True
    assert r["indeterminate"] == "Verifying\u2026"
    assert r["page"] == "Open download page" and r["hasProgress"] is False
    assert r["refreshed"] == 1


GENERAL_PROBE = """
await until(() => document.querySelector('.provider-row'));
await openSettings('general'); await wait(60);
const out = {};
const text = () => document.getElementById('sheetBody').textContent.replace(/\\s+/g, ' ');
out.initial = { tray: !!document.getElementById('sw_tray'), alerts: !!document.getElementById('sw_alerts'), quit: !!document.getElementById('quitBtn'),
                version: text().includes('Version 0.5.4'), note: text().includes('keeps myBurnRate in the tray'),
                alertsHelp: text().includes('Warn when a plan or balance is about to run out') };
document.getElementById('sw_tray').focus(); document.getElementById('sw_tray').click(); await wait(30);
out.trayAfter = [document.getElementById('sw_tray').getAttribute('aria-checked'), !text().includes('keeps myBurnRate in the tray')];
document.getElementById('sw_alerts').focus(); document.getElementById('sw_alerts').click(); await wait(30);
out.alertsAfter = document.getElementById('sw_alerts').getAttribute('aria-checked');
out.focusKept = document.activeElement.id;
document.getElementById('theme_dark').click(); await wait(30);
out.theme = [document.documentElement.dataset.theme, document.documentElement.dataset.themePref, document.getElementById('theme_dark').getAttribute('aria-checked')];
document.getElementById('theme_light').click(); await wait(30);
out.themeLight = document.documentElement.dataset.theme;
await checkForUpdates(); await wait(30);
out.update = { text: text().includes('Version 0.6.0 available'), install: !!document.getElementById('updInstallBtn'), dot: document.getElementById('settingsBtn').classList.contains('has-update') };
document.getElementById('updInstallBtn').click(); await wait(60);
out.restarting = text().includes('Restarting myBurnRate');
out.calls = window.__calls.map(c => c[0] + ':' + c.slice(1).join(','));
document.getElementById('quitBtn').click();
out.quit = window.__calls.some(c => c[0] === 'quit_app');
report(out);
"""


@needs_chrome
@browser
@pytest.mark.parametrize("kind", ["installer", "wheel"])
def test_general_tab_theme_tray_alerts_and_updates(tmp_path, kind):
    html = build_page(
        pref="system", probe=GENERAL_PROBE, extra_css=FAST,
        init={"theme": "system", "update": {"kind": kind, "current": "0.5.4", "canAutoUpdate": True}},
    )
    r = probe(html, 380, tmp_path, height=800)
    assert r["initial"] == {
        "tray": True,
        "alerts": True,
        "quit": True,
        "version": True,
        "note": True,
        "alertsHelp": True,
    }
    assert r["trayAfter"] == ["false", True]
    assert r["alertsAfter"] == "true"
    assert r["focusKept"] == "sw_alerts"
    assert r["theme"] == ["dark", "dark", "true"] and r["themeLight"] == "light"
    assert r["update"] == {"text": True, "install": True, "dot": True}
    assert r["restarting"] is True
    calls = r["calls"]
    assert "set_close_to_tray:false" in calls and "set_low_quota_alerts:true" in calls
    assert "set_theme:dark" in calls and "set_theme:light" in calls
    assert (
        "publish_effective_theme:true" in calls
        and "publish_effective_theme:false" in calls
    )
    assert r["quit"] is True


ABSENT_PROBE = """
await until(() => document.querySelector('.provider-row'));
await openSettings('general'); await wait(60);
report({ ids: [...document.querySelectorAll('.switch')].map(s => s.id),
         glass: [document.getElementById('sw_glass').disabled, document.getElementById('sw_glassDesc').textContent],
         update: document.getElementById('sheetBody').textContent.replace(/\\s+/g, ' ').includes('This copy updates through pip or git'),
         check: !!document.getElementById('updCheckBtn'), quit: !!document.getElementById('quitBtn'),
         heroOk: document.getElementById('heroValue').textContent.startsWith('$') });
"""


@needs_chrome
@browser
def test_general_tab_degrades_when_host_methods_are_absent(tmp_path):
    api_js = """
    ['set_close_to_tray', 'set_low_quota_alerts', 'check_for_update', 'install_update', 'quit_app', 'set_theme',
     'publish_effective_theme'].forEach(function (m) { delete api[m]; });
    """
    init = {
        "trayAvailable": False,
        "update": {"kind": "source", "current": "0.5.4", "canAutoUpdate": False},
    }
    html = build_page(
        pref="light", probe=ABSENT_PROBE, api_js=api_js, init=init, extra_css=FAST
    )
    r = probe(html, 380, tmp_path, height=700)
    # No set_glass_window on this host: the Glass switch is shown, off and disabled.
    assert r["ids"] == ["sw_glass", "sw_topmost", "sw_autofade"]
    assert r["glass"] == [True, "Not available on this PC"]
    assert (
        r["update"] is True
        and r["check"] is False
        and r["quit"] is False
        and r["heroOk"] is True
    )


@needs_chrome
@browser
def test_system_theme_follows_the_os_preference_live(tmp_path):
    # Headless Chrome cannot flip prefers-color-scheme from a flag, so stand in for the OS query.
    api_js = """
    window.__mq = { matches: true, listeners: [], addEventListener: function (t, f) { this.listeners.push(f); } };
    var realMatchMedia = window.matchMedia.bind(window);
    window.matchMedia = function (q) { return /prefers-color-scheme/.test(q) ? window.__mq : realMatchMedia(q); };
    """
    probe_js = """
    await until(() => document.querySelector('.provider-row'));
    const out = { first: document.documentElement.dataset.theme, pref: document.documentElement.dataset.themePref };
    window.__mq.matches = false;
    window.__mq.listeners.forEach(f => f({ matches: false }));
    await wait(30);
    out.second = document.documentElement.dataset.theme;
    out.reported = window.__calls.filter(c => c[0] === 'publish_effective_theme').map(c => c[1]);
    selectTheme('dark');                       // an explicit choice stops following the OS
    window.__mq.matches = true;
    window.__mq.listeners.forEach(f => f({ matches: true }));
    selectTheme('light');
    window.__mq.listeners.forEach(f => f({ matches: true }));
    out.pinned = document.documentElement.dataset.theme;
    report(out);
    """
    r = probe(
        build_page(pref="system", probe=probe_js, api_js=api_js),
        380,
        tmp_path,
        height=700,
    )
    assert (r["first"], r["pref"], r["second"]) == ("dark", "system", "light")
    assert r["reported"][:2] == [True, False]
    assert r["pinned"] == "light"


SMOKE_PROBE = """
await until(() => document.querySelectorAll('#providerList .provider-item').length >= 8);
await document.fonts.ready;
await document.fonts.load('600 14px "JetBrains Mono"');
report({ items: document.querySelectorAll('#providerList .provider-item').length, hero: document.getElementById('heroValue').textContent,
         font: document.fonts.check('700 30px "Inter"') && document.fonts.check('600 14px "JetBrains Mono"') });
"""


@needs_chrome
@browser
def test_host_smoke_contract_holds(tmp_path):
    r = probe(build_page(pref="dark", probe=SMOKE_PROBE), 380, tmp_path, height=800)
    assert r["items"] >= 8 and r["hero"].startswith("$") and r["font"] is True


BADGE_PROBE = """
await until(() => document.querySelector('.provider-row'));
report([...document.querySelectorAll('#providersCard .logo-badge')].map(el => {
  const chip = backdrop(el).rgb;
  return { key: el.closest('[data-tool], [id]').outerHTML.slice(0, 60), glyph: contrast(parseColor(getComputedStyle(el).color).rgb, chip), lum: lum(chip) };
}));
"""


@needs_chrome
@browser
def test_dark_badges_neither_vanish_nor_glare(tmp_path):
    marks = probe(
        build_page(pref="dark", probe=BADGE_PROBE, extra_css=FAST),
        380,
        tmp_path,
        height=800,
    )
    assert len(marks) >= 8
    for mark in marks:
        assert mark["glyph"] >= 3.0, mark  # graphic contrast
        assert mark["lum"] < 0.45, mark  # no white-hot chips on a dark canvas


EMPTY_PROBE = """
await until(() => document.querySelector('.ob-group'));
const svg = document.getElementById('chartSvg');
report({
  tokens: document.getElementById('heroTokens').textContent, context: document.getElementById('heroTokensContext').textContent,
  drawn: svg.children.length, noTimeline: document.getElementById('chartWrap').classList.contains('no-series'),
  axis: ['Start', 'Mid', 'End'].map(p => document.getElementById('chartAxis' + p).textContent).join(''), units: document.getElementById('chartUnit').hidden,
  hero: document.getElementById('heroValue').textContent,
});
"""


@needs_chrome
@browser
def test_first_run_hero_is_honest_when_nothing_is_recorded(tmp_path):
    r = probe(
        build_page(
            pref="dark", report=empty_report(), probe=EMPTY_PROBE, extra_css=FAST
        ),
        380,
        tmp_path,
        height=800,
    )
    assert r["tokens"] == "No usage recorded yet" and r["context"] == ""
    # Nothing recorded is not a missing timeline: no bars, no times, and no claim that a timeline is gone.
    assert r["drawn"] == 0 and r["axis"] == "" and r["units"] is True
    assert r["noTimeline"] is False
    # Not $0.00: nothing was measured.
    assert r["hero"] == "\u2014"


FORMS_PROBE = """
await until(() => document.querySelector('.provider-row'));
const out = {};
const bare = () => [...document.querySelectorAll('input[type=password]')].filter(i => !i.closest('form')).map(i => i.id);
const attrs = () => [...document.querySelectorAll('input[type=password]')].map(i => i.getAttribute('autocomplete'));
await openSettings('sources'); await wait(60);
toggleSourceEdit('openrouter'); await wait(30);
out.source = { bare: bare(), attrs: attrs() };
let saved = 0; window.saveSource = async () => { saved++; };
document.getElementById('srcInput_openrouter').closest('form').requestSubmit(); await wait(10);
out.sourceSubmit = saved;
toggleSourceEdit('openrouter');
setSettingsTab('computers'); await wait(30);
out.hub = { bare: bare(), attrs: attrs(), form: !!document.getElementById('hubAccountPass').closest('form') };
let hubSubmits = 0; window.submitHubAccount = async () => { hubSubmits++; };
document.getElementById('hubAccountPass').closest('form').requestSubmit(); await wait(10);
out.hubSubmit = hubSubmits;
report(out);
"""

ONB_FORM_PROBE = """
await until(() => document.querySelector('.ob-group'));
document.querySelector('[data-ob-toggle=openrouter]').click(); await wait(20);
const input = document.getElementById('obKey_openrouter');
input.value = 'sk-enter';
input.closest('form').requestSubmit();
await until(() => window.__calls.some(c => c[0] === 'connect_source'));
report({ inForm: !!input.closest('form'), autocomplete: input.getAttribute('autocomplete'),
         calls: window.__calls.filter(c => c[0] === 'connect_source').length });
"""


@needs_chrome
@browser
def test_secret_fields_are_in_forms_and_never_offered_for_saving(tmp_path):
    settings = {
        **SETTINGS_FIXTURE,
        "setup": {},
        "connections": [SETTINGS_FIXTURE["connections"][0]],
    }
    r = probe(
        build_page(
            pref="light",
            probe=FORMS_PROBE,
            extra_css=FAST,
            settings=settings,
            init={"demo": False},
        ),
        380,
        tmp_path,
        height=800,
    )
    assert r["source"] == {"bare": [], "attrs": ["new-password"]}
    assert r["sourceSubmit"] == 1
    assert (
        r["hub"]["bare"] == []
        and r["hub"]["form"] is True
        and r["hub"]["attrs"] == ["new-password"]
    )
    assert r["hubSubmit"] == 1
    o = probe(
        build_page(
            pref="light", report=empty_report(), probe=ONB_FORM_PROBE, extra_css=FAST
        ),
        380,
        tmp_path,
        height=800,
        name="onbform",
    )
    assert (
        o["inForm"] is True and o["autocomplete"] == "new-password" and o["calls"] == 1
    )

SCOPE_MENU_PROBE = """
await until(() => document.querySelector('.provider-row'));
const out = {};
for (const w of [336, 380, 520]) {
  await setWidth(w);
  document.getElementById('scopeBtn').click();
  await wait(40);
  const pop = document.getElementById('scopePopover').getBoundingClientRect();
  const btn = document.getElementById('scopeBtn').getBoundingClientRect();
  out[w] = { left: Math.round(pop.left), right: Math.round(pop.right), view: document.documentElement.clientWidth,
             below: pop.top >= btn.bottom, items: document.querySelectorAll('#scopePopover .scope-opt').length };
  closeScopePopover(false);
  await wait(20);
}
report(out);
"""


@needs_chrome
@browser
def test_scope_menu_stays_inside_the_window_at_every_width(tmp_path):
    # Below 410px the scope trigger wraps to the left of a second row; the menu
    # used to stay right-anchored there and spill past the window's left edge.
    report = demo_report()
    report["machines"] = [
        {"id": "local", "name": "Desktop", "online": True},
        {"id": "a-much-longer-computer-name", "name": "Studio workstation", "online": False},
    ]
    html = build_page(pref="light", report=report, probe=SCOPE_MENU_PROBE, extra_css=FAST)
    r = probe(html, 520, tmp_path, height=700, name="scopemenu")
    for width, box in r.items():
        assert box["items"] >= 3, (width, box)
        assert box["below"], (width, box)
        assert box["left"] >= 0, (width, box)
        assert box["right"] <= box["view"], (width, box)


# ---- review fixes: loading, timeline honesty, summary strip, keyboard scrub ----------

LOADING_PROBE = """
await wait(400);
const hero = document.getElementById('heroSection');
report({ value: document.getElementById('heroValue').textContent, loading: hero.classList.contains('is-loading'),
         busy: hero.getAttribute('aria-busy'), tokens: document.getElementById('heroTokens').textContent });
"""


@needs_chrome
@browser
def test_hero_shows_a_skeleton_not_a_measured_zero_while_loading(tmp_path):
    pending = "api.fetch_usage = function () { return new Promise(function () {}); };"
    r = probe(build_page(pref="light", probe=LOADING_PROBE, api_js=pending, extra_css=FAST), 380, tmp_path, height=700)
    assert r["value"] != "$0.00" and r["loading"] is True and r["busy"] == "true"
    assert "0 tokens" not in r["tokens"]
    failed = "api.fetch_usage = async function () { return { ok: false, error: 'Tracker offline' }; };"
    f = probe(build_page(pref="light", probe=LOADING_PROBE, api_js=failed, extra_css=FAST), 380, tmp_path, height=700)
    assert f["value"] == "Unavailable" and f["loading"] is False and f["busy"] is None


START_STATE_PROBE = """
await wait(4500);
const hero = document.getElementById('heroSection');
report({ meta: document.getElementById('heroMeta').textContent,
         firstStart: hero.classList.contains('is-first-start'),
         loading: hero.classList.contains('is-loading') });
"""

PENDING_USAGE = "api.fetch_usage = function () { return new Promise(function () {}); };"


@needs_chrome
@browser
def test_first_load_says_updating_only_when_the_desktop_reports_an_upgrade(tmp_path):
    upgrading = "api.service_start_state = async function () { return { waiting: true, updating: true }; };"
    r = probe(
        build_page(pref="light", probe=START_STATE_PROBE, api_js=PENDING_USAGE + upgrading, extra_css=FAST),
        380, tmp_path, height=700,
    )
    assert "Updating your data" in r["meta"] and r["firstStart"] is True

    # A slow first load that is not an upgrade must keep the plain loading state: a slow
    # spoke read is not an update, however long it takes.
    waiting_only = "api.service_start_state = async function () { return { waiting: true, updating: false }; };"
    n = probe(
        build_page(pref="light", probe=START_STATE_PROBE, api_js=PENDING_USAGE + waiting_only, extra_css=FAST),
        380, tmp_path, height=700,
    )
    assert "Updating your data" not in n["meta"] and n["firstStart"] is False and n["loading"] is True

    # A host without the method (older desktop) also keeps the plain loading state.
    old = probe(
        build_page(pref="light", probe=START_STATE_PROBE, api_js=PENDING_USAGE, extra_css=FAST),
        380, tmp_path, height=700,
    )
    assert "Updating your data" not in old["meta"] and old["firstStart"] is False


NO_SERIES_PROBE = """await until(() => document.querySelector('.provider-row'));
await wait(60);
const wrap = document.getElementById('chartWrap');
report({ noSeries: wrap.classList.contains('no-series'),
         label: getComputedStyle(document.getElementById('chartEmpty')).display,
         paths: document.querySelectorAll('#chartSvg path').length, bars: document.querySelectorAll('#chartSvg .ch-bar').length,
         axis: document.getElementById('chartAxisStart').textContent + document.getElementById('chartAxisEnd').textContent });
"""


@needs_chrome
@browser
def test_missing_timeline_is_labelled_instead_of_invented(tmp_path):
    report = demo_report()
    report.pop("series")  # an older hub sends no timeline
    r = probe(build_page(pref="light", report=report, probe=NO_SERIES_PROBE, extra_css=FAST), 380, tmp_path, height=700)
    assert r == {"noSeries": True, "label": "grid", "paths": 0, "bars": 0, "axis": ""}


SUMMARY_PROBE = """
await until(() => document.querySelector('.provider-row'));
document.querySelector('#viewNavBar [data-view="spend"]').click();
await wait(60);
const text = (id) => document.getElementById(id).textContent;
const out = { rate: text('metricRate'), rateNote: text('metricRateNote'), cache: text('metricCache'),
              plans: text('metricPlans'), plansNote: text('metricPlansNote'),
              periods: [...document.querySelectorAll('.period-pill')].map(b => b.textContent.trim()),
              eyebrow: text('heroEyebrow'), tokens: text('heroTokens'),
              bars: document.querySelectorAll('#chartSvg .ch-bar').length,
              axis: [text('chartAxisStart'), text('chartAxisEnd')] };
const wrap = document.getElementById('chartWrap');
wrap.focus();
wrap.dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true }));
out.homeTip = text('chartTip');
out.homeOn = [...document.querySelectorAll('#chartSvg .ch-slot')].findIndex(b => b.classList.contains('on'));
wrap.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
out.nextOn = [...document.querySelectorAll('#chartSvg .ch-slot')].findIndex(b => b.classList.contains('on'));
wrap.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
out.afterEsc = { on: document.querySelectorAll('#chartSvg .ch-slot.on').length, tip: document.getElementById('chartTip').hidden, focus: document.activeElement.id };
report(out);
"""


@needs_chrome
@browser
def test_summary_strip_period_labels_and_keyboard_scrub(tmp_path):
    r = probe(build_page(pref="light", probe=SUMMARY_PROBE, extra_css=FAST), 380, tmp_path, height=800)
    assert r["rate"] == "$12.73" and r["rateNote"] == "per hour"
    assert r["cache"] == "87%"
    assert r["plans"].endswith("\u00d7") and r["plansNote"] == "of plan cost"
    assert r["periods"] == ["Today", "7 days", "Month", "All"]
    assert r["eyebrow"] == "At API rates" and not r["tokens"].startswith("\u25b2")
    assert r["bars"] == 12 and r["axis"][0] and r["axis"][1] == "Now"
    assert " · $" in r["homeTip"] and r["homeOn"] == 0
    assert r["nextOn"] == 1
    assert r["afterEsc"]["on"] == 0 and r["afterEsc"]["tip"] is True
    assert r["afterEsc"]["focus"] == "chartWrap"  # Escape only ended the scrub


GRID_PROBE = """
await until(() => document.querySelectorAll('#providerList .provider-item').length >= 4);
const boxes = () => [...document.querySelectorAll('#providerList .provider-item')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round); });
const out = {};
for (const width of [440, 380, 304]) {
  await setWidth(width);
  const now = boxes(), card = document.getElementById('providersCard').getBoundingClientRect();
  out[width] = { columns: new Set(now.map(b => b[0])).size, widths: new Set(now.map(b => b[2])).size,
    inside: now.every(b => b[0] >= card.left - 1 && b[0] + b[2] <= card.right + 1) };
}
await setWidth(380);
const before = boxes();
document.querySelector('#providerList .provider-row').click();
const sheet = document.getElementById('sheet').getBoundingClientRect();
out.still = JSON.stringify(boxes()) === JSON.stringify(before);
out.cardFits = sheet.left >= 0 && sheet.right <= innerWidth && sheet.top >= 0 && sheet.bottom <= innerHeight;
out.spendElsewhere = ['heroSection', 'heroSummary'].every(id => document.getElementById(id).offsetParent === null);
report(out);
"""


@needs_chrome
@browser
def test_the_tool_grid_keeps_even_columns_and_a_card_opens_over_it(tmp_path):
    r = probe(build_page(pref="light", probe=GRID_PROBE, extra_css=FAST), 440, tmp_path, height=640)
    for width in ("440", "380", "304"):
        # Whole pixels can round one column's width up.
        assert r[width]["columns"] >= 3 and r[width]["widths"] <= 2 and r[width]["inside"], (width, r[width])
    assert r["still"] and r["cardFits"] and r["spendElsewhere"]


CARD_OVERFLOW_PROBE = """
await until(() => state.report);
openToolCard(state.report.providers[0].key);
const sheet = document.getElementById('sheet');
sheet.querySelector('.usage-line').open = true;
const box = sheet.getBoundingClientRect();
const over = [...sheet.querySelectorAll('*')].filter(el => {
  const r = el.getBoundingClientRect();
  return r.width && !el.closest('.sr-only, svg') && (r.right > box.right + 1 || r.left < box.left - 1);
}).map(el => el.className || el.tagName);
const names = [...sheet.querySelectorAll('.model-name')];
report({
  fits: box.left >= 0 && box.right <= innerWidth && sheet.scrollWidth <= sheet.clientWidth + 1,
  over,
  titles: names.length === 3 && names.every(n => n.getAttribute('title') === n.textContent),
  cut: names.filter(n => n.scrollWidth > n.clientWidth + 1 && getComputedStyle(n).textOverflow !== 'ellipsis').length,
  amounts: [...sheet.querySelectorAll('.model-val')].every(n => n.scrollWidth <= n.clientWidth + 1),
});
"""


@needs_chrome
@browser
def test_a_tools_card_holds_long_model_names_without_overflow(tmp_path):
    rep = demo_report("today")
    rep["providers"][0]["models"] = [
        {"key": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen", "tokens": 1_700_000, "valueUsd": 0.62, "complete": True},
        {"key": "antigravity:gemini-4-hydrogen-xhigh", "name": "Antigravity Gemini 4 Hydrogen Xhigh", "tokens": 1_500_000, "valueUsd": 0.48, "complete": True},
        {"key": "opencode:qwen/qwen3-235b-a22b-thinking-2507", "name": "OpenCode QWEN/QWEN3-235B-A22B-THINKING-2507", "tokens": 28_500_000, "valueUsd": 7.92, "complete": True},
    ]
    r = probe(build_page(pref="dark", report=rep, probe=CARD_OVERFLOW_PROBE, extra_css=FAST), 360, tmp_path, height=800)
    assert r == {"fits": True, "over": [], "titles": True, "cut": 0, "amounts": True}


UPDATE_FAILURE_PROGRESS_PROBE = """
await until(() => document.querySelector('.provider-row'));
await openSettings('general'); await wait(40);
await checkForUpdates(); await wait(30);
document.getElementById('updInstallBtn').click();
await wait(60);
const afterFailProgress = !!document.querySelector('.update-progress');
const afterFailError = (document.querySelector('#generalUpdatesSlot .setting-note.err') || {}).textContent || '';
burnrateHost.setUpdate({
  ok: true, current: '0.6.16', available: true, version: '0.6.17',
  notes: '', pageUrl: '', canInstall: true,
  progress: { phase: 'preparing restart', percent: null }
});
await wait(30);
const afterLateProgress = !!document.querySelector('.update-progress');
const btnDisabled = !!document.getElementById('updInstallBtn')?.disabled;
report({ afterFailProgress, afterFailError, afterLateProgress, btnDisabled });
"""


@needs_chrome
@browser
def test_install_update_failure_clears_progress_and_ignores_late_progress(tmp_path):
    api_js = """
    api.install_update = async function () {
      window.burnrateHost.setUpdate({
        ok: true, current: '0.6.16', available: true, version: '0.6.17',
        notes: '', pageUrl: '', canInstall: true,
        progress: { phase: 'preparing restart', percent: null }
      });
      return { ok: false, error: 'Update stopped while preparing.' };
    };
    """
    html = build_page(
        pref="dark",
        probe=UPDATE_FAILURE_PROGRESS_PROBE,
        api_js=api_js,
        extra_css=FAST,
        init={"theme": "dark", "update": {"kind": "wheel", "current": "0.6.16", "canAutoUpdate": True}},
    )
    r = probe(html, 380, tmp_path, height=800)
    assert r == {
        "afterFailProgress": False,
        "afterFailError": "Update stopped while preparing.",
        "afterLateProgress": False,
        "btnDisabled": False,
    }

