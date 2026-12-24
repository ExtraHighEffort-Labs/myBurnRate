"""Compare another price in Plans: the arithmetic, what stops a conclusion, and that nothing is saved."""

from __future__ import annotations

import pytest

from spend_app.aggregate import PROVIDER_META
from spend_app.native_desktop import demo_report
from spend_app.plan_service import TOOLS
from spend_app.plans_value_groups import canonical_tool_key
from tests_spend.test_page_math import NOW, plain, run_page

OPEN = {"startDate": "2026-01-01", "endDate": None}

COMPARE = """
state.report = fixture.report;
state.period = fixture.report.period;
state.machine = fixture.report.machine;
state.planSettings.data = { plans: ["saved"] };
const calls = [];
window.pywebview.api = new Proxy(window.pywebview.api, { get: (api, name) => { if (name in api) calls.push(name); return api[name]; } });
Object.assign(document.getElementById("sheet"), { open: false, showModal() { this.open = true; }, close() { this.open = false; } });
document.getElementById("opsMenu").close = () => {};
const held = () => JSON.stringify([state.report, state.planSettings, state.planPeriod, planBook, [...pauseTest.ids]]);
const before = held();
CARD_ACTIONS["other-price"](fixture.key || "codex");
const card = document.getElementById("sheet").innerHTML;
const results = {};
for (const text of fixture.prices) {
  document.getElementById("otherPrice").value = text;
  paintOtherPrice();
  results[text] = [document.getElementById("otherPriceResult").innerHTML, document.getElementById("otherPrice").getAttribute("aria-invalid")];
}
return { card, results, unchanged: held() === before, calls: [...new Set(calls)] };
"""


def subscription(name="Codex Pro", key="codex", amount=200.0, *, cadence="monthly", monthly=None, **comparison) -> dict:
    return {
        "name": name, "toolKey": key, "amountUsd": amount, "cadence": cadence, "planState": "paid",
        "monthlyEquivalent": amount if monthly is None else monthly,
        "comparison": {"valueUsd": 600.0, "events": 40, "complete": True, "accruedUsd": 100.0, **OPEN, **comparison},
    }


def report(*subscriptions: dict, **extra) -> dict:
    """Half a 30-day month of use, for every computer, unless a case says otherwise."""
    return {
        "period": "month", "scope": "all-computers", "machine": "all", "timezone": "UTC",
        "activeFrom": "2026-11-22T12:00:00Z", "generatedAt": NOW,
        "total": {"events": 40, "tokens": 4_000_000, "valueUsd": 600.0, "complete": True},
        "tools": [{"key": "codex", "name": "Codex", "tokens": 4_000_000, "valueUsd": 600.0, "complete": True}],
        "providers": [], "providersAuthoritative": True, "machines": [],
        "plans": {"accruedUsd": 100.0, "accruedByTool": {"codex": 100.0}},
        "subscriptions": list(subscriptions), **extra,
    }


def compare(tmp_path, payload: dict, *prices: str, **extra) -> dict:
    out = run_page(tmp_path, COMPARE, fixture={"report": payload, "prices": list(prices), **extra},
                   api=("fetch_plans", "get_plan_settings", "change_plan"))
    out["results"] = {price: (plain(html), invalid) for price, (html, invalid) in out["results"].items()}
    return out


def test_the_other_fee_is_charged_for_the_same_paid_days(tmp_path):
    out = compare(tmp_path, report(subscription()), "100", "0", "1200.50")

    # $100 of a $200 plan is half a month, so $600 of value would pay for a $1,200 fee.
    assert out["results"]["100"][0] == (
        "12× what a $100 plan would cost" "Your plan now: 6.0×" "API value so far$600.00" "Your plan so far$100.00" "$100 plan so far$50.00"
        "At this pace, a fee up to $1,200.00 a month costs no more than API prices."
    )
    assert "At $0 a month there is no fee to compare with." in out["results"]["0"][0]
    assert "1.0× what a $1,200.50 plan would cost" in out["results"]["1200.50"][0]
    assert "The other plan’s limits are not known here. It might not cover this workload." in plain(out["card"])
    assert "switch" not in plain(out["card"]).lower()


def test_a_price_that_is_not_one_leaves_the_other_cost_unknown(tmp_path):
    out = compare(tmp_path, report(subscription()), "", "-1", "1000001")

    for text, (shown, invalid) in out["results"].items():
        # Only what is known: no row and no answer for the other price.
        assert "a fee up to $1,200.00 a month costs no more" in shown and "/mo" not in shown and "×" not in shown
        assert ("Enter a monthly price from $0 to $1,000,000." if text else "Enter a price to compare it.") in shown
        assert invalid == ("true" if text else "false")


def test_comparing_a_price_saves_nothing_and_writes_nothing(tmp_path):
    out = compare(tmp_path, report(subscription()), "100", "20")

    assert out["unchanged"] is True
    assert set(out["calls"]) <= {"fetch_plans", "get_plan_settings"}


def test_two_plans_on_one_source_count_their_usage_once(tmp_path):
    payload = report(subscription("Plan A", "zcode"), subscription("Plan B", "opencode", 100.0, accruedUsd=50.0))

    out = compare(tmp_path, payload, "150", key="opencode")

    # $150 of $300 a month is half a month. The $600 is not added up per plan.
    shown = out["results"]["150"][0]
    assert shown.startswith("API value so far$600.00Your plans so far$150.00$150 plan so far$75.00At this pace, a fee up to $1,200.00 a month")
    assert "the records do not say which plan paid" in shown and "×" not in shown
    assert "One price for these plans together" in plain(out["card"])


def test_a_yearly_price_is_averaged_by_month(tmp_path):
    out = compare(tmp_path, report(subscription(amount=2400.0, cadence="annual", monthly=200.0)), "100")

    assert "a fee up to $1,200.00 a month costs no more" in out["results"]["100"][0]
    assert "Quarterly and yearly prices are averaged by month." in plain(out["card"])


def without(plan: dict, *fields: str) -> dict:
    return {**plan, "comparison": {key: value for key, value in plan["comparison"].items() if key not in fields}}


@pytest.mark.parametrize(
    ("payload", "reason", "break_even"),
    [
        (report(subscription(complete=False)), "Part of this usage has no known price", "at least $1,200.00 a month"),
        (report(subscription(valueUsd=None, complete=False)), "This usage has no known price", None),
        (report(subscription(events=0, valueUsd=None)), "No usage was recorded in this period", None),
        (report(subscription(startDate="2026-12-01")), "covers only part of the period", "$1,200.00 a month"),
        (report(subscription(endDate="2026-12-06")), "covers only part of the period", "$1,200.00 a month"),
        (report(without(subscription(), "startDate", "endDate")), "does not say which days", "$1,200.00 a month"),
        (report(without(subscription(), "endDate")), "does not say which days", "$1,200.00 a month"),
        (report(without(subscription(), "accruedUsd")), "price or cost of this plan is not known", None),
        (report(subscription(cadence="biweekly") | {"monthlyEquivalent": None}), "price or cost of this plan is not known", None),
        (report({**subscription(), "comparison": None}), "price or cost of this plan is not known", None),
        (report(subscription(), activeFrom="2026-12-01T00:00:00Z"), "Less than 14 days", "$1,200.00 a month"),
        (report(subscription(), activeFrom=None), "Less than 14 days", "$1,200.00 a month"),
        (report(subscription(), hubCached=True), "saved copy", "$1,200.00 a month"),
        (report(subscription(), scope="local-fallback"), "other computers is not included", "$1,200.00 a month"),
    ],
    ids=["partial", "unpriced", "no usage", "started late", "ended early", "older hub", "no end date", "no cost",
         "no monthly price", "no comparison", "short", "no start", "cached", "one computer"],
)
def test_uncertain_figures_give_the_reason_and_no_conclusion(tmp_path, payload, reason, break_even):
    shown = compare(tmp_path, payload, "100")["results"]["100"][0]

    assert reason in shown and "Not enough for a conclusion." in shown
    assert "×" not in shown and "∞" not in shown and "NaN" not in shown
    assert (f"a fee up to {break_even} costs no more" in shown) if break_even else "a fee up to" not in shown


def test_the_plan_day_is_read_in_the_report_timezone(tmp_path):
    # 03:00 UTC on 1 November is still 31 October in New York.
    late = report(subscription(startDate="2026-11-01"), activeFrom="2026-11-01T03:00:00Z", timezone="America/New_York")
    on_time = report(subscription(startDate="2026-11-01"), activeFrom="2026-11-01T05:00:00Z", timezone="America/New_York")

    assert "covers only part" in compare(tmp_path, late, "100")["results"]["100"][0]
    assert "12× what a $100 plan would cost" in compare(tmp_path, on_time, "100")["results"]["100"][0]


def test_an_edited_plan_waits_for_a_fresh_report(tmp_path):
    out = run_page(tmp_path, """
    state.report = fixture.report; state.period = "month"; state.machine = "all"; otherPrice.key = "codex";
    return otherPriceResult("100");
    """, fixture={"report": report(subscription(), plans={"pending": True})})

    assert plain(out) == "Plan costs are not ready. Refresh usage, then try again."


def test_the_lowest_limit_is_only_ever_a_reading_of_now(tmp_path):
    weekly = {"limitKey": "weekly", "remainingPct": 62.4, "resetsAt": "2026-12-09T12:00:00Z"}
    provider = {"key": "codex", "name": "Codex", "windows": [
        weekly, {"limitKey": "5h", "remainingPct": 5, "resetsAt": "2026-12-07T09:00:00Z"},
        {"limitKey": "old", "remainingPct": 1, "readingAge": {"state": "unknown"}}, {"limitKey": "none", "remainingPct": None}]}

    known = compare(tmp_path, report(subscription(), providers=[provider]))
    assert "the lowest limit now has 62% left (Weekly)." in plain(known["card"])
    unknown = compare(tmp_path, report(subscription()))
    assert "lowest limit" not in plain(unknown["card"])


# ---- tools without a saved price ----------------------------------------------------

UNSAVED = """
state.report = fixture.report;
state.period = fixture.report.period;
state.machine = fixture.report.machine;
state.demo = !!fixture.demo;
renderPlans();
const box = document.getElementById("unsavedPlans");
return { hidden: box.hidden, html: box.innerHTML };
"""


def used(key: str, name: str, value: float | None, **extra) -> dict:
    return {"key": key, "name": name, "tokens": 9, "valueUsd": value, "complete": value is not None, **extra}


def unsaved(tmp_path, payload: dict, *, api=("fetch_plans", "get_plan_settings"), **extra) -> str:
    out = run_page(tmp_path, UNSAVED, fixture={"report": payload, **extra}, api=api)
    assert out["hidden"] is (not out["html"])
    return plain(out["html"])


def test_tools_with_value_and_no_saved_price_are_listed_once_per_source(tmp_path):
    payload = report(subscription(), {"name": "Free", "toolKey": "muse", "amountUsd": None, "planState": "no paid plan"}, tools=[
        used("codex-work", "Codex · Work", 9.0), used("claude-code", "Claude Code", 30.0),
        used("claude-code-work", "Claude Code · Work", None), used("muse", "Muse Code", 3.0), used("zcode", "ZCode", 50.0),
        used("grok", "Grok", None), used("openrouter", "OpenRouter", 8.0), used("antigravity", "Antigravity", 4.0),
        used("api:openai_admin", "OpenAI organization API", 70.0, organization=True),
    ], plans={"accruedUsd": 104.0, "accruedByTool": {"codex": 100.0, "antigravity": 4.0}})

    shown = unsaved(tmp_path, payload)

    # Antigravity had a price for part of the period, Muse is saved as free, and Grok's value is unknown.
    assert shown == ("No price savedAdd prices API value of tools without a plan price."
                     "ZCode$50Claude Code + Claude Code · Work$30+")


@pytest.mark.parametrize("case", ["one computer", "fallback", "pending", "older hub", "sample", "cannot edit"])
def test_missing_prices_are_only_named_when_they_are_known_to_be_missing(tmp_path, case):
    # Usage is recorded, but no price was charged for it.
    payload = report(plans={"accruedUsd": 0.0, "accruedByTool": {}})
    assert unsaved(tmp_path, payload).startswith("No price saved")
    options = {}
    if case == "one computer":
        payload["machine"] = "laptop"
        options["api"] = ("get_plan_settings",)
    elif case == "fallback":
        payload["scope"] = "local-fallback"
    elif case == "pending":
        payload["plans"] = {"pending": True}
    elif case == "older hub":
        del payload["subscriptions"]
    elif case == "sample":
        options["demo"] = True
    else:
        options["api"] = ("fetch_plans",)

    assert unsaved(tmp_path, payload, **options) == ""


def test_the_page_knows_which_tools_a_plan_can_be_saved_for(tmp_path):
    payg = {key for key, meta in PROVIDER_META.items() if meta["isPayg"]}
    expected = {canonical_tool_key(tool) for tool in TOOLS} - payg - {"custom"}

    assert set(run_page(tmp_path, "return PLAN_TOOLS;")) == expected


def test_the_sample_plans_can_be_compared(tmp_path):
    sample = {**demo_report("month"), "machine": "all"}

    out = compare(tmp_path, sample, "100", key="codex")

    assert "× what a $100 plan would cost" in out["results"]["100"][0]
    shared = compare(tmp_path, sample, "100", key="claude-code")
    assert "do not say which plan paid" in shared["results"]["100"][0]


def test_a_common_price_is_one_press_away(tmp_path):
    out = run_page(tmp_path, """
    state.report = fixture; state.period = "month"; state.machine = "all"; otherPrice.key = "codex";
    tryPrice(COMMON_PRICES[1]);
    return [document.getElementById("otherPrice").value, document.getElementById("otherPriceResult").innerHTML];
    """, fixture=report(subscription()))
    assert float(out[0]) == 100 and "12× what a $100 plan would cost" in plain(out[1])
