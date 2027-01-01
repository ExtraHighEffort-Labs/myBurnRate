"""List prices of a few current models, so a period's tokens can be priced as if one of them had done it all."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from spend_app.pricing import Price, PricingEngine, UnpricedModelError

# One model per family. The newest version with a price wins, so a new release shows up with its rate card.
# Spend's model list keeps this order: by maker, then from the lowest rate to the highest.
_FAMILIES = (
    (re.compile(r"claude-haiku-(\d+)-(\d+)"), "Haiku {}.{}"),
    (re.compile(r"claude-sonnet-(\d+)-(\d+)"), "Sonnet {}.{}"),
    (re.compile(r"claude-opus-(\d+)-(\d+)"), "Opus {}.{}"),
    (re.compile(r"gpt-(\d+)\.(\d+)-sol"), "GPT-{}.{} Sol"),
    (re.compile(r"gpt-(\d+)\.(\d+)-astra"), "GPT-{}.{} Astra"),
    (re.compile(r"antigravity:gemini-(\d+)\.(\d+)-flash"), "Gemini {}.{} Flash"),
    (re.compile(r"zcode:glm-(\d+)\.(\d+)"), "GLM-{}.{}"),
    (re.compile(r"xai:grok-(\d+)\.(\d+)"), "Grok {}.{}"),
    (re.compile(r"openrouter:deepseek/deepseek-v(\d+)\.(\d+)-flash"), "DeepSeek V{}.{} Flash"),
)


def comparison_rates(pricing: PricingEngine, now: datetime) -> list[dict]:
    """Dollars per million tokens at the standard tier, in a fixed order."""
    newest: dict[int, tuple[tuple[int, ...], str]] = {}
    for key in {price.model_key for price in pricing.prices}:
        for index, (pattern, _name) in enumerate(_FAMILIES):
            match = pattern.fullmatch(key)
            if match is None:
                continue
            try:
                pricing.resolve(key, now)
            except UnpricedModelError:
                continue
            newest[index] = max(newest.get(index, ((), "")), (tuple(map(int, match.groups())), key))
    rates = []
    for index, (version, key) in sorted(newest.items()):
        price = pricing.resolve(key, now)
        rates.append(
            {
                "key": key,
                "name": _FAMILIES[index][1].format(*version),
                "input": float(price.input_per_mtok),
                "cached": float(price.cached_input_per_mtok),
                "write": float(price.cache_write_per_mtok),
                "output": float(price.output_per_mtok),
            }
        )
    return rates


def comparison_change(event: dict, price: Price) -> Decimal | None:
    """Change in API value for one request at the chosen current list price.

    Keep the original (including dated or provider-reported amounts) when
    nothing is switched. A hypothetical switch keeps the original time of
    day and prompt length. No price revision or stored value is changed.
    """
    if event["model_key"] == price.model_key or event["model_key"] in price.aliases:
        return Decimal(0)
    if event["spend"] is None or not event["telemetry_complete"] or event.get("unclassified_tokens"):
        return None
    inp, cached, writes, hour, out = (
        event["input_tokens"], event["cached_input_tokens"], event["cache_write_tokens"],
        event.get("cache_write_1h_tokens", 0), event["output_tokens"],
    )
    # A reported charge can be present even if the token counts cannot be priced.
    if any(type(n) is not int or n < 0 for n in (inp, cached, writes, hour, out)):
        return None
    if cached > inp or hour > writes or not (inp or writes or out):
        return None
    tier, long = PricingEngine.request_tier(price, inp, writes)
    _, costs, _ = PricingEngine.components_at_tier(tier, long, event["when"], inp, cached, writes, hour, out)
    return sum(costs.values()) - event["spend"]
