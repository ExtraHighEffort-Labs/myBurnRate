"""The packaged cards against prices worked out by hand from the providers' own pages.

Each total is for 100,000 fresh and 100,000 cached input tokens and 1,000 output tokens, so
it is a tenth of the input price, plus a tenth of the cached price, plus a thousandth of the
output price. The pages and their archived copies are named next to the cards.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from spend_app.pricing import PricingEngine, UnpricedModelError

PRICING = Path(__file__).resolve().parents[1] / "pricing"


@pytest.fixture(scope="module")
def prices() -> PricingEngine:
    return PricingEngine.load(PRICING)


def total(prices: PricingEngine, model: str, at: str, fresh: int = 100_000) -> Decimal:
    return prices.compute(model_key=model, occurred_at=datetime.fromisoformat(at).replace(tzinfo=UTC),
                          input_tokens=fresh + 100_000, cached_input_tokens=100_000, cache_write_tokens=0, output_tokens=1_000)


@pytest.mark.parametrize(("model", "at", "expected"), [
    # Codex Auto-review ran on GPT-5.4 until OpenAI moved it to GPT-5.6 Luna on July 30.
    ("codex-auto-review", "2026-07-29T23:59:59", "0.29"),
    ("codex-auto-review", "2026-07-30T00:00:00", "0.0232"),
    # Older Codex history: the models of 2025 and early 2026 from their launch days.
    ("gpt-5-codex", "2025-10-01T00:00:00", "0.1475"),
    ("gpt-5.1-codex-mini", "2025-11-13T00:00:00", "0.0295"),
    ("gpt-5.2-codex", "2026-02-01T00:00:00", "0.2065"),
    ("gpt-5.3-codex", "2026-02-24T00:00:00", "0.2065"),
    ("gpt-5.4", "2026-03-05T00:00:00", "0.29"),
    ("gpt-5.4-2026-03-05", "2026-03-05T00:00:00", "0.29"),
    ("gpt-6-rosalind", "2026-11-17T23:59:59", "1.725"),
    ("gpt-6-rosalind", "2026-11-18T00:00:00", "1.15"),
    # Anthropic halved Sonnet 5.5's cache reads on October 7.
    ("claude-sonnet-5-5", "2026-10-06T23:59:59", "0.23"),
    ("claude-sonnet-5-5", "2026-10-07T00:00:00", "0.22"),
    # Google answers retired names with newer models at the newer models' rates.
    ("gemini-2.5-pro", "2026-11-30T23:59:59", "0.1475"),
    ("gemini-2.5-pro", "2026-12-01T00:00:00", "0.08625"),
    ("gemini-2.5-pro", "2027-01-01T00:00:00", "0.1725"),
    ("gemini-3.6-flash", "2026-08-12T23:59:59", "0.1725"),
    ("gemini-3.6-flash", "2026-08-13T00:00:00", "0.08625"),
    ("gemini-3.5-flash", "2026-10-07T23:59:59", "0.174"),
    ("gemini-3.5-flash", "2026-10-08T00:00:00", "0.08625"),
    ("antigravity:gemini-helium-xhigh", "2026-12-22T00:00:00", "0.165"),
    # Announced ahead of time by GitHub.
    ("copilot:mai-code-2", "2027-05-16T23:59:59", "0.055"),
    ("copilot:mai-code-2", "2027-05-17T00:00:00", "0.11"),
    # A Wednesday, outside and inside DeepSeek's peak hours, before V4.1 took the name over.
    ("opencode:deepseek-v4-flash", "2026-09-02T12:00:00", "0.02336"),
    ("opencode:deepseek-v4-flash", "2026-09-02T02:00:00", "0.04672"),
    ("isoquant:deepseek-v4.1-flash", "2026-12-21T00:00:00", "0.00689"),
    # OpenCode's own price for its short name, not that of OpenRouter's cheapest host.
    ("opencode:kimi-k3", "2026-12-22T00:00:00", "0.345"),
    ("opencode:minimax-m2.7", "2026-12-22T00:00:00", "0.0372"),
    # These bill input only, and list no cache discount.
    ("opencode:scaledown/summarize", "2026-12-22T00:00:00", "0.008"),
    ("openrouter:scaledown/extract", "2026-12-22T00:00:00", "0.008"),
    ("openrouter:scaledown/toolcall-fast", "2026-12-26T18:08:02", "0.008"),
    ("opencode:scaledown/toolcall-fast", "2026-12-26T18:08:02", "0.008"),
])
def test_the_card_of_the_day_gives_the_hand_worked_total(prices, model, at, expected) -> None:
    assert total(prices, model, at) == Decimal(expected)


def test_auto_review_doubles_above_the_length_luna_doubles_at(prices) -> None:
    # 200,000 fresh at $0.40, 100,000 cached at $0.04 and 1,000 output at $1.80.
    assert total(prices, "codex-auto-review", "2026-12-22T00:00:00", fresh=200_000) == Decimal("0.0858")


@pytest.mark.parametrize(("model", "at"), [
    ("gpt-5.2-codex", "2026-01-13T23:59:59"),
    ("gemini-3.6-flash", "2026-07-20T23:59:59"),
    ("openrouter:scaledown/extract", "2026-10-13T00:00:00"),
    ("openrouter:scaledown/toolcall-fast", "2026-12-26T18:08:01"),
    ("toolcall-fast", "2026-12-26T18:08:02"),
])
def test_a_day_without_a_published_price_stays_unpriced(prices, model, at) -> None:
    with pytest.raises(UnpricedModelError):
        total(prices, model, at)


@pytest.mark.parametrize("name", ["anthropic", "openai", "google"])
def test_opencode_finds_every_model_of_the_big_three(prices, name) -> None:
    """OpenCode records "opencode:<model id>"; a model it cannot find shows no value at all."""
    document = yaml.safe_load((PRICING / f"{name}.yaml").read_text(encoding="utf-8"))
    missing = []
    for row in document["prices"]:
        model = row["model_key"].removeprefix("antigravity:").replace("gemini-4-helium", "gemini-helium")
        try:
            assert prices.resolve(f"opencode:{model}", row["effective_from"]).model_key == row["model_key"]
        except (UnpricedModelError, AssertionError):
            missing.append(model)
    assert missing == []


def test_an_openrouter_row_never_answers_for_a_name_another_provider_prices() -> None:
    owned, borrowed = set(), {}
    for path in PRICING.glob("*.yaml"):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        for row in document["prices"]:
            names = {row["model_key"], *(row.get("aliases") or [])}
            if document["provider"] == "openrouter":
                borrowed[row["model_key"]] = names
            else:
                owned |= names
    assert {key: names & owned for key, names in borrowed.items() if names & owned} == {}
