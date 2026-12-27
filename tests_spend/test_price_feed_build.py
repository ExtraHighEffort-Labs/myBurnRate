"""scripts/build_price_feed.py and price_sources.py: official pages to live rate cards."""

from __future__ import annotations

import importlib
import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from spend_app.pricing import PricingEngine, UnpricedModelError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    sources = importlib.import_module("price_sources")
    feed = importlib.import_module("build_price_feed")
finally:
    sys.path.remove(str(ROOT / "scripts"))

NOW = datetime(2026, 12, 21, 9, 30, tzinfo=UTC)
LATER = NOW + timedelta(minutes=15)

ANTHROPIC = """
| Model | Base input tokens | 5m cache writes | 1h cache writes | Cache hits and refreshes | Output tokens |
| :---- | :---- | :---- | :---- | :---- | :---- |
| Claude Opus 5.5 | {opus} / MTok | $5 / MTok | $8 / MTok | $0.20 / MTok<sup>2</sup> | $20 / MTok |
| Claude Opus 4.1 ([retired](https://platform.claude.com/x)) | $15 / MTok | $18.75 / MTok | $30 / MTok | $1.50 / MTok | $75 / MTok |
| Claude Haiku 5.5 (for prompts up to 100,000 tokens) | $0.10 / MTok | $0.125 / MTok | $0.20 / MTok | $0.01 / MTok | $0.50 / MTok |
| Claude Haiku 5.5 (for prompts over 100,000 tokens) | $0.50 / MTok | $0.625 / MTok | $1 / MTok | $0.05 / MTok | $2.50 / MTok |
{extra}
"""
OPUS_6 = "| Claude Opus 6 | $3 / MTok | $3.75 / MTok | $6 / MTok | $0.15 / MTok | $15 / MTok |"


def anthropic_page(opus: str = "$4", extra: str = "") -> str:
    return ANTHROPIC.format(opus=opus, extra=extra)


def cards(**changes) -> list[dict]:
    opus = {"model_key": "claude-opus-5-5", "aliases": ["opencode:claude-opus-5-5"], "input_per_mtok": "4",
            "cached_input_per_mtok": "0.2", "cache_write_per_mtok": "5", "cache_write_1h_per_mtok": "8",
            "output_per_mtok": "20", "effective_from": "2026-09-22T00:00:00Z",
            "source_url": "https://platform.claude.com/docs/en/about-claude/pricing", **changes}
    old = {"model_key": "claude-opus-4-1", "input_per_mtok": "15", "cached_input_per_mtok": "1.5", "cache_write_per_mtok": "18.75",
           "cache_write_1h_per_mtok": "30", "output_per_mtok": "75", "effective_from": "2026-01-01T00:00:00Z",
           "source_url": "https://platform.claude.com/docs/en/about-claude/pricing"}
    haiku = {"model_key": "claude-haiku-5-5", "input_per_mtok": "0.1", "cached_input_per_mtok": "0.01", "cache_write_per_mtok": "0.125",
             "cache_write_1h_per_mtok": "0.2", "output_per_mtok": "0.5", "long_context_threshold": 100000,
             "long_input_multiplier": 5, "long_output_multiplier": 5, "effective_from": "2026-10-07T00:00:00Z",
             "source_url": "https://platform.claude.com/docs/en/about-claude/pricing"}
    return [{"file": "anthropic.yaml", "provider": "anthropic", "exactness": "exact", "prices": [opus, old, haiku]}]


def run(documents, state, page, now=NOW, provider="anthropic"):
    return feed.build(documents, state, {provider: page}, now, version="1.0.0")


def engine(built) -> PricingEngine:
    return PricingEngine.from_documents((Path(d["file"]), d) for d in built["documents"])


# -- readers -----------------------------------------------------------------------------


def test_anthropic_names_tiers_and_footnotes_are_read() -> None:
    models = {m.model: m.rates for m in sources.anthropic(anthropic_page(), NOW).models}
    assert models["claude-opus-5-5"]["cached_input_per_mtok"] == Decimal("0.20")
    assert models["claude-opus-4-1"]["output_per_mtok"] == Decimal(75)
    haiku = models["claude-haiku-5-5"]
    assert (haiku["long_context_threshold"], haiku["long_input_multiplier"], haiku["long_output_multiplier"]) == (100_000, 5, 5)


def test_openai_long_context_and_missing_cached_price() -> None:
    columns = ("Model | Short context input | Short context output | Short context cached input | Short context 30m write | "
               "Short context 12h write | Long context input | Long context output | Long context cached input | "
               "Long context 30m write | Long context 12h write")
    rows = "\n".join(f"| gpt-x{n} | $2.00 | $10.00 | $0.10 | $2.50 | $5.00 | $4.00 | $15.00 | $0.20 | $5.00 | $10.00 |" for n in range(9))
    text = (f"### Standard pricing data\n\n| {columns} |\n{'| --- ' * 11}|\n{rows}\n"
            "| gpt-pro (<272K context length) | $30.00 | $180.00 | - | - | - | $60.00 | $270.00 | - | - | - |\n\n"
            "| Model | Input | Output | Cached input |\n| --- | --- | --- | --- |\n| gpt-old | $1.75 | $14.00 | $0.175 |\n\n"
            "### Fast pricing data\n\n"
            "| Category | Model | Input | Output | Cached input | 30m write | 12h write |\n| --- | --- | --- | --- | --- | --- | --- |\n"
            "| Cyber | gpt-cyber (short context) | $20.00 | $100.00 | $2.00 | $25.00 | $50.00 |\n"
            "| Cyber | gpt-cyber (long context) | $40.00 | $150.00 | $4.00 | $50.00 | $100.00 |\n"
            "| Cyber | gpt-small-cyber (short context) | $12.50 | $75.00 | $1.25 | - | - |\n"
            "| Cyber | gpt-small-cyber (long context) | - | - | - | - | - |\n"
            "| ChatGPT | chat-now | $5.00 | $30.00 | $0.50 | - | - |\n"
            "| Embedding | text-embedding-9 | $0.02 | - | - | - | - |\n")
    models = {m.model: m.rates for m in sources.openai(text, NOW).models}
    assert models["gpt-x1"]["long_context_threshold"] == 272_000 and models["gpt-x1"]["long_output_multiplier"] == Decimal("1.5")
    assert models["gpt-pro"]["cached_input_per_mtok"] == Decimal("30.00")  # no discount is not free
    assert models["gpt-old"]["cache_write_per_mtok"] == 0
    assert models["gpt-cyber"]["long_input_multiplier"] == 2
    assert models["gpt-small-cyber"].get("long_context_threshold") is None
    assert (models["chat-now"]["input_per_mtok"], models["chat-now"]["output_per_mtok"]) == (5, 30)  # names no context length
    assert not any("embedding" in model for model in models)


FAST = """
### Fast mode pricing

| Model | Input | Output |
| :---- | :---- | :---- |
| Claude Opus 5.5 | {fast} / MTok | $40 / MTok |

For Claude 4.6 and later models, specifying US-only inference with the `inference_geo` parameter incurs a 1.1x multiplier on all token pricing categories.
"""


def test_anthropic_fast_mode_and_us_only_become_multipliers() -> None:
    models = {m.model: m.rates for m in sources.anthropic(anthropic_page(extra=FAST.format(fast="$8")), NOW).models}
    assert (models["claude-opus-5-5"]["fast_multiplier"], models["claude-opus-5-5"]["us_multiplier"]) == (2, Decimal("1.1"))
    assert "fast_multiplier" not in models["claude-haiku-5-5"]
    assert "us_multiplier" not in models["claude-opus-4-1"]
    uneven = sources.anthropic(anthropic_page(extra=FAST.format(fast="$9")), NOW)
    assert "claude-opus-5-5" in uneven.problems  # one multiplier cannot say this


def test_openai_speeds_become_multipliers() -> None:
    long = "Model | Short context input | Short context output | Short context cached input | Short context 30m write | " \
           "Short context 12h write | Long context input | Long context output | Long context cached input | " \
           "Long context 30m write | Long context 12h write"

    def table(*rows: str) -> str:
        return f"\n\n| {long} |\n{'| --- ' * 11}|\n" + "\n".join(rows) + "\n\n"

    filler = [f"| gpt-x{n} | $2.00 | $10.00 | $0.25 | $2.50 | $5.00 | $4.00 | $15.00 | $0.50 | $5.00 | $10.00 |" for n in range(10)]
    text = ("<272K\n### Standard pricing data" + table(*filler)
            + "### Fast pricing data" + table("| gpt-x1 | $4.00 | $20.00 | $0.50 | $5.00 | $10.00 | $8.00 | $30.00 | $1.00 | $10.00 | $20.00 |",
                                              "| gpt-x2 | $5.00 | $25.00 | $0.625 | - | - | - | - | - | - | - |",
                                              "| gpt-x3 | $4.00 | $30.00 | $0.50 | - | - | - | - | - | - | - |")
            + "### Ultrafast pricing data" + table("| gpt-x1 | $12.00 | $60.00 | $1.50 | $15.00 | $30.00 | $24.00 | $90.00 | $3.00 | $30.00 | $60.00 |")
            + "#### Flex" + table("| gpt-x1 | $1.00 | $5.00 | $0.13 | $1.25 | $2.50 | $2.00 | $7.50 | $0.25 | $2.50 | $5.00 |",
                                "| gpt-x4 | $1.00 | $5.00 | - | - | - | - | - | - | - | - |"))
    page = sources.openai(text, NOW)
    models = {m.model: {k: v for k, v in m.rates.items() if k.startswith(("fast", "ultrafast", "flex"))} for m in page.models}
    assert models["gpt-x0"] == {}
    assert models["gpt-x1"] == {"fast_multiplier": 2, "fast_long_context": True, "ultrafast_multiplier": 6, "ultrafast_long_context": True,
                                "flex_multiplier": Decimal("0.5"), "flex_long_context": True}
    assert models["gpt-x2"] == {"fast_multiplier": Decimal("2.5"), "fast_long_context": False}
    assert "gpt-x3" in page.problems  # input at 2x and output at 3x
    assert models["gpt-x4"] == {"flex_multiplier": Decimal("0.5"), "flex_long_context": False}
    source = next(s for s in sources.SOURCES if s.provider == "openai")
    card = feed.new_row(source, "gpt-x4", next(m for m in page.models if m.model == "gpt-x4"), NOW, NOW)
    assert card["flex_long_context"] is False and "fast_long_context" not in card


def test_google_dated_and_tiered_cells() -> None:
    def section(name, price, output, cached):
        return (f"## {name} {{#{name}}}\n\n*[`{name}`](/docs/models/{name})*\n\nStandard\n\n<table><tr><th>Input price</th><th>n/a</th><th>{price}</th></tr>"
                f"<tr><td>Output price (including thinking tokens)</td><td>n/a</td><td>{output}</td></tr>"
                f"<tr><td>Context caching price</td><td>n/a</td><td>{cached}</td></tr></table>\n")

    dated = "${} through December 31, 2026. ${} starting January 1, 2027."
    text = "\n".join([
        section("gemini-a", dated.format("0.75", "1.50"), dated.format("3.75", "7.50"), dated.format("0.075", "0.15")),
        section("gemini-b", "$2.00, prompts <= 200k tokens $4.00, prompts > 200k tokens",
                "$12.00, prompts <= 200k tokens $18.00, prompts > 200k", "$0.20, prompts <= 200k tokens $0.40, prompts > 200k"),
        section("gemini-c", "$0.25 (text / image / video) $0.50 (audio)", "$1.50", "$0.025 (text / image / video) $0.05 (audio)"),
        section("gemini-d-image", "$0.30", "$30.00 (images)", "$0.03"),
        section("gemini-e", "$1.00", "$5.00", "Not available"),
    ])
    models = {m.model: m.rates for m in sources.google(text, NOW).models}
    assert models["gemini-a"]["input_per_mtok"] == Decimal("0.75")
    after = {m.model: m.rates for m in sources.google(text, datetime(2027, 1, 1, tzinfo=UTC)).models}
    assert after["gemini-a"]["output_per_mtok"] == Decimal("7.50")
    assert (models["gemini-b"]["long_context_threshold"], models["gemini-b"]["long_output_multiplier"]) == (200_000, Decimal("1.5"))
    assert models["gemini-c"]["input_per_mtok"] == Decimal("0.25")
    assert models["gemini-e"]["cached_input_per_mtok"] == Decimal("1.00")
    assert "gemini-d-image" not in models


def test_deepseek_peak_rows() -> None:
    text = ("<table><tr><td>MODEL</td><td>deepseek-flash <sup>(1)</sup></td><td>deepseek-pro</td></tr>"
            "<tr><td>PRICING</td><td>1M INPUT TOKENS (CACHE HIT)</td><td>OFF-PEAK</td><td>$0.003</td><td>$0.022</td></tr><tr><td>PEAK</td><td>$0.006</td><td>$0.044</td></tr>"
            "<tr><td>1M INPUT TOKENS (CACHE MISS)</td><td>OFF-PEAK</td><td>$0.15</td><td>$0.66</td></tr><tr><td>PEAK</td><td>$0.3</td><td>$1.32</td></tr>"
            "<tr><td>1M OUTPUT TOKENS</td><td>OFF-PEAK</td><td>$0.6</td><td>$1.98</td></tr><tr><td>PEAK</td><td>$1.2</td><td>$3.96</td></tr></table>")
    models = {m.model: m.rates for m in sources.deepseek(text, NOW).models}
    assert models["deepseek-flash"] == {"cached_input_per_mtok": Decimal("0.003"), "input_per_mtok": Decimal("0.15"),
                                        "output_per_mtok": Decimal("0.6"), "peak_multiplier": Decimal(2)}


def openrouter_page(*rows: dict) -> str:
    filler = [{"id": f"vendor/filler-{n}", "pricing": {"prompt": "0.000001", "completion": "0.000002"}} for n in range(60)]
    return json.dumps({"data": [*rows, *filler]})


def test_openrouter_skips_variants_and_reads_time_of_day_prices() -> None:
    low = {"prompt": "0.000000075", "completion": "0.0000003", "input_cache_read": "0.0000000075"}
    high = {"prompt": "0.00000015", "completion": "0.0000006", "input_cache_read": "0.000000015"}
    clock = [{**low, "utc_start": 1500, "utc_end": 100}, {**high, "utc_start": 100, "utc_end": 1500}]
    page = sources.openrouter(openrouter_page(
        {"id": "a/model:batch", "pricing": low}, {"id": "~a/model-latest", "pricing": low}, {"id": "a/router", "pricing": {"prompt": "-1", "completion": "-1"}},
        {"id": "a/free", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "a/picture", "pricing": low, "architecture": {"output_modalities": ["image"]}},
        {"id": "a/clock", "pricing": {**high, "overrides": clock}},  # read while the high price applied
        {"id": "a/both", "pricing": {**low, "overrides": [{**high, "min_prompt_tokens": 1000}, *clock]}},
    ), NOW)
    models = {m.model: m.rates for m in page.models if "filler" not in m.model}
    assert list(models) == ["a/clock"]
    assert models["a/clock"]["input_per_mtok"] == Decimal("0.075")
    assert (models["a/clock"]["peak_hours_utc"], models["a/clock"]["peak_multiplier"]) == ([[1, 15]], 2)
    assert list(page.problems) == ["a/both"]


@pytest.mark.parametrize("reader", ["anthropic", "openai", "xai", "zai", "deepseek", "google"])
def test_an_unknown_layout_is_refused(reader: str) -> None:
    with pytest.raises(sources.PageChanged):
        getattr(sources, reader)("<html>| Model | Something else |</html>", NOW)


# -- rules -------------------------------------------------------------------------------


def test_matching_prices_publish_the_packaged_cards_unchanged() -> None:
    built, state, review = run(cards(), {}, anthropic_page())
    assert built["automatic"] == [] and review == ""
    assert built["documents"] == cards()
    assert state["sources"]["anthropic"]["pending"] == {}


def test_a_new_model_is_priced_from_the_first_read() -> None:
    built, _state, _ = run(cards(), {}, anthropic_page(extra=OPUS_6))
    assert [(row["modelKey"], row["kind"]) for row in built["automatic"]] == [("claude-opus-6", "new")]
    price = engine(built).resolve("opencode:anthropic/claude-opus-6", NOW)
    assert (price.input_per_mtok, price.output_per_mtok, price.is_exact) == (3, 15, True)
    assert price.effective_from == datetime(2026, 12, 21, tzinfo=UTC)


def test_a_new_model_starts_when_the_page_was_last_seen_without_it() -> None:
    _, state, _ = run(cards(), {}, anthropic_page(), now=NOW - timedelta(days=2))
    built, _, _ = run(cards(), state, anthropic_page(extra=OPUS_6))
    assert engine(built).resolve("claude-opus-6", NOW).effective_from == NOW - timedelta(days=2)


def test_a_changed_price_needs_two_reads_and_keeps_history() -> None:
    first, state, _ = run(cards(), {}, anthropic_page("$5"))
    assert first["automatic"] == []
    second, state, _ = run(cards(), state, anthropic_page("$5"), now=LATER)
    assert [row["kind"] for row in second["automatic"]] == ["changed"]
    prices = engine(second)
    assert prices.resolve("claude-opus-5-5", NOW - timedelta(seconds=1)).input_per_mtok == 4
    after = prices.resolve("opencode:claude-opus-5-5", NOW)
    assert after.input_per_mtok == 5 and after.effective_from == NOW and after.cache_write_1h_per_mtok == 8
    # The next read agrees with the feed, so nothing more happens.
    third, state, _ = run(cards(), state, anthropic_page("$5"), now=LATER + timedelta(minutes=15))
    assert third["documents"] == second["documents"] and state["sources"]["anthropic"]["pending"] == {}


def test_a_one_off_wrong_read_changes_nothing() -> None:
    _, state, _ = run(cards(), {}, anthropic_page("$5"))
    built, state, _ = run(cards(), state, anthropic_page("$4"), now=LATER)
    assert built["automatic"] == [] and state["sources"]["anthropic"]["pending"] == {}


def test_a_scheduled_later_price_still_applies() -> None:
    documents = cards(effective_to="2027-01-01T00:00:00Z")
    documents[0]["prices"].append({**documents[0]["prices"][0], "input_per_mtok": "9", "effective_from": "2027-01-01T00:00:00Z"})
    del documents[0]["prices"][-1]["effective_to"]
    _, state, _ = run(documents, {}, anthropic_page("$5"))
    built, _, _ = run(documents, state, anthropic_page("$5"), now=LATER)
    prices = engine(built)
    assert prices.resolve("claude-opus-5-5", LATER).input_per_mtok == 5
    assert prices.resolve("claude-opus-5-5", datetime(2027, 1, 2, tzinfo=UTC)).input_per_mtok == 9


def test_a_large_move_waits_for_a_person() -> None:
    _, state, _ = run(cards(), {}, anthropic_page("$0.4"))
    built, state, review = run(cards(), state, anthropic_page("$0.4"), now=LATER)
    assert built["automatic"] == []
    assert "`claude-opus-5-5` was not changed" in review


def test_a_published_speed_reaches_the_cards_and_a_wild_one_does_not() -> None:
    page = anthropic_page(extra=OPUS_6 + FAST.format(fast="$8"))
    built, state, _ = run(cards(), {}, page)
    assert engine(built).resolve("claude-opus-6-us", LATER).output_per_mtok == Decimal("16.5")
    built, state, review = run(cards(), state, page, LATER)
    fast = engine(built).resolve("claude-opus-5-5-fast", LATER)
    assert (fast.input_per_mtok, fast.output_per_mtok, review) == (8, 40, "")
    dear = page.replace("$8 / MTok | $40", "$48 / MTok | $240")
    for now in (LATER + timedelta(minutes=15), LATER + timedelta(minutes=30)):
        built, state, review = run(cards(), state, dear, now)
    assert engine(built).resolve("claude-opus-5-5-fast", now).input_per_mtok == 8
    assert "`claude-opus-5-5` was not changed: fast_multiplier is 12" in review


def test_holidays_reach_the_app_through_the_feed() -> None:
    documents = [d for d in feed.packaged(ROOT / "pricing") if d["provider"] == "deepseek"]
    built, _, _ = feed.build(documents, {}, {}, NOW, version="1.0.0")
    prices = engine(json.loads(json.dumps(built)))
    holiday, workday = datetime(2027, 1, 1, 2, tzinfo=UTC), datetime(2027, 1, 4, 2, tzinfo=UTC)
    card = prices.resolve("deepseek:deepseek-flash", holiday)
    assert (card.is_peak(holiday), card.is_peak(workday)) == (False, True)


def test_a_persons_card_replaces_the_automatic_one() -> None:
    _, state, _ = run(cards(), {}, anthropic_page("$5"))
    _, state, _ = run(cards(), state, anthropic_page("$5"), now=LATER)
    edited = cards(input_per_mtok="5")
    built, state, _ = run(edited, state, anthropic_page("$5"), now=LATER + timedelta(minutes=15))
    assert built["automatic"] == [] and built["documents"] == edited and state["automatic"] == {}


def test_a_new_alias_on_the_card_keeps_the_automatic_price() -> None:
    _, state, _ = run(cards(), {}, anthropic_page("$5"))
    _, state, _ = run(cards(), state, anthropic_page("$5"), now=LATER)
    built, _, _ = run(cards(aliases=["work:opus"]), state, anthropic_page("$5"), now=LATER + timedelta(minutes=15))
    assert engine(built).resolve("work:opus", LATER).input_per_mtok == 5


def test_cards_a_person_locked_are_left_alone() -> None:
    documents = cards(automatic=False)
    _, state, _ = run(documents, {}, anthropic_page("$5"))
    built, _, _ = run(documents, state, anthropic_page("$5"), now=LATER)
    assert built["automatic"] == []


def test_a_shrunken_or_unreadable_page_keeps_the_last_prices() -> None:
    _, state, _ = run(cards(), {}, anthropic_page(extra=OPUS_6))
    only = "\n".join(anthropic_page().splitlines()[:4])
    built, state, _ = run(cards(), state, only, now=LATER)
    assert engine(built).resolve("claude-opus-6", LATER).input_per_mtok == 3
    assert built["sources"]["anthropic"]["ok"] is False
    built, state, review = run(cards(), state, RuntimeError("HTTP 500"), now=LATER + timedelta(days=2))
    assert "anthropic could not be read since" in review
    assert engine(built).resolve("claude-opus-6", LATER).input_per_mtok == 3


def openrouter_cards(price: str = "1", since: str = "2026-11-01T00:00:00Z") -> list[dict]:
    row = {"model_key": "openrouter:a/one", "input_per_mtok": price, "cached_input_per_mtok": "0.1", "cache_write_per_mtok": "0",
           "output_per_mtok": "2", "effective_from": since, "source_url": "https://openrouter.ai/api/v1/models?q=a/one"}
    return [*cards(), {"file": "openrouter.yaml", "provider": "openrouter", "exactness": "derived", "prices": [row]}]


def changed(built: dict) -> list[str]:
    return [row["effectiveFrom"] for row in built["automatic"] if row["kind"] == "changed"]


@pytest.mark.parametrize(("prompt", "since", "changes"), [
    ("0.00000101", "2026-11-01T00:00:00Z", 0),  # 1%: routing noise
    ("0.0000012", "2026-12-20T00:00:00Z", 0),  # moved again within a week
    ("0.0000012", "2026-11-01T00:00:00Z", 1),
])
def test_openrouter_noise_does_not_make_new_rows(prompt: str, since: str, changes: int) -> None:
    documents = openrouter_cards(since=since)
    page = openrouter_page({"id": "a/one", "pricing": {"prompt": prompt, "completion": "0.000002", "input_cache_read": "0.0000001"}})
    _, state, _ = run(documents, {}, page, provider="openrouter")
    built, state, _ = run(documents, state, page, now=LATER, provider="openrouter")
    assert changed(built) == []  # the cheapest host may be gone again within the hour
    built, _, _ = run(documents, state, page, now=NOW + timedelta(hours=24), provider="openrouter")
    assert changed(built) == [feed.stamp(NOW)] * changes


def test_an_openrouter_host_that_comes_and_goes_never_becomes_the_price() -> None:
    documents, state = openrouter_cards(), {}
    for hour in range(0, 60, 6):
        prompt = "0.0000005" if hour % 12 == 0 else "0.000001"
        page = openrouter_page({"id": "a/one", "pricing": {"prompt": prompt, "completion": "0.000002", "input_cache_read": "0.0000001"}})
        built, state, _ = run(documents, state, page, now=NOW + timedelta(hours=hour), provider="openrouter")
        assert changed(built) == []


def test_openrouter_only_asks_for_review_after_a_full_day_at_the_same_price() -> None:
    documents = openrouter_cards()
    original = {"prompt": "0.000001", "completion": "0.000002", "input_cache_read": "0.0000001"}

    def read(state, when, completion):
        page = openrouter_page({"id": "a/one", "pricing": {**original, "completion": completion}})
        return run(documents, state, page, now=when, provider="openrouter")

    _, state, review = read({}, NOW, "0.0000005")
    assert not review
    _, state, review = read(state, LATER, "0.0000006")
    assert not review
    before, pending, review = read(state, NOW + timedelta(days=1), "0.0000006")
    assert not review and not changed(before)
    built, state, review = read(pending, LATER + timedelta(days=1), "0.0000006")
    assert "`openrouter:a/one` was not changed: output moved from $2 to $0.6" in review
    assert not changed(built)
    # The review changed between heartbeats, even though the pending price did not.
    assert feed.meaningful(before, pending, "") != feed.meaningful(built, state, review)
    built, state, review = read(state, LATER + timedelta(days=1, minutes=15), original["completion"])
    assert not review and not changed(built) and not state["sources"]["openrouter"]["pending"]


@pytest.mark.parametrize(("prompt", "cache", "expected"), [
    ("0.000001", None, "1"),      # the discount alone disappeared
    ("0.0000005", None, "0.5"),  # the new host also lowered its input rate
    ("0.000001", "0", "0"),      # explicitly free reads stay free
])
def test_openrouter_updates_an_old_cache_discount(prompt, cache, expected) -> None:
    documents = openrouter_cards()
    documents[-1]["prices"][0]["cached_input_per_mtok"] = "0.4"
    pricing = {"prompt": prompt, "completion": "0.000002"}
    if cache is not None:
        pricing["input_cache_read"] = cache
    page = openrouter_page({"id": "a/one", "pricing": pricing})
    early, state, review = run(documents, {}, page, provider="openrouter")
    assert not review and not changed(early)
    built, state, review = run(documents, state, page, now=NOW + timedelta(days=1), provider="openrouter")
    assert not review and changed(built) == [feed.stamp(NOW)]
    prices = engine(built)
    assert prices.resolve("openrouter:a/one", NOW - timedelta(seconds=1)).cached_input_per_mtok == Decimal("0.4")
    assert prices.resolve("openrouter:a/one", NOW).cached_input_per_mtok == Decimal(expected)


def test_a_large_cache_discount_removal_still_needs_a_person() -> None:
    documents = openrouter_cards()
    page = openrouter_page({"id": "a/one", "pricing": {"prompt": "0.000001", "completion": "0.000002"}})
    _, state, review = run(documents, {}, page, provider="openrouter")
    assert not review
    built, _, review = run(documents, state, page, now=NOW + timedelta(days=1), provider="openrouter")
    assert "cached input moved from $0.1 to $1" in review
    assert not changed(built)


def test_an_openrouter_cache_discount_that_returns_before_confirmation_keeps_the_card() -> None:
    documents = openrouter_cards()
    pricing = {"prompt": "0.000001", "completion": "0.000002"}
    full = openrouter_page({"id": "a/one", "pricing": pricing})
    discounted = openrouter_page({"id": "a/one", "pricing": {**pricing, "input_cache_read": "0.0000001"}})
    _, state, _ = run(documents, {}, full, provider="openrouter")
    assert "openrouter:a/one" in state["sources"]["openrouter"]["pending"]
    built, state, review = run(documents, state, discounted, now=LATER, provider="openrouter")
    assert not changed(built) and not review and not state["sources"]["openrouter"]["pending"]


def test_an_openrouter_row_takes_no_short_name_from_a_maker_without_a_reader() -> None:
    """Kimi K3 was listed at $0.192 through one host while Moonshot and OpenCode charged $3."""
    page = openrouter_page({"id": "moonshotai/kimi-next", "pricing": {"prompt": "0.0000001", "completion": "0.000001"}})
    built, _, _ = run(openrouter_cards(), {}, page, provider="openrouter")
    prices = engine(built)
    assert prices.resolve("opencode:moonshotai/kimi-next", NOW).input_per_mtok == Decimal("0.1")
    for name in ("opencode:kimi-next", "kimi-next"):
        with pytest.raises(UnpricedModelError):
            prices.resolve(name, NOW)


def test_a_models_own_provider_takes_its_short_name_from_openrouter() -> None:
    documents = openrouter_cards()
    page = openrouter_page({"id": "anthropic/claude-opus-6", "pricing": {"prompt": "0.000004", "completion": "0.00002"}})
    built, state, _ = run(documents, {}, page, provider="openrouter")
    assert engine(built).resolve("claude-opus-6", NOW).provider == "openrouter"
    built, _, review = run(documents, state, anthropic_page(extra=OPUS_6), now=LATER)
    prices = engine(built)
    assert (prices.resolve("claude-opus-6", LATER).provider, prices.resolve("claude-opus-6", LATER).input_per_mtok) == ("anthropic", 3)
    assert prices.resolve("openrouter:anthropic/claude-opus-6", LATER).input_per_mtok == 4
    assert review == ""


def test_ending_cards_are_reported_only_without_a_successor() -> None:
    documents = cards(effective_to="2026-12-25T00:00:00Z")
    _, _, review = run(documents, {}, anthropic_page())
    assert "`claude-opus-5-5` ends 2026-12-25 00:00 UTC" in review
    documents[0]["prices"].append({**documents[0]["prices"][0], "effective_from": "2026-12-25T00:00:00Z", "effective_to": None})
    _, _, review = run(documents, {}, anthropic_page())
    assert "ends" not in review


def test_a_watched_page_reports_moved_prices_until_its_cards_change() -> None:
    documents = [*cards(), {"file": "meta.yaml", "provider": "meta", "exactness": "derived", "prices": []}]
    _, state, _ = feed.build(documents, {}, {"meta": "<p>$1.00 and $2.00</p>"}, NOW, version="1.0.0")
    _, state, review = feed.build(documents, state, {"meta": "<p>$1.00 and $3.00</p>"}, LATER, version="1.0.0")
    assert "meta: prices on https://dev.meta.ai" in review
    documents[-1]["prices"] = [{**cards()[0]["prices"][0], "model_key": "muse:x", "aliases": [], "source_url": "https://dev.meta.ai/docs"}]
    _, state, review = feed.build(documents, state, {"meta": "<p>$1.00 and $3.00</p>"}, LATER, version="1.0.0")
    assert review == ""


def test_a_service_that_ended_is_neither_watched_nor_a_missing_price() -> None:
    documents = [d for d in feed.packaged(ROOT / "pricing") if d["provider"] == "inception"]
    last_day, after = datetime(2026, 12, 28, 23, tzinfo=UTC), datetime(2026, 12, 29, 12, tzinfo=UTC)
    _, state, _ = feed.build(documents, {}, {"inception": "<p>$0.10</p>"}, last_day, version="1.0.0")
    _, state, review = feed.build(documents, state, {"inception": "<p>$0.20</p>"}, last_day + timedelta(minutes=15), version="1.0.0")
    assert "inception: prices on" in review and "mercury-3" not in review
    built, state, review = feed.build(documents, state, {"inception": "<p>goodbye $1</p>"}, after, version="1.0.0")
    assert review == "" and "inception" not in state["watched"]
    prices = engine(built)
    assert prices.resolve("inception:mercury-3", last_day).output_per_mtok == Decimal("0.35")  # history stays priced
    with pytest.raises(UnpricedModelError):
        prices.resolve("inception:mercury-3", after)


def test_a_watched_model_list_is_compared_by_its_prices() -> None:
    def listing(*models: tuple[str, str], size: int = 1) -> str:
        return json.dumps({"data": [{"id": name, "context_length": size, "pricing": {"input_nano_usd_per_token": rate}} for name, rate in models]})

    first = sources.amounts(listing(("a", "60"), ("b", "70")))
    assert len(first) == 2
    assert sources.amounts(listing(("b", "70"), ("a", "60"), size=2)) == first
    assert sources.amounts(listing(("a", "61"), ("b", "70"))) != first
    assert sources.amounts("{ not json") == []


def test_read_times_alone_are_not_worth_publishing() -> None:
    first = run(cards(), {}, anthropic_page())
    second = run(cards(), first[1], anthropic_page(), now=LATER)
    assert feed.meaningful(*first) == feed.meaningful(*second)
    changed = run(cards(), first[1], anthropic_page("$5"), now=LATER)
    assert feed.meaningful(*changed) != feed.meaningful(*first)  # the first sighting must be kept


def test_folding_writes_loadable_cards_that_need_no_automatic_rows(tmp_path: Path) -> None:
    (tmp_path / "anthropic.yaml").write_text(
        "provider: anthropic\nexactness: exact\nprices:\n"
        "  # A comment a person wrote.\n" + "".join(feed._yaml_row(row) for row in cards()[0]["prices"]), encoding="utf-8")
    documents = feed.packaged(tmp_path)
    page = anthropic_page("$5", extra=OPUS_6)
    _, state, _ = run(documents, {}, page)
    built, state, _ = run(documents, state, page, now=LATER)
    assert feed.write_cards(tmp_path, documents, state["automatic"], "2026-12-21") == ["anthropic.yaml"]
    assert "# A comment a person wrote." in (tmp_path / "anthropic.yaml").read_text(encoding="utf-8")
    folded = PricingEngine.load(tmp_path)
    for when in (NOW - timedelta(days=1), LATER):
        assert folded.resolve("claude-opus-5-5", when).input_per_mtok == engine(built).resolve("claude-opus-5-5", when).input_per_mtok
    assert folded.resolve("claude-opus-6", LATER).output_per_mtok == 15
    again, _, _ = run(feed.packaged(tmp_path), {}, page, now=LATER)
    assert again["automatic"] == []


def test_folding_keeps_a_name_with_brackets_loadable(tmp_path: Path) -> None:
    documents = cards(aliases=["claude-opus-5-5[1m]", "opencode:claude-opus-5-5"])
    (tmp_path / "anthropic.yaml").write_text(
        "provider: anthropic\nexactness: exact\nprices:\n" + "".join(feed._yaml_row(row) for row in documents[0]["prices"]), encoding="utf-8")
    documents = feed.packaged(tmp_path)
    _, state, _ = run(documents, {}, anthropic_page("$5"))
    _, state, _ = run(documents, state, anthropic_page("$5"), now=LATER)
    feed.write_cards(tmp_path, documents, state["automatic"], "2026-12-21")
    assert PricingEngine.load(tmp_path).resolve("claude-opus-5-5[1m]", LATER).input_per_mtok == 5


def test_every_source_has_packaged_cards_and_an_accepted_link() -> None:
    documents = feed.packaged(ROOT / "pricing")
    catalog = feed.Catalog(documents, {})
    for source in sources.SOURCES:
        assert any(d["provider"] == source.provider for d in documents), source.provider
        row = feed.new_row(source, "probe:new-model", sources.Listed("new-model", {"input_per_mtok": Decimal(1), "output_per_mtok": Decimal(2)}), NOW, NOW)
        PricingEngine.from_documents([(Path("probe"), {"provider": source.provider, "exactness": "derived", "prices": [row]})])
    catalog.engine()


def test_the_app_accepts_the_feed_built_from_the_packaged_cards() -> None:
    from spend_app import __version__, price_feed

    built, _state, _review = feed.build(
        feed.packaged(ROOT / "pricing"), {}, {"anthropic": anthropic_page(extra=OPUS_6)}, NOW, version=__version__
    )
    engine = price_feed.parse(json.loads(json.dumps(built)), PricingEngine.load(ROOT / "pricing"))
    assert engine.resolve("claude-opus-6", NOW).output_per_mtok == 15


def test_a_card_that_gains_a_long_prompt_tier_also_takes_how_the_prompt_is_counted() -> None:
    """Without the rule, a prompt whose cache writes carried it over the edge was billed at the short price."""
    page = anthropic_page().replace("| Claude Opus 5.5 |", "| Claude Opus 5.5 (for prompts up to 200,000 tokens) |", 1).replace(
        "| Claude Opus 4.1", "| Claude Opus 5.5 (for prompts over 200,000 tokens) | $8 / MTok | $10 / MTok | $16 / MTok | $0.40 / MTok | $40 / MTok |\n"
        "| Claude Opus 4.1", 1)
    _, state, _ = run(cards(), {}, page)
    built, state, _ = run(cards(), state, page, now=LATER)
    (row,) = [row for row in state["automatic"]["claude-opus-5-5"]["rows"]]
    assert row["long_context_threshold"] == 200000 and row["long_context_includes_cache_writes"] is True
    # 150,000 tokens read and 100,000 written: over the edge, by hand 150,000 x $8 + 100,000 x $10 per million.
    cost = engine(built).compute(model_key="claude-opus-5-5", occurred_at=LATER + timedelta(minutes=1), input_tokens=150_000,
                                 cached_input_tokens=0, cache_write_tokens=100_000, output_tokens=0)
    assert Decimal(str(cost)) == Decimal("2.2")
    # A card that has its tier keeps the rule a person wrote (Haiku's says nothing here).
    assert "claude-haiku-5-5" not in state["automatic"]


def test_writing_cards_does_not_wait_a_day_for_openrouter(tmp_path: Path, monkeypatch, capsys) -> None:
    pricing, pages = tmp_path / "pricing", tmp_path / "pages"
    pricing.mkdir()
    pages.mkdir()
    for document in openrouter_cards():
        (pricing / document["file"]).write_text(
            f"provider: {document['provider']}\nexactness: {document['exactness']}\nprices:\n"
            + "".join(feed._yaml_row(row) for row in document["prices"]), encoding="utf-8")
    (pages / "openrouter.txt").write_text(openrouter_page(
        {"id": "a/one", "pricing": {"prompt": "0.0000012", "completion": "0.000002", "input_cache_read": "0.0000001"}}), encoding="utf-8")
    assert feed.main(["--pricing", str(pricing), "--pages", str(pages), "--write-cards"]) == 0
    assert "openrouter.yaml" in capsys.readouterr().out
    rows = [row for document in feed.packaged(pricing) for row in document["prices"] if row["model_key"] == "openrouter:a/one"]
    assert [str(row["input_per_mtok"]) for row in rows] == ["1", "1.2"]
