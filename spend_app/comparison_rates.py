"""List prices of a few current models, so a period's tokens can be priced as if one of them had done it all."""

from __future__ import annotations

import re
from datetime import datetime

from spend_app.pricing import PricingEngine, UnpricedModelError

# One model per family. The newest version with a price wins, so a new release shows up with its rate card.
# The first three are Spend's quick picks. The others wait under Customize.
_FAMILIES = (
    (re.compile(r"claude-sonnet-(\d+)-(\d+)"), "Sonnet {}.{}"),
    (re.compile(r"gpt-(\d+)\.(\d+)-sol"), "GPT-{}.{} Sol"),
    (re.compile(r"zcode:glm-(\d+)\.(\d+)"), "GLM-{}.{}"),
    (re.compile(r"claude-haiku-(\d+)-(\d+)"), "Haiku {}.{}"),
    (re.compile(r"claude-opus-(\d+)-(\d+)"), "Opus {}.{}"),
    (re.compile(r"gpt-(\d+)\.(\d+)-astra"), "GPT-{}.{} Astra"),
    (re.compile(r"antigravity:gemini-(\d+)\.(\d+)-flash"), "Gemini {}.{} Flash"),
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
                # Without a write price the provider bills those tokens as ordinary input.
                "write": float(price.cache_write_per_mtok or price.input_per_mtok),
                "output": float(price.output_per_mtok),
            }
        )
    return rates
