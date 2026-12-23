"""Models that charge differently at several prompt lengths, from the provider's list to the shown cost.

The rates below were read from OpenRouter's model list on 2026-12-22. Every expected total is
worked out by hand from them (tokens / 1,000,000 x rate), never with the code under test.
"""

from __future__ import annotations

import importlib
import json
import sys
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from spend_app import price_feed
from spend_app.pricing import PricingEngine, UncertainAggregatePriceError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    sources = importlib.import_module("price_sources")
    feed = importlib.import_module("build_price_feed")
finally:
    sys.path.remove(str(ROOT / "scripts"))

NOW = datetime(2026, 12, 22, 9, 30, tzinfo=UTC)
LATER = NOW + timedelta(hours=24)  # how long a changed OpenRouter price must stand
FLASH = "openrouter:qwen/qwen3.7-flash"
TIERS = [
    {"min_prompt_tokens": 32_001, "input_per_mtok": "0.1", "cached_input_per_mtok": "0.02", "cache_write_per_mtok": "0.125", "output_per_mtok": "0.4"},
    {"min_prompt_tokens": 256_001, "input_per_mtok": "0.2", "cached_input_per_mtok": "0.04", "cache_write_per_mtok": "0.25", "output_per_mtok": "0.8"},
]


def card(**changes) -> dict:
    return {"model_key": FLASH, "input_per_mtok": "0.03", "cached_input_per_mtok": "0.006", "cache_write_per_mtok": "0.038",
            "output_per_mtok": "0.13", "context_tiers": deepcopy(TIERS), "effective_from": "2026-11-01T00:00:00Z",
            "source_url": "https://openrouter.ai/api/v1/models?q=qwen/qwen3.7-flash", **changes}


def document(*rows: dict) -> dict:
    return {"file": "openrouter.yaml", "provider": "openrouter", "exactness": "derived", "prices": list(rows)}


def engine(*rows: dict) -> PricingEngine:
    return PricingEngine.from_documents([(Path("openrouter.yaml"), document(*rows))])


def cost(prices: PricingEngine, tokens: int, cached: int = 0, writes: int = 0, output: int = 0, **bucket) -> Decimal:
    return prices.compute(model_key=FLASH, occurred_at=NOW, input_tokens=tokens, cached_input_tokens=cached,
                          cache_write_tokens=writes, output_tokens=output, **bucket)


def listed(model: str, base: dict, *overrides: dict) -> str:
    """OpenRouter's list with one real entry; its prices are USD per token."""
    filler = [{"id": f"vendor/filler-{n}", "pricing": {"prompt": "0.000001", "completion": "0.000002"}} for n in range(60)]
    return json.dumps({"data": [{"id": model, "pricing": {**base, "overrides": list(overrides)}}, *filler]})


FLASH_BASE = {"prompt": "0.00000003", "completion": "0.00000013", "input_cache_read": "0.000000006", "input_cache_write": "0.000000038"}
FLASH_PAGE = listed(
    "qwen/qwen3.7-flash", FLASH_BASE,
    {"min_prompt_tokens": 256_000, "prompt": "0.0000002", "completion": "0.0000008", "input_cache_read": "0.00000004", "input_cache_write": "0.00000025"},
    {"min_prompt_tokens": 32_000, "prompt": "0.0000001", "completion": "0.0000004", "input_cache_read": "0.00000002", "input_cache_write": "0.000000125"},
)


def read(page: str, model: str) -> dict:
    found = sources.openrouter(page, NOW)
    assert found.problems == {}
    return next(item.rates for item in found.models if item.model == model)


# -- what a request costs ----------------------------------------------------------------


@pytest.mark.parametrize(("tokens", "cached", "writes", "output", "expected"), [
    (32_000, 0, 0, 1_000, "0.00109"),  # 0.00096 + 0.00013: the last short prompt
    (32_001, 0, 0, 1_000, "0.0036001"),  # 0.0032001 + 0.0004: the whole request moves, not one token
    (256_000, 200_000, 0, 1_000, "0.01"),  # 56K x 0.1 + 200K x 0.02 + 0.0004
    (256_001, 200_000, 0, 1_000, "0.0200002"),  # 56,001 x 0.2 + 200K x 0.04 + 0.0008
    (30_000, 0, 2_000, 0, "0.000976"),  # cache writes are part of the prompt: 32,000 in all
    (30_000, 0, 2_001, 0, "0.003250125"),  # 30K x 0.1 + 2,001 x 0.125
    (0, 0, 0, 0, "0"),
])
def test_each_request_is_charged_at_the_tier_its_whole_prompt_reaches(tokens, cached, writes, output, expected) -> None:
    assert cost(engine(card()), tokens, cached, writes, output) == Decimal(expected)


def test_a_bucket_of_requests_never_guesses_a_tier() -> None:
    prices = engine(card())
    assert cost(prices, 32_000, request_bucket=True) == Decimal("0.00096")  # every request in it was shorter still
    assert cost(prices, 40_000, request_bucket=True, request_count=1) == Decimal("0.004")
    with pytest.raises(UncertainAggregatePriceError):
        cost(prices, 40_000, request_bucket=True)


def test_the_charged_tier_is_what_cache_savings_are_measured_with() -> None:
    price, _, multiplier = engine(card()).price_and_components(
        model_key=FLASH, occurred_at=NOW, input_tokens=300_000, cached_input_tokens=200_000, cache_write_tokens=0, output_tokens=0)
    # 200K cached tokens at 0.2 - 0.04, not at 0.03 - 0.006.
    assert (price.input_per_mtok, price.cached_input_per_mtok, multiplier) == (Decimal("0.2"), Decimal("0.04"), 1)


@pytest.mark.parametrize(("spoil", "reason"), [
    (lambda row: row.update(context_tiers=[]), "non-empty list"),
    (lambda row: row.update(long_context_threshold=1000), "both context_tiers"),
    (lambda row: row["context_tiers"].reverse(), "must be positive and increase"),
    (lambda row: row["context_tiers"][0].update(min_prompt_tokens=0), "must be positive and increase"),
    (lambda row: row["context_tiers"][1].pop("cached_input_per_mtok"), "cached_input_per_mtok"),
    (lambda row: row["context_tiers"][1].update(output_per_mtok="-1"), "output_per_mtok"),
    (lambda row: row["context_tiers"][0].update(input="1"), "allow only"),
    (lambda row: row["context_tiers"][0].update(cache_write_1h_per_mtok="1"), "exactly when the card does"),
    (lambda row: row.update(cache_write_1h_per_mtok="1"), "exactly when the card does"),
])
def test_an_incomplete_tier_is_refused_instead_of_charging_the_short_price(spoil, reason) -> None:
    row = card()
    spoil(row)
    with pytest.raises(ValueError, match=reason):
        engine(row)


# -- reading them ------------------------------------------------------------------------


def test_openrouter_tiers_start_just_above_the_length_it_names() -> None:
    """Its schema: a tier applies when the prompt is strictly longer than ``min_prompt_tokens``."""
    found = read(FLASH_PAGE, "qwen/qwen3.7-flash")
    assert [tier["min_prompt_tokens"] for tier in found["context_tiers"]] == [32_001, 256_001]
    assert feed._tiers(found["context_tiers"]) == feed._tiers(TIERS)


def test_a_price_a_tier_leaves_out_stays_at_the_base_price() -> None:
    """As listed for gemini-3.1-pro-preview, whose long prompts keep the short cache-write price."""
    page = listed("google/gemini-x", {"prompt": "0.000002", "completion": "0.000012", "input_cache_read": "0.0000002", "input_cache_write": "0.000000375"},
                  {"min_prompt_tokens": 200_000, "prompt": "0.000004", "completion": "0.000018", "input_cache_read": "0.0000004"})
    assert read(page, "google/gemini-x")["context_tiers"] == [
        {"min_prompt_tokens": 200_001, "input_per_mtok": 4, "cached_input_per_mtok": Decimal("0.4"),
         "cache_write_per_mtok": Decimal("0.375"), "output_per_mtok": 18}]


def test_one_shared_multiplier_stays_a_simple_card() -> None:
    page = listed("openai/gpt-x", {"prompt": "0.000001", "completion": "0.000005", "input_cache_read": "0.0000001"},
                  {"min_prompt_tokens": 272_000, "prompt": "0.000002", "completion": "0.0000075", "input_cache_read": "0.0000002"})
    found = read(page, "openai/gpt-x")
    assert "context_tiers" not in found
    assert (found["long_context_threshold"], found["long_context_inclusive"], found["long_context_includes_cache_writes"]) == (272_000, False, True)
    assert (found["long_input_multiplier"], found["long_output_multiplier"]) == (2, Decimal("1.5"))


@pytest.mark.parametrize("override", [
    {"min_prompt_tokens": 1000, "prompt": "0.000001", "region": "eu"},
    {"min_prompt_tokens": "1000", "prompt": "0.000001"},
    {"prompt": "0.000001"},
])
def test_a_tier_with_a_condition_nobody_has_read_is_left_to_a_person(override) -> None:
    assert list(sources.openrouter(listed("a/odd", FLASH_BASE, override), NOW).problems) == ["a/odd"]


# -- the live feed -----------------------------------------------------------------------


def build(documents: list[dict], page: str) -> tuple[dict, dict, str]:
    """Two reads a day apart, because one read never changes a price."""
    _, state, _ = feed.build(documents, {}, {"openrouter": page}, NOW, version="1.0.0")
    return feed.build(documents, state, {"openrouter": page}, LATER, version="1.0.0")


def flat() -> dict:
    row = card()
    del row["context_tiers"]
    return row


def test_a_flat_card_gains_its_tiers_and_keeps_its_history() -> None:
    built, state, review = build([document(flat())], FLASH_PAGE)
    assert review == ""
    prices = PricingEngine.from_documents((Path(d["file"]), price_feed._with_tiers(d)) for d in built["documents"])
    spend = lambda when: prices.compute(model_key=FLASH, occurred_at=when, input_tokens=300_000, cached_input_tokens=0, cache_write_tokens=0, output_tokens=0)
    assert spend(NOW - timedelta(days=1)) == Decimal("0.009")  # 300K x 0.03, as that card said
    assert spend(LATER) == Decimal("0.06")  # 300K x 0.2
    assert {row["model_key"] for row in state["automatic"][FLASH]["rows"]} == {FLASH}


def test_an_app_that_cannot_read_tiers_never_sees_the_short_price_for_them() -> None:
    built, _, _ = build([document(flat())], FLASH_PAGE)
    openrouter = built["documents"][0]
    assert not any("context_tiers" in row for row in openrouter["prices"])
    older_app = PricingEngine.from_documents([(Path("openrouter.yaml"), {k: v for k, v in openrouter.items() if k != "tieredPrices"})])
    with pytest.raises(LookupError):
        older_app.resolve(FLASH, LATER)  # unpriced and shown as such, not five times too cheap


def test_a_single_tier_leaves_older_apps_the_form_they_know() -> None:
    row = card(context_tiers=[{**TIERS[0], "min_prompt_tokens": 200_001}])
    shown = feed.published(document(row))
    twin = shown["prices"][0]
    assert (twin["long_context_threshold"], twin["long_context_includes_cache_writes"]) == (200_000, True)
    assert Decimal(str(twin["long_input_multiplier"])) == round(Decimal("0.1") / Decimal("0.03"), 9)
    exact = PricingEngine.from_documents([(Path("openrouter.yaml"), price_feed._with_tiers(shown))])
    assert len(exact.prices) == 1 and cost(exact, 300_000, output=1_000) == Decimal("0.0304")


def test_the_app_checks_tiered_prices_as_strictly_as_the_others() -> None:
    from spend_app import __version__

    packaged = PricingEngine.load(ROOT / "pricing")
    documents = [feed.published(item) for item in feed.packaged(ROOT / "pricing")]
    good = {"schema": 1, "catalogVersion": __version__, "documents": documents, "automatic": []}
    price_feed.parse(json.loads(json.dumps(good, default=str)), packaged)
    for spoil in (lambda item: item.update(tieredPrices="all"), lambda item: item.update(tieredPrices=[card(input_per_mtok="-1")]),
                  lambda item: item.update(tieredPrices=[{"model_key": "x"}])):
        bad = json.loads(json.dumps(good, default=str))
        spoil(next(item for item in bad["documents"] if item["provider"] == "openrouter"))
        with pytest.raises(price_feed.FeedRejected):
            price_feed.parse(bad, packaged)


def test_folding_keeps_every_tier_and_how_a_prompt_is_counted(tmp_path: Path) -> None:
    simple = listed("openai/gpt-x", {"prompt": "0.000001", "completion": "0.000005", "input_cache_read": "0.0000001"},
                    {"min_prompt_tokens": 272_000, "prompt": "0.000002", "completion": "0.0000075", "input_cache_read": "0.0000002"})
    page = json.dumps({"data": json.loads(FLASH_PAGE)["data"] + json.loads(simple)["data"][:1]})
    (tmp_path / "openrouter.yaml").write_text(
        "provider: openrouter\nexactness: derived\nprices:\n" + feed._yaml_row(flat()), encoding="utf-8")
    documents = feed.packaged(tmp_path)
    _, state, _ = build(documents, page)
    feed.write_cards(tmp_path, documents, state["automatic"], "2026-12-22")
    folded = PricingEngine.load(tmp_path)
    assert folded.resolve(FLASH, LATER).context_tiers[1][0] == 256_001
    spend = lambda when: folded.compute(model_key=FLASH, occurred_at=when, input_tokens=300_000, cached_input_tokens=0,
                                        cache_write_tokens=0, output_tokens=1_000)
    assert spend(NOW - timedelta(days=1)) == Decimal("0.00913")  # 0.009 + 0.00013, the flat card's price
    assert spend(LATER) == Decimal("0.0608")  # 0.06 + 0.0008
    assert folded.resolve("openrouter:openai/gpt-x", LATER).long_context_includes_cache_writes is True
    again, _, review = build(feed.packaged(tmp_path), page)
    assert again["automatic"] == [] and review == ""


def test_folding_refuses_a_field_it_would_lose() -> None:
    with pytest.raises(ValueError, match="cannot write"):
        feed._yaml_row(card(new_condition="eu"))


# -- what still needs a person -----------------------------------------------------------


def summarize(output: str = "0") -> str:
    return listed("scaledown/summarize", {"prompt": "0.00000004", "completion": output})


def test_a_model_that_bills_one_side_needs_a_person_once() -> None:
    key = "openrouter:scaledown/summarize"
    built, _, review = build([document(flat())], summarize())
    assert "`scaledown/summarize` (openrouter) was not added: only some of its prices are zero" in review
    assert all(row["model_key"] != key for item in built["documents"] for row in item["prices"])
    known = {**flat(), "model_key": key, "input_per_mtok": "0.04", "cached_input_per_mtok": "0.04", "cache_write_per_mtok": "0", "output_per_mtok": "0"}
    _, _, review = build([document(flat(), known)], summarize())
    assert review == ""  # the card says the same, so nothing is left to decide
    built, _, _ = build([document(flat(), known)], summarize("0.000001"))
    assert [row["output_per_mtok"] for row in built["documents"][0]["prices"] if row["model_key"] == key] == ["0", "1"]


def test_a_locked_card_settles_a_model_the_reader_cannot_express() -> None:
    odd = listed("qwen/qwen3.7-flash", FLASH_BASE, {"min_prompt_tokens": 1000, "prompt": "0.000001", "region": "eu"})
    _, _, review = build([document(flat())], odd)
    assert "qwen/qwen3.7-flash" in review
    _, _, review = build([document({**flat(), "automatic": False})], odd)
    assert review == ""


@pytest.mark.parametrize(("change", "why"), [
    ({"prompt": "0.00000002"}, "costs less than a shorter one"),
    ({"prompt": "0.0000004", "completion": "0.000004", "input_cache_read": "0.00000002"}, "more than ten times higher"),
    ({"prompt": "0.0000001", "input_cache_read": "0.0000002"}, "cached input costs more than input"),
])
def test_an_implausible_tier_waits_for_a_person(change, why) -> None:
    tier = {"min_prompt_tokens": 32_000, "prompt": "0.0000001", "completion": "0.0000004", "input_cache_read": "0.00000002", "input_cache_write": "0.000000125"}
    built, _, review = build([document(flat())], listed("qwen/qwen3.7-flash", FLASH_BASE, tier | change))
    assert why in review and FLASH not in {row["modelKey"] for row in built["automatic"]}
