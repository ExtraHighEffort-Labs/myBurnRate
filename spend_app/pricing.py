from __future__ import annotations

from collections.abc import Container, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from decimal import Decimal
import hashlib
from pathlib import Path
import re

import yaml


MILLION = Decimal("1000000")
# The C parser reads the same safe subset several times faster; every start loads the cards.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

_EXACTNESS_VALUES = ("exact", "derived")
_SOURCE_POLICY_VALUES = ("official", "owner-asserted")
_OFFICIAL_SOURCE_PREFIXES = (
    "https://www.inceptionlabs.ai/",
    "https://docs.inceptionlabs.ai/",
    "https://developers.openai.com/",
    "https://platform.claude.com/",
    "https://cursor.com/",
    "https://docs.x.ai/",
    "https://docs.z.ai/",
    "https://openrouter.ai/",
    "https://opencode.ai/",
    "https://ai.google.dev/",
    "https://api-docs.deepseek.com/",
    "https://dev.meta.ai/",
    "https://research.meta.ai/",
    "https://docs.github.com/",
    "https://isoquant.ai/",
)
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# How a request was served, as Claude Code and Codex record it. It ends the row's model key
# (gpt-6.2-sol-fast, claude-opus-5-5-fast-us). The card of the plain model prices it, with the
# multiplier that the provider publishes on its Standard price.
SERVED_AS = {
    "fast": "fast_multiplier",
    "ultrafast": "ultrafast_multiplier",
    "flex": "flex_multiplier",
    "us": "us_multiplier",
}
# False on a card: that speed has no price above long_context_threshold, so Standard applies there.
SERVED_LONG = ("fast_long_context", "ultrafast_long_context", "flex_long_context")
_SERVED_KEY = re.compile(r"((?:claude|gpt)-.+?)(?:-(fast|ultrafast|flex))?(?:-(us))?")


def served_key(model_key: str, *served: str | None) -> str:
    """The key for a request to this model that was not served at the Standard price."""
    if not model_key.startswith(("claude-", "gpt-")):
        return model_key
    return "-".join([split_served(model_key)[0], *(how for how in served if how)])


def split_served(model_key: str) -> tuple[str, tuple[str, ...]]:
    """(the plain model's key, how the request was served)."""
    match = _SERVED_KEY.fullmatch(model_key)
    if match is None:
        return model_key, ()
    return match[1], tuple(how for how in match.groups()[1:] if how)


def card_key(index: Container[str], model_key: str) -> str:
    """The key in ``index`` whose card prices ``model_key``; the key itself when there is none."""
    base = model_key if model_key in index else split_served(model_key)[0]
    return base if base in index else model_key


class UnpricedModelError(LookupError):
    pass


class UncertainAggregatePriceError(UnpricedModelError):
    """The card is available, but the bucket cannot prove a request tier."""


@dataclass(frozen=True)
class Price:
    model_key: str
    input_per_mtok: Decimal
    cached_input_per_mtok: Decimal
    cache_write_per_mtok: Decimal
    cache_write_1h_per_mtok: Decimal | None
    output_per_mtok: Decimal
    long_context_threshold: int | None
    long_input_multiplier: Decimal
    long_output_multiplier: Decimal
    effective_from: datetime
    effective_to: datetime | None
    source_url: str
    aliases: tuple[str, ...]
    provider: str
    is_exact: bool
    long_context_inclusive: bool = False
    # Anthropic Haiku 5.5 counts cache writes in the prompt length. Other
    # cards keep the historical check, which uses stored input tokens only.
    long_context_includes_cache_writes: bool = False
    # True when the card comes from a document declaring
    # `source_policy: owner-asserted`: the product owner vouches for the
    # figures and the source_url is not an official provider page. Only
    # allowed with `exactness: derived`.
    owner_asserted: bool = False
    # Time-of-day pricing ("peak hours"): every token class is multiplied by
    # peak_multiplier when a request runs inside one of the half-open UTC hour
    # ranges on one of the weekdays (0 = Monday).
    peak_hours_utc: tuple[tuple[int, int], ...] = ()
    peak_weekdays: frozenset[int] = frozenset()
    peak_multiplier: Decimal = Decimal(1)
    # UTC dates without peak hours, such as the public holidays a provider exempts.
    peak_except_dates: tuple[date, ...] = ()
    # The provider's multipliers on the Standard price (see SERVED_AS). None: none is published.
    fast_multiplier: Decimal | None = None
    ultrafast_multiplier: Decimal | None = None
    flex_multiplier: Decimal | None = None
    us_multiplier: Decimal | None = None
    # See SERVED_LONG.
    fast_long_context: bool = True
    ultrafast_long_context: bool = True
    flex_long_context: bool = True
    # The provider stopped serving the model at effective_to, so no later price is missing.
    retired: bool = False
    # Several prompt-length tiers, or one whose token classes move by different
    # ratios: (first prompt length, this card at that tier's own rates), shortest
    # first. The longest tier a request reaches prices the whole request. Prompt
    # length is fresh input, cache reads and cache writes together.
    context_tiers: tuple[tuple[int, Price], ...] = ()

    def is_peak(self, occurred_at: datetime) -> bool:
        if not self.peak_hours_utc:
            return False
        when = occurred_at.astimezone(UTC)
        return when.weekday() in self.peak_weekdays and any(
            start <= when.hour < end for start, end in self.peak_hours_utc
        ) and when.date() not in self.peak_except_dates


def _parse_peak(row: dict, *, label: str, path: Path) -> dict:
    hours = row.get("peak_hours_utc")
    if hours is None:
        if any(row.get(name) is not None for name in ("peak_weekdays", "peak_multiplier", "peak_except_dates")):
            raise ValueError(f"{path}: {label} peak_weekdays/peak_multiplier/peak_except_dates need peak_hours_utc")
        return {}
    ranges = []
    for item in hours:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(f"{path}: {label} peak_hours_utc entries must be [start, end] hours")
        start, end = int(item[0]), int(item[1])
        if not 0 <= start < end <= 24:
            raise ValueError(f"{path}: {label} peak hour range {item!r} must satisfy 0 <= start < end <= 24")
        ranges.append((start, end))
    days = row.get("peak_weekdays")
    if not days:
        raise ValueError(f"{path}: {label} peak_hours_utc needs peak_weekdays")
    try:
        weekdays = frozenset(_WEEKDAYS.index(str(day).strip().lower()[:3]) for day in days)
    except ValueError as exc:
        raise ValueError(f"{path}: {label} peak_weekdays must be weekday names, got {days!r}") from exc
    multiplier = _parse_decimal(row.get("peak_multiplier"), field="peak_multiplier", label=label, path=path)
    if multiplier <= 0:
        raise ValueError(f"{path}: {label} peak_multiplier must be positive")
    try:
        # YAML reads a plain date as one; the price feed carries it as text.
        dates = tuple(sorted(date.fromisoformat(str(day)) for day in row.get("peak_except_dates") or ()))
    except ValueError as exc:
        raise ValueError(f"{path}: {label} peak_except_dates must be dates: {exc}") from exc
    return {"peak_hours_utc": tuple(ranges), "peak_weekdays": weekdays, "peak_multiplier": multiplier,
            "peak_except_dates": dates}


def _parse_served(row: dict, *, label: str, path: Path) -> dict:
    found: dict = {}
    for name in SERVED_AS.values():
        if row.get(name) is None:
            continue
        found[name] = _parse_decimal(row[name], field=name, label=label, path=path)
        if not found[name]:
            raise ValueError(f"{path}: {label} {name} must be positive")
    for name in SERVED_LONG:
        if row.get(name) is None:
            continue
        multiplier = name.replace("long_context", "multiplier")
        if type(row[name]) is not bool or multiplier not in found:
            raise ValueError(f"{path}: {label} {name} must be true or false and needs {multiplier}")
        found[name] = row[name]
    return found


_RATES = ("input_per_mtok", "cached_input_per_mtok", "cache_write_per_mtok", "cache_write_1h_per_mtok", "output_per_mtok")


def _as_served(price: Price, model_key: str, served: tuple[str, ...]) -> Price:
    """The plain model's card at the price of a request served this way."""
    factor = long_factor = Decimal(1)
    published = True
    for how in served:
        multiplier = getattr(price, SERVED_AS[how])
        if multiplier is None:
            published = False  # Standard is the only price there is
            continue
        factor *= multiplier
        if getattr(price, f"{how}_long_context", True):
            long_factor *= multiplier

    def at(card: Price, by: Decimal) -> dict:
        return {name: rate * by for name in _RATES if (rate := getattr(card, name)) is not None}

    return replace(
        price,
        model_key=model_key,
        aliases=(),
        # Claude Code records the speed a request got. Codex records the speed a turn asked for,
        # and OpenAI can serve and bill some of those at Standard.
        is_exact=price.is_exact and published and price.provider == "anthropic",
        long_input_multiplier=price.long_input_multiplier * long_factor / factor,
        long_output_multiplier=price.long_output_multiplier * long_factor / factor,
        context_tiers=tuple((minimum, replace(tier, **at(tier, long_factor))) for minimum, tier in price.context_tiers),
        **at(price, factor),
    )


_TIER_RATES = ("input_per_mtok", "cached_input_per_mtok", "cache_write_per_mtok", "output_per_mtok")
_TIER_FIELDS = {"min_prompt_tokens", *_TIER_RATES, "cache_write_1h_per_mtok"}


def _with_context_tiers(price: Price, row: dict, *, label: str, path: Path) -> Price:
    """``price`` with the row's ``context_tiers``, each stating every rate it charges."""
    listed = row.get("context_tiers")
    if listed is None:
        return price
    if not isinstance(listed, (list, tuple)) or not listed:
        raise ValueError(f"{path}: {label} context_tiers must be a non-empty list")
    if price.long_context_threshold is not None:
        raise ValueError(f"{path}: {label} has both context_tiers and long_context_threshold")
    tiers: list[tuple[int, Price]] = []
    for entry in listed:
        if not isinstance(entry, dict) or not set(entry) <= _TIER_FIELDS:
            raise ValueError(f"{path}: {label} context_tiers entries allow only {sorted(_TIER_FIELDS)}")
        minimum = entry.get("min_prompt_tokens")
        if type(minimum) is not int or minimum <= (tiers[-1][0] if tiers else 0):
            raise ValueError(f"{path}: {label} min_prompt_tokens must be positive and increase, got {minimum!r}")
        # A tier that leaves a rate out would silently charge the shorter prompt's price.
        rates = {name: _parse_decimal(entry.get(name), field=name, label=label, path=path) for name in _TIER_RATES}
        hour = entry.get("cache_write_1h_per_mtok")
        if (hour is None) != (price.cache_write_1h_per_mtok is None):
            raise ValueError(f"{path}: {label} context_tiers must state cache_write_1h_per_mtok exactly when the card does")
        if hour is not None:
            rates["cache_write_1h_per_mtok"] = _parse_decimal(hour, field="cache_write_1h_per_mtok", label=label, path=path)
        tiers.append((minimum, replace(price, **rates)))
    return replace(price, context_tiers=tuple(tiers))


def _parse_time(value: object, *, field: str, path: Path) -> datetime:
    if value is None:
        raise ValueError(f"{path}: missing required {field}")
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{path}: invalid {field}: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse_optional_time(value: object, *, field: str, path: Path) -> datetime | None:
    if value is None:
        return None
    return _parse_time(value, field=field, path=path)


def _parse_decimal(value: object, *, field: str, label: str, path: Path) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except ArithmeticError as exc:
        raise ValueError(f"{path}: {label} has invalid {field}: {value!r}") from exc
    if not parsed.is_finite():
        raise ValueError(f"{path}: {label} {field} must be finite, got {parsed}")
    if parsed < 0:
        raise ValueError(f"{path}: {label} {field} must be nonnegative, got {parsed}")
    return parsed


def _validate(prices: tuple[Price, ...]) -> None:
    canonical_keys = {price.model_key for price in prices}
    by_model: dict[str, list[Price]] = {}
    alias_owners: dict[str, list[Price]] = {}
    for price in prices:
        if price.effective_to is not None and price.effective_to <= price.effective_from:
            raise ValueError(
                f"model {price.model_key!r} has an invalid effective interval: "
                f"effective_to {price.effective_to.isoformat()} must be after "
                f"effective_from {price.effective_from.isoformat()}"
            )
        if price.long_context_threshold is not None and price.long_context_threshold <= 0:
            raise ValueError(
                f"model {price.model_key!r} long_context_threshold must be positive, "
                f"got {price.long_context_threshold}"
            )
        if price.effective_from > datetime.now(UTC) and not any(
            price.source_url.startswith(prefix) for prefix in _OFFICIAL_SOURCE_PREFIXES
        ):
            raise ValueError(
                f"model {price.model_key!r} future-dated revision must name the official "
                "announcement that fixes the date"
            )
        by_model.setdefault(price.model_key, []).append(price)
        for alias in price.aliases:
            if alias in canonical_keys:
                raise ValueError(
                    f"alias {alias!r} collides with a canonical model_key of "
                    f"{price.model_key!r}"
                )
            alias_owners.setdefault(alias, []).append(price)
    for model_key, revisions in by_model.items():
        revisions.sort(key=lambda price: price.effective_from)
        for current, following in zip(revisions, revisions[1:]):
            if current.effective_to is None or following.effective_from < current.effective_to:
                raise ValueError(
                    f"model {model_key!r} has overlapping revisions: "
                    f"{current.effective_from.isoformat()}.."
                    f"{current.effective_to.isoformat() if current.effective_to else 'open'} "
                    f"overlaps revision effective from {following.effective_from.isoformat()}"
                )
    for alias, owners in alias_owners.items():
        owners.sort(key=lambda price: price.effective_from)
        for current, following in zip(owners, owners[1:]):
            if current.effective_to is None or following.effective_from < current.effective_to:
                raise ValueError(
                    f"alias {alias!r} resolves ambiguously between "
                    f"{current.model_key!r} and {following.model_key!r}"
                )


@dataclass(frozen=True)
class _PricingSnapshot:
    prices: tuple[Price, ...]
    index: dict[str, tuple[Price, ...]]
    single_open: dict[str, Price]
    served: dict[tuple[str, datetime], Price] = field(default_factory=dict)


class PricingEngine:
    def __init__(self, prices: list[Price]) -> None:
        price_tuple = tuple(prices)
        _validate(price_tuple)
        # Candidate index by canonical key and alias. resolve() runs once per
        # event during aggregation, so scanning every card per event dominated
        # summary latency.
        index: dict[str, list[Price]] = {}
        for price in price_tuple:
            index.setdefault(price.model_key, []).append(price)
            for alias in price.aliases:
                index.setdefault(alias, []).append(price)
        frozen_index = {key: tuple(value) for key, value in index.items()}
        # Fast path for the common case: a model key/alias with a single open-ended revision.
        single_open: dict[str, Price] = {
            key: entries[0]
            for key, entries in frozen_index.items()
            if len(entries) == 1 and entries[0].effective_to is None
        }
        self._snapshot = _PricingSnapshot(
            prices=price_tuple,
            index=frozen_index,
            single_open=single_open,
        )
        self._is_snapshot_view = False

    @property
    def prices(self) -> tuple[Price, ...]:
        return self._snapshot.prices

    @property
    def _index(self) -> dict[str, tuple[Price, ...]]:
        return self._snapshot.index

    def snapshot_engine(self) -> "PricingEngine":
        """Return an immutable PricingEngine pinned to the current snapshot."""
        snap = self._snapshot
        cached = getattr(self, "_snapshot_view_cache", None)
        if cached is not None and cached._snapshot is snap:
            return cached
        view = PricingEngine.__new__(PricingEngine)
        view._snapshot = snap
        view._is_snapshot_view = True
        view._snapshot_view_cache = view
        self._snapshot_view_cache = view
        return view

    def replace_with(self, other: "PricingEngine") -> None:
        """Atomically swap the active pricing table with a non-empty replacement."""
        if getattr(self, "_is_snapshot_view", False):
            raise RuntimeError("Cannot mutate an immutable pricing snapshot view.")
        if not isinstance(other, PricingEngine):
            raise TypeError("other must be a PricingEngine")
        new_snapshot = other._snapshot
        if not new_snapshot.prices:
            raise ValueError("Refusing to replace pricing with empty rate table.")
        self._snapshot = new_snapshot

    @classmethod
    def load(cls, directory: Path) -> "PricingEngine":
        return cls.from_documents(
            (path, yaml.load(path.read_text(encoding="utf-8"), Loader=_YAML_LOADER) or {})
            for path in sorted(Path(directory).glob("*.yaml"))
        )

    @classmethod
    def from_documents(cls, documents: Iterable[tuple[Path, dict]]) -> "PricingEngine":
        """Rate-card documents under the packaged cards' rules, wherever they came from.

        ``Path`` only names the document in error messages.
        """
        prices: list[Price] = []
        for path, document in documents:
            provider = str(document.get("provider") or "").strip()
            if not provider:
                raise ValueError(f"{path}: missing required top-level 'provider'")
            exactness = str(document.get("exactness") or "").strip()
            if exactness not in _EXACTNESS_VALUES:
                raise ValueError(
                    f"{path}: 'exactness' must be one of {_EXACTNESS_VALUES}, got {exactness!r}"
                )
            is_exact = exactness == "exact"
            source_policy = str(document.get("source_policy") or "official").strip()
            if source_policy not in _SOURCE_POLICY_VALUES:
                raise ValueError(
                    f"{path}: 'source_policy' must be one of {_SOURCE_POLICY_VALUES}, "
                    f"got {source_policy!r}"
                )
            owner_asserted = source_policy == "owner-asserted"
            if owner_asserted and is_exact:
                raise ValueError(
                    f"{path}: 'source_policy: owner-asserted' requires 'exactness: derived'; "
                    "owner-asserted figures are never exact"
                )
            for row in document.get("prices") or []:
                label = f"[{row.get('model_key', '?')}]"
                cache_write_1h = row.get("cache_write_1h_per_mtok")
                threshold = row.get("long_context_threshold")
                price = Price(
                    model_key=str(row["model_key"]),
                    input_per_mtok=_parse_decimal(
                        row["input_per_mtok"], field="input_per_mtok", label=label, path=path
                    ),
                    cached_input_per_mtok=_parse_decimal(
                        row["cached_input_per_mtok"],
                        field="cached_input_per_mtok",
                        label=label,
                        path=path,
                    ),
                    cache_write_per_mtok=_parse_decimal(
                        row["cache_write_per_mtok"],
                        field="cache_write_per_mtok",
                        label=label,
                        path=path,
                    ),
                    cache_write_1h_per_mtok=(
                        _parse_decimal(
                            cache_write_1h,
                            field="cache_write_1h_per_mtok",
                            label=label,
                            path=path,
                        )
                        if cache_write_1h is not None
                        else None
                    ),
                    output_per_mtok=_parse_decimal(
                        row["output_per_mtok"], field="output_per_mtok", label=label, path=path
                    ),
                    long_context_threshold=(
                        int(threshold) if threshold is not None else None
                    ),
                    long_input_multiplier=_parse_decimal(
                        row.get("long_input_multiplier", 1),
                        field="long_input_multiplier",
                        label=label,
                        path=path,
                    ),
                    long_output_multiplier=_parse_decimal(
                        row.get("long_output_multiplier", 1),
                        field="long_output_multiplier",
                        label=label,
                        path=path,
                    ),
                    effective_from=_parse_time(
                        row.get("effective_from"), field="effective_from", path=path
                    ),
                    effective_to=_parse_optional_time(
                        row.get("effective_to"), field="effective_to", path=path
                    ),
                    source_url=_require_source_url(
                        row, label=label, path=path, owner_asserted=owner_asserted
                    ),
                    aliases=tuple(str(alias) for alias in row.get("aliases", []) or []),
                    provider=provider,
                    is_exact=is_exact,
                    long_context_inclusive=bool(row.get("long_context_inclusive", False)),
                    long_context_includes_cache_writes=bool(
                        row.get("long_context_includes_cache_writes", False)
                    ),
                    owner_asserted=owner_asserted,
                    retired=row.get("retired") is True,
                    **_parse_peak(row, label=label, path=path),
                    **_parse_served(row, label=label, path=path),
                )
                prices.append(_with_context_tiers(price, row, label=label, path=path))
        return cls(prices)

    def resolve(self, model_key: str, occurred_at: datetime) -> Price:
        snap = self._snapshot
        when = occurred_at if occurred_at.tzinfo is UTC else occurred_at.astimezone(UTC)
        single = snap.single_open.get(model_key)
        if single is not None:
            if single.effective_from <= when:
                return single
            raise UnpricedModelError(f"No effective price for {model_key!r} at {when.isoformat()}")
        entries = snap.index.get(model_key)
        if not entries:
            base, served = split_served(model_key)
            if served and base in snap.index:
                card = self.resolve(base, when)
                key = model_key, card.effective_from
                if key not in snap.served:
                    snap.served[key] = _as_served(card, model_key, served)
                return snap.served[key]
            raise UnpricedModelError(f"No effective price for {model_key!r} at {when.isoformat()}")
        best: Price | None = None
        for price in entries:
            if price.effective_from <= when and (price.effective_to is None or when < price.effective_to):
                if best is None or price.effective_from > best.effective_from:
                    best = price
        if best is None:
            raise UnpricedModelError(f"No effective price for {model_key!r} at {when.isoformat()}")
        return best

    def price_and_components(
        self,
        *,
        model_key: str,
        occurred_at: datetime,
        input_tokens: int,
        cached_input_tokens: int,
        cache_write_tokens: int,
        output_tokens: int,
        cache_write_1h_tokens: int = 0,
        request_bucket: bool = False,
        request_count: int | None = None,
    ) -> tuple[Price, dict[str, Decimal], Decimal]:
        """The card (at the tier this request reached), its cost per token class and the
        multiplier on that card's input rates."""
        if (
            type(input_tokens) is not int or input_tokens < 0
            or type(cached_input_tokens) is not int or cached_input_tokens < 0
            or type(cache_write_tokens) is not int or cache_write_tokens < 0
            or type(cache_write_1h_tokens) is not int or cache_write_1h_tokens < 0
            or type(output_tokens) is not int or output_tokens < 0
        ):
            for name, value in (
                ("input_tokens", input_tokens),
                ("cached_input_tokens", cached_input_tokens),
                ("cache_write_tokens", cache_write_tokens),
                ("cache_write_1h_tokens", cache_write_1h_tokens),
                ("output_tokens", output_tokens),
            ):
                if type(value) is not int or value < 0:
                    raise ValueError(f"{name} must be a nonnegative integer")
        if cached_input_tokens > input_tokens:
            raise ValueError("cached_input_tokens cannot exceed input_tokens")
        if cache_write_1h_tokens > cache_write_tokens:
            raise ValueError("cache_write_1h_tokens cannot exceed cache_write_tokens")
        price = self.resolve(model_key, occurred_at)
        tier, is_long = self.request_tier(price, input_tokens, cache_write_tokens, request_bucket, request_count)
        return self.components_at_tier(
            tier, is_long, occurred_at, input_tokens, cached_input_tokens,
            cache_write_tokens, cache_write_1h_tokens, output_tokens,
        )

    @staticmethod
    def request_tier(
        price: Price, input_tokens: int, cache_write_tokens: int,
        request_bucket: bool = False, request_count: int | None = None,
    ) -> tuple[Price, bool]:
        """Select a tier from an individual validated prompt, before combining any usage."""
        prompt_tokens = input_tokens + (
            cache_write_tokens if price.long_context_includes_cache_writes else 0
        )
        # The total bounds every request above, but it does not establish its
        # request-length distribution. The aggregate can only select a tier
        # if all possible request lengths have the same effective price.
        first_long = price.long_context_threshold
        if first_long is not None and not price.long_context_inclusive:
            first_long += 1
        is_long = first_long is not None and prompt_tokens >= first_long
        if (
            is_long and request_bucket and request_count != 1
            and (price.long_input_multiplier != 1 or price.long_output_multiplier != 1)
        ):
            raise UncertainAggregatePriceError("Reporting bucket does not determine a request pricing tier.")
        if price.context_tiers:
            length = input_tokens + cache_write_tokens
            reached = [tier for minimum, tier in price.context_tiers if length >= minimum]
            if reached:
                if request_bucket and request_count != 1:
                    raise UncertainAggregatePriceError("Reporting bucket does not determine a request pricing tier.")
                price = reached[-1]
        return price, is_long

    @staticmethod
    def components_at_tier(
        price: Price, is_long: bool, occurred_at: datetime, input_tokens: int,
        cached_input_tokens: int, cache_write_tokens: int, cache_write_1h_tokens: int, output_tokens: int,
    ) -> tuple[Price, dict[str, Decimal], Decimal]:
        """Value validated tokens sharing the same dated card, prompt tier and peak period."""
        fresh_input = input_tokens - cached_input_tokens
        input_multiplier = price.long_input_multiplier if is_long else Decimal(1)
        output_multiplier = price.long_output_multiplier if is_long else Decimal(1)
        if price.peak_hours_utc and price.is_peak(occurred_at):
            input_multiplier *= price.peak_multiplier
            output_multiplier *= price.peak_multiplier
        cache_write_5m_tokens = cache_write_tokens - cache_write_1h_tokens
        cache_write_1h_rate = (
            price.cache_write_per_mtok
            if price.cache_write_1h_per_mtok is None
            else price.cache_write_1h_per_mtok
        )
        return (
            price,
            {
                "fresh_input": Decimal(fresh_input) / MILLION * price.input_per_mtok * input_multiplier,
                "cached_input": Decimal(cached_input_tokens)
                / MILLION
                * price.cached_input_per_mtok
                * input_multiplier,
                "cache_write": (
                    Decimal(cache_write_5m_tokens) / MILLION * price.cache_write_per_mtok
                    + Decimal(cache_write_1h_tokens) / MILLION * cache_write_1h_rate
                )
                * input_multiplier,
                "output": Decimal(output_tokens) / MILLION * price.output_per_mtok * output_multiplier,
            },
            input_multiplier,
        )

    def compute(
        self,
        *,
        model_key: str,
        occurred_at: datetime,
        input_tokens: int,
        cached_input_tokens: int,
        cache_write_tokens: int,
        output_tokens: int,
        cache_write_1h_tokens: int = 0,
        request_bucket: bool = False,
        request_count: int | None = None,
    ) -> Decimal:
        _, comps, _ = self.price_and_components(
            model_key=model_key,
            occurred_at=occurred_at,
            input_tokens=input_tokens,
            cached_input_tokens=cached_input_tokens,
            cache_write_tokens=cache_write_tokens,
            output_tokens=output_tokens,
            cache_write_1h_tokens=cache_write_1h_tokens,
            request_bucket=request_bucket,
            request_count=request_count,
        )
        return comps["fresh_input"] + comps["cached_input"] + comps["cache_write"] + comps["output"]


def snapshot_pricing(pricing: PricingEngine | None):
    snapshot_fn = getattr(pricing, "snapshot_engine", None)
    if callable(snapshot_fn):
        return snapshot_fn()
    return pricing


def pricing_digest(pricing) -> str:
    prices = getattr(pricing, "prices", ())
    cached = getattr(pricing, "_content_digest_cache", None)
    if cached is not None and isinstance(prices, tuple) and cached[0] is prices:
        return cached[1]
    digest = hashlib.blake2b(repr(prices).encode("utf-8"), digest_size=8).hexdigest()
    if isinstance(prices, tuple):
        try:
            setattr(pricing, "_content_digest_cache", (prices, digest))
        except (AttributeError, TypeError):
            pass
    return digest


def _require_source_url(
    row: dict, *, label: str, path: Path, owner_asserted: bool = False
) -> str:
    source_url = str(row.get("source_url") or "").strip()
    if not source_url.startswith("https://"):
        raise ValueError(
            f"{path}: {label} source_url must be an official https URL, got {source_url!r}"
        )
    if owner_asserted:
        # The owner vouches for the figures; the URL records where they were
        # seen and a note must say so, but no official-host check applies.
        if not str(row.get("source_note") or "").strip():
            raise ValueError(
                f"{path}: {label} owner-asserted card must carry a source_note "
                "explaining who supplied the figures and when"
            )
        return source_url
    canonical = source_url.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    if canonical.endswith("/compare") or "/compare/" in canonical + "/":
        raise ValueError(
            f"{path}: {label} source_url must be the model's own official page, "
            f"not a comparison page: {source_url!r}"
        )
    if not any(source_url.startswith(prefix) for prefix in _OFFICIAL_SOURCE_PREFIXES):
        raise ValueError(
            f"{path}: {label} source_url must be the provider's own official page, got {source_url!r}"
        )
    return source_url
