"""Native quota cards with the embedded font at compact window widths."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from spend_app.native_desktop import DemoClient
from spend_app.native_onboarding import demo_setup_scan_data
from spend_app.wealthfront_window import merge_provider_entries
from tests_spend.browser_runtime import CHROME
from tests_spend.d2_fixtures import OVERVIEW
from tests_spend.test_wealthfront_ui import FAST, build_page, needs_chrome, probe

pytestmark = pytest.mark.browser


def _quota_report() -> dict:
    now = datetime.now(UTC)
    definitions = [
        ("gemini-5h", "Antigravity Gemini models · Five-hour remaining", 7, 26_300_000),
        (
            "gemini-weekly",
            "Antigravity Gemini models · Weekly remaining",
            56,
            565_400_000,
        ),
        ("3p-5h", "Antigravity Claude/GPT models · Five-hour remaining", 0, 0),
        (
            "3p-weekly",
            "Antigravity Claude/GPT models · Weekly remaining",
            45,
            46_000_000,
        ),
    ]
    rows = [
        {
            "limitKey": key,
            "label": label,
            "pct": used,
            "unit": "pct",
            "resetsAt": (now + timedelta(hours=3, minutes=34)).isoformat(),
        }
        for key, label, used, _ in definitions
    ]
    report = DemoClient().snapshot("today", "all")
    report["providers"] = merge_provider_entries(
        {"tools": []},
        {
            "capacity": [
                {"providerKey": "antigravity", "title": "Antigravity", "rows": rows}
            ]
        },
        {
            "windowTokens": {
                "antigravity": {
                    key: {"tokens": tokens} for key, _, _, tokens in definitions
                }
            }
        },
    )
    return report


QUOTA_FIT_PROBE = (
    OVERVIEW
    + """
await document.fonts.ready;
await document.fonts.load('600 11px "JetBrains Mono"');   // only code in messages uses it, so nothing here has asked for it yet
const out = { fonts: ['Inter', 'Manrope', 'JetBrains Mono'].filter(f => document.fonts.check(`600 11px "${f}"`)),
  quotas: toolCard('antigravity').quotas.map(q => [q.name, q.left, q.fill]), cases: [] };
const sheet = document.getElementById('sheet');
for (const width of [304, 320, 336, 360, 364, 380, 440, 480]) {
  await setWidth(width);
  const box = sheet.getBoundingClientRect(), issues = [];
  for (const row of sheet.querySelectorAll('.quota')) {
    const key = row.dataset.limit, parts = [...row.querySelectorAll('.meter-row > *')].map(e => e.getBoundingClientRect());
    parts.forEach((p, i) => {
      if (p.left < box.left || p.right > box.right) issues.push('outside:' + key);
      for (const q of parts.slice(i + 1)) if (p.right > q.left + 1 && p.left < q.right - 1 && p.bottom > q.top + 1 && p.top < q.bottom - 1) issues.push('overlap:' + key);
    });
    for (const el of row.querySelectorAll('b, strong, span')) if (el.scrollWidth > el.clientWidth + 1 && getComputedStyle(el).overflowX !== 'visible') issues.push('cut:' + key);
    if (row.querySelector('.bar').getBoundingClientRect().width < box.width * 0.8) issues.push('bar:' + key);
  }
  if (sheet.scrollWidth > sheet.clientWidth + 1 || box.left < 0 || box.right > innerWidth) issues.push('sheet');
  out.cases.push({ width, inner: innerWidth, issues });
}
report(out);
"""
)


def test_quota_rows_fit_their_card_with_the_embedded_fonts(tmp_path):
    if not CHROME.exists():
        pytest.skip("Google Chrome is needed for native quota layout evidence")
    r = probe(build_page(pref="dark", report=_quota_report(), probe=QUOTA_FIT_PROBE, extra_css=FAST), 380, tmp_path, height=640)
    assert r["fonts"] == ["Inter", "Manrope", "JetBrains Mono"]
    assert [q[:2] for q in r["quotas"]] == [
        ["Gemini · Five-hour limit", "93% left"],
        ["Gemini · Weekly limit", "44% left"],
        ["Claude / GPT · Five-hour limit", "100% left"],
        ["Claude / GPT · Weekly limit", "55% left"],
    ]
    for case in r["cases"]:
        assert case["inner"] == case["width"] and case["issues"] == [], case


SETTINGS_SCROLL_PROBE = """
document.getElementById('settingsBtn').click();
const body = document.getElementById('sheetBody');
const tabs = document.querySelector('.sheet-tabs');
await until(() => body.querySelector('.source-row') && document.getElementById('src_consent_opencode_go'));
const [sources, scan] = body.children;
const configureButtons = [...sources.querySelectorAll('[id^="cfg_"]')];
const firstConfigure = configureButtons[0];
const lastConfigure = configureButtons.at(-1);
const tabsTop = tabs.getBoundingClientRect().top;
const viewportTop = body.getBoundingClientRect().top;
body.scrollTop = lastConfigure.getBoundingClientRect().top - viewportTop - 12;
const button = lastConfigure.getBoundingClientRect();
const configureHit = document.elementFromPoint(button.left + button.width / 2, button.top + button.height / 2);
firstConfigure.focus();
body.scrollTop = body.scrollHeight;
const out = {
  scrollTop: body.scrollTop,
  cardOverflow: [sources, scan].map(card => card.scrollHeight - card.clientHeight),
  configureReachable: lastConfigure.contains(configureHit),
  scanBottomVisible: scan.getBoundingClientRect().bottom <= body.getBoundingClientRect().bottom,
  tabsPinned: tabs.getBoundingClientRect().top === tabsTop,
};
await h11RefreshSetupScan(true);
out.refreshedScrollTop = body.scrollTop;
out.focusRestored = document.activeElement.id === firstConfigure.id;
report(out);
"""


@needs_chrome
def test_sources_settings_scrolls_to_both_cards_at_minimum_window_size(tmp_path):
    scan = json.dumps(demo_setup_scan_data())
    html = build_page(
        pref="dark",
        init={"demo": False},
        settings={"ok": True, **DemoClient().request("/api/connections")},
        api_js=f"api.get_setup_scan = async () => ({scan});",
        probe=SETTINGS_SCROLL_PROBE,
        extra_css=FAST,
    )
    result = probe(html, 380, tmp_path, height=520)
    assert result["scrollTop"] > 0, result
    assert result["cardOverflow"] == [0, 0], result
    assert result["configureReachable"], result
    assert result["scanBottomVisible"], result
    assert result["tabsPinned"], result
    assert result["refreshedScrollTop"] == result["scrollTop"], result
    assert result["focusRestored"], result
