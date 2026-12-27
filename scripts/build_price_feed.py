"""Build the live price feed: the packaged rate cards plus what the providers list now.

``.github/workflows/prices.yml`` runs this every 15 minutes and pushes the result to
the ``price-feed`` branch, which every app reads (``spend_app/price_feed.py``). The
rules keep a wrong read from becoming a wrong price:

- A model without a card is added from the first read that lists it.
- A changed price needs the same new value on two reads; it applies from the first.
  OpenRouter lists its cheapest host, which comes and goes, so there the new value
  must stand for a day before it is applied or sent for review.
- A price that moves more than 3x, a page whose layout changed, a listing that
  suddenly shrinks and many simultaneous changes are held back for a person.
- History is never rewritten: a new price closes the old card and starts a new one.
- A person's edit wins: when the ``pricing/*.yaml`` rows of a model change, its
  automatic rows are dropped. Owner-asserted cards and cards marked
  ``automatic: false`` are never touched.

``--write-cards`` folds the automatic rows into ``pricing/*.yaml`` for a release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import yaml

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT), str(ROOT / "scripts")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from price_sources import (  # noqa: E402
    RATES,
    SOURCES,
    TIER,
    WATCHED,
    Listed,
    Page,
    Source,
    amounts,
    card_names,
    expand,
)
from spend_app.pricing import SERVED_AS, SERVED_LONG, PricingEngine  # noqa: E402

SCHEMA = 1
MAX_MOVE = Decimal(3)
MAX_CHANGES = 0.4  # of a source's listed models at once (and more than 5)
MIN_LISTED = 0.6  # of the previous read's models
HEARTBEAT = timedelta(hours=6)
STALE_SOURCE = timedelta(hours=24)
ENDING_SOON = timedelta(days=14)
# OpenRouter lists its cheapest route, which moves by fractions of a cent.
OPENROUTER_MIN_MOVE = Decimal("0.02")
OPENROUTER_MIN_AGE = timedelta(days=7)
OPENROUTER_HOLD = timedelta(hours=24)
PEAK = ("peak_hours_utc", "peak_weekdays", "peak_multiplier", "peak_except_dates")
SERVED = (*SERVED_AS.values(), *SERVED_LONG)
MAX_PAGE_BYTES = 12 * 1024 * 1024


def stamp(when: datetime) -> str:
    return when.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def moment(value: object) -> datetime | None:
    if value is None:
        return None
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)


def plain(value: object) -> object:
    """A card value as JSON: decimals as exact text, times as UTC text."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, datetime):
        return stamp(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return format(Decimal(str(value)).normalize(), "f")
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, dict):
        return {name: plain(item) for name, item in value.items()}
    return value


# -- the packaged cards ------------------------------------------------------------------


def packaged(pricing: Path) -> list[dict]:
    """The YAML documents as plain JSON data, one per file."""
    documents = []
    for path in sorted(pricing.glob("*.yaml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        rows = [{key: plain(value) for key, value in row.items()} for row in document.get("prices") or []]
        documents.append({**{k: v for k, v in document.items() if k != "prices"}, "file": path.name, "prices": rows})
    return documents


def _names(row: dict) -> list[str]:
    return [row["model_key"], *(row.get("aliases") or [])]


def _covers(row: dict, when: datetime) -> bool:
    end = moment(row.get("effective_to"))
    return moment(row["effective_from"]) <= when and (end is None or when < end)


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


class Catalog:
    """Card rows by name, with the automatic rows laid over the packaged ones."""

    def __init__(self, documents: list[dict], automatic: dict[str, dict]) -> None:
        self.documents = [{**d, "prices": [dict(row) for row in d["prices"]]} for d in documents]
        self.owner: dict[str, str] = {}  # any name -> card key
        self.rows: dict[str, list[dict]] = {}
        self.document: dict[str, dict] = {}
        for document in self.documents:
            for row in document["prices"]:
                self._index(document, row)
        self.packaged_digest = {key: self._rows_digest(key) for key in self.rows}
        self.automatic = {}
        for key, entry in sorted(automatic.items(), key=lambda item: (item[1]["provider"] == "openrouter", item[0])):
            if entry["base"] == self.packaged_digest.get(self.owner.get(key, key)):
                self._overlay(key, entry)
                self.automatic[key] = entry

    def _index(self, document: dict, row: dict) -> None:
        key = row["model_key"]
        self.rows.setdefault(key, []).append(row)
        self.document[key] = document
        for name in _names(row):
            self.owner.setdefault(name, key)

    def _rows_digest(self, key: str) -> str:
        """What a person decided for this card; names and links are not a price."""
        skip = {"aliases", "source_url", "source_note"}
        return _digest([{k: v for k, v in row.items() if k not in skip} for row in self.rows[key]])

    def _overlay(self, key: str, entry: dict) -> None:
        document = next(d for d in self.documents
                        if d["provider"] == entry["provider"] and d.get("source_policy") != "owner-asserted")
        for added in entry["rows"]:
            row = {k: v for k, v in added.items() if k != "observed_at"}
            start = moment(row["effective_from"])
            current = next((r for r in self.rows.get(key, []) if _covers(r, start)), None)
            if current is not None:
                if current.get("effective_to") is not None:
                    row["effective_to"] = current["effective_to"]
                if moment(current["effective_from"]) == start:
                    document["prices"].remove(current)
                    self.rows[key].remove(current)
                else:
                    current["effective_to"] = row["effective_from"]
                row["aliases"] = list(current.get("aliases") or [])
            else:
                later = [r["effective_from"] for r in self.rows.get(key, []) if moment(r["effective_from"]) > start]
                if later:
                    row["effective_to"] = min(later, key=moment)
                # A packaged or a direct provider's card keeps a name both would claim.
                row["aliases"] = [name for name in row.get("aliases") or [] if self.owner.get(name, key) == key]
            if not row["aliases"]:
                del row["aliases"]
            document["prices"].append(row)
            self._index(document, row)

    def find(self, source: Source, model: str) -> str | None:
        """The card for a listed model. An automatic OpenRouter row gives its short
        names up to the model's own provider, so it does not count as that card."""
        for name in expand(source.keys, model):
            key = self.owner.get(name)
            if key is None or (source.provider != "openrouter" and key not in self.packaged_digest
                               and self.document[key]["provider"] == "openrouter"):
                continue
            return key
        return None

    def current(self, key: str, now: datetime) -> dict | None:
        return next((row for row in self.rows[key] if _covers(row, now)), None)

    def engine(self) -> PricingEngine:
        """The whole catalog under the app's own rules; raises when any card breaks one."""
        return PricingEngine.from_documents((Path(d["file"]), d) for d in self.documents)


# -- comparing a page with the cards -----------------------------------------------------


_DEFAULTS = {"long_context_threshold": None, "long_context_inclusive": False, "long_context_includes_cache_writes": False,
             "long_input_multiplier": 1, "long_output_multiplier": 1, "context_tiers": None, **dict.fromkeys(SERVED_LONG, True)}
# How a prompt at the edge of a tier is counted. A card settles that once; it is not a price.
_EDGES = {"long_context_inclusive", "long_context_includes_cache_writes"}


def _tiers(value: object) -> list[dict]:
    return [{name: Decimal(str(rate)) for name, rate in item.items() if rate is not None} for item in value or []]


def _same(name: str, listed: object, card: object) -> bool:
    if name in {"peak_hours_utc", "peak_weekdays"}:
        return list(map(str, listed or [])) == list(map(str, card or []))
    if name == "context_tiers":
        return _tiers(listed) == _tiers(card)
    if name in {"long_context_threshold", *SERVED_LONG} or listed is None or card is None:
        return listed == card
    return Decimal(str(listed)) == Decimal(str(card))


def differences(listed: Listed, card: dict, *, whole_tier: bool) -> dict:
    """Card fields the page states differently. A tier edge (> or >=) is not a price."""
    found = {}
    stated = {name: value for name, value in listed.rates.items() if name != "free"}
    if whole_tier:
        stated = _DEFAULTS | stated
    for name, value in stated.items():
        if name in _EDGES:
            continue
        if not _same(name, value, card.get(name, _DEFAULTS.get(name))):
            found[name] = plain(value)
    if "long_context_threshold" in found or ("context_tiers" in found and not card.get("context_tiers")):
        # A new edge takes the page's rule for counting the prompt with it.
        found |= {name: bool(stated.get(name)) for name in _EDGES if bool(stated.get(name)) != bool(card.get(name))}
    return found


def suspicious(rates: dict, before: dict | None, listed: Listed) -> str | None:
    """Why these rates must not be published without a person, or None."""
    value = {name: Decimal(str(rates[name])) for name in RATES if rates.get(name) is not None}
    entry, output = value["input_per_mtok"], value["output_per_mtok"]
    if not any(value.values()):
        if before is not None:
            return "it became free"
        return None if listed.free else "it is listed as free"
    if not entry or not output:
        # A person's card can already say that this model bills only one side.
        if before is None or any(bool(Decimal(str(before[name]))) != bool(value[name]) for name in ("input_per_mtok", "output_per_mtok")):
            return "only some of its prices are zero"
    if value["cached_input_per_mtok"] > entry:
        return "cached input costs more than input"
    if entry > 1000 or output > 3000 or (entry and output and not Decimal("0.2") <= output / entry <= 100):
        return "its prices look wrong"
    for name in ("cache_write_per_mtok", "cache_write_1h_per_mtok"):
        if value.get(name, Decimal(0)) > entry * 3:
            return "a cache write costs more than three times its input"
    for name in SERVED_AS.values():
        multiplier, old = (Decimal(str((card or {}).get(name) or 0)) for card in (rates, before))
        if multiplier and not Decimal("0.1") <= multiplier <= 10 or old and not 1 / MAX_MOVE <= multiplier / old <= MAX_MOVE:
            return f"{name} is {plain(multiplier)}" + (f", up from {plain(old)}" if old and multiplier > old else "")
    for name in ("input_per_mtok", "output_per_mtok", "cached_input_per_mtok"):
        old = Decimal(str(before[name])) if before else Decimal(0)
        if old and value[name] and not 1 / MAX_MOVE <= value[name] / old <= MAX_MOVE:
            label = name.removesuffix("_per_mtok").replace("_", " ")
            return f"{label} moved from ${plain(old)} to ${plain(value[name])}"
    return _suspicious_tiers(_tiers(rates.get("context_tiers")), _tiers((before or {}).get("context_tiers")), value)


def _suspicious_tiers(tiers: list[dict], before: list[dict], shorter: dict) -> str | None:
    old = {tier["min_prompt_tokens"]: tier for tier in before}
    for tier in tiers:
        length = plain(tier["min_prompt_tokens"])
        if tier["cached_input_per_mtok"] > tier["input_per_mtok"]:
            return f"cached input costs more than input from {length} prompt tokens"
        for name in ("input_per_mtok", "output_per_mtok"):
            if tier[name] < shorter[name]:
                return f"a prompt of {length} tokens costs less than a shorter one"
            if shorter[name] and tier[name] / shorter[name] > 10:
                return f"{name.removesuffix('_per_mtok')} is more than ten times higher from {length} prompt tokens"
            last = old.get(tier["min_prompt_tokens"], {}).get(name)
            if last and not 1 / MAX_MOVE <= tier[name] / last <= MAX_MOVE:
                return f"{name.removesuffix('_per_mtok')} from {length} prompt tokens moved from ${plain(last)} to ${plain(tier[name])}"
        shorter = tier
    return None


def new_row(source: Source, key: str, listed: Listed, start: datetime, now: datetime) -> dict:
    rates = {"cached_input_per_mtok": listed.rates["input_per_mtok"], "cache_write_per_mtok": 0} | listed.rates
    row = {"model_key": key, "aliases": [name for name in card_names(source, listed.model) if name != key]}
    row |= {name: plain(rates[name]) for name in (*RATES, *TIER, *PEAK, *SERVED) if name in rates}
    for name in (*_EDGES, *SERVED_LONG):
        if row.get(name) == _DEFAULTS[name]:
            del row[name]
    return row | {"effective_from": stamp(start), "source_url": source.card_url.format(model=listed.model),
                  "observed_at": stamp(now)}


def changed_row(source: Source, card: dict, changes: dict, listed: Listed, start: datetime, now: datetime) -> dict:
    keep = {k: v for k, v in card.items() if k not in {"aliases", "effective_from", "effective_to", "source_note", "retired"}}
    row = keep | changes
    for name, default in _DEFAULTS.items():
        if row.get(name, default) == default:
            row.pop(name, None)
    return row | {"effective_from": stamp(start), "source_url": source.card_url.format(model=listed.model),
                  "observed_at": stamp(now)}


def compare(source: Source, page: Page, catalog: Catalog, state: dict, now: datetime,
            hold: timedelta = OPENROUTER_HOLD) -> tuple[dict, list[str]]:
    """({card key: automatic row}, review lines) for one successful read; updates ``state``."""
    seen = state.setdefault("sources", {}).setdefault(source.provider, {})
    pending = seen.setdefault("pending", {})
    listed = {model.model: model for model in page.models}
    review = [f"`{model}` ({source.provider}): {why}" for model, why in sorted(page.problems.items())
              if not _settled(source, model, catalog, now)]
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    absent_until = min(moment(seen.get("read_at")) or midnight, midnight)
    ready: dict[str, dict] = {}
    waiting: dict[str, dict] = {}
    for model, entry in listed.items():
        key = catalog.find(source, model)
        if key is None:
            if not source.adds:
                review.append(f"`{model}` ({source.provider}) has no rate card")
                continue
            why = suspicious(new_row(source, "", entry, now, now), None, entry)
            if why:
                review.append(f"`{model}` ({source.provider}) was not added: {why}")
                continue
            ready[expand(source.keys, model)[0]] = new_row(source, expand(source.keys, model)[0], entry, absent_until, now)
            continue
        document = catalog.document[key]
        card = catalog.current(key, now)
        if document["provider"] != source.provider:
            if source.provider != "openrouter":
                review.append(f"`{model}` ({source.provider}) is priced by the {document['provider']} card `{key}`")
            continue
        if document.get("source_policy") == "owner-asserted":
            continue
        if card is None:
            # A deliberate gap in this card's history: today's price starts a new row today.
            card = max(catalog.rows[key], key=lambda row: moment(row["effective_from"]))
            if moment(card["effective_from"]) > now:
                continue
            changes = {name: plain(value) for name, value in entry.rates.items() if name != "free"}
        else:
            changes = differences(entry, card, whole_tier=source.provider not in {"deepseek", "zai"})
        if not changes or card.get("automatic") is False:
            continue
        if source.provider == "openrouter" and not _worth_a_row(changes, card, now):
            continue
        since = moment(pending[key]["since"]) if pending.get(key, {}).get("changes") == changes else now
        waiting[key] = {"changes": changes, "since": stamp(since)}
        # A short-lived OpenRouter host can also trigger the manual review threshold.
        if source.provider == "openrouter" and now - since < hold:
            continue
        why = suspicious(card | changes, card, entry)
        if why:
            review.append(f"`{key}` was not changed: {why}")
        elif since < now:
            ready[key] = changed_row(source, card, changes, entry, since, now)
    changing = [key for key in ready if key in waiting]
    if len(changing) > max(5, MAX_CHANGES * len(listed)):
        review.append(f"{source.provider}: {len(changing)} prices changed at once, so none was applied")
        for key in changing:
            del ready[key]
    seen["pending"] = {key: value for key, value in waiting.items() if key not in ready}
    seen["read_at"], seen["listed"] = stamp(now), len(listed)
    seen.pop("failing_since", None)
    seen.pop("error", None)
    return ready, review


def _settled(source: Source, model: str, catalog: Catalog, now: datetime) -> bool:
    """A person already decided this model's price and locked it with ``automatic: false``."""
    key = catalog.find(source, model)
    return key is not None and (catalog.current(key, now) or {}).get("automatic") is False


def _moved(value: object, old: object) -> bool:
    return not Decimal(str(old)) or abs(Decimal(str(value)) / Decimal(str(old)) - 1) >= OPENROUTER_MIN_MOVE


def _worth_a_row(changes: dict, card: dict, now: datetime) -> bool:
    if now - moment(card["effective_from"]) < OPENROUTER_MIN_AGE and card.get("source_url", "").startswith("https://openrouter.ai/"):
        return False
    for name, value in changes.items():
        old = card.get(name)
        if name == "context_tiers" and value and old:
            listed, known = _tiers(value), _tiers(old)
            if [set(tier) for tier in listed] != [set(tier) for tier in known] or any(
                _moved(tier[field], before[field]) if field in RATES else tier[field] != before[field]
                for tier, before in zip(listed, known, strict=True) for field in tier if tier[field] != before[field]
            ):
                return True
        elif name not in RATES or not old or _moved(value, old):
            return True
    return False


# -- what an older app may read ----------------------------------------------------------


def published(document: dict) -> dict:
    """The document as it goes into the feed.

    Apps before 0.6.43 skip card fields they do not know, so they would price a long
    prompt at the short prompt's rate. Rows with ``context_tiers`` therefore travel under
    ``tieredPrices``, which those apps do not read: the model stays unpriced there. A row
    with a single tier also leaves them the one-multiplier form they always had. Where only
    fresh and cached input cost more, that form charges cache writes of a long prompt too
    much. That is a small error in a rare token class; without the row those apps would
    show no value for the model at all.
    """
    tiered = [row for row in document["prices"] if row.get("context_tiers")]
    if not tiered:
        return document
    prices = []
    for row in document["prices"]:
        tiers = row.get("context_tiers")
        if not tiers:
            prices.append(row)
        elif len(tiers) == 1 and Decimal(str(row["input_per_mtok"])) and Decimal(str(row["output_per_mtok"])):
            ratio = {side: plain(round(Decimal(str(tiers[0][f"{side}_per_mtok"])) / Decimal(str(row[f"{side}_per_mtok"])), 9))
                     for side in ("input", "output")}
            prices.append({k: v for k, v in row.items() if k != "context_tiers"} | {
                "long_context_threshold": tiers[0]["min_prompt_tokens"] - 1, "long_context_includes_cache_writes": True,
                "long_input_multiplier": ratio["input"], "long_output_multiplier": ratio["output"]})
    return {**document, "prices": prices, "tieredPrices": tiered}


# -- one run -----------------------------------------------------------------------------


def ending(catalog: Catalog, now: datetime) -> list[str]:
    """Cards that stop pricing their model soon (or just did) with nothing to follow, though it is still offered."""
    lines = []
    for key, rows in sorted(catalog.rows.items()):
        if any(row.get("retired") for row in rows):
            continue
        last = max((moment(row.get("effective_to")) or datetime.max.replace(tzinfo=UTC) for row in rows))
        if now - ENDING_SOON < last <= now + ENDING_SOON:
            lines.append(f"`{key}` {'ended' if last <= now else 'ends'} {last:%Y-%m-%d %H:%M} UTC")
    return lines


def build(documents: list[dict], state: dict, texts: dict[str, str | Exception], now: datetime, *, version: str,
          hold: timedelta = OPENROUTER_HOLD) -> tuple[dict, dict, str]:
    """(feed, next state, review text) from the cards, the last state and this run's pages."""
    state = json.loads(json.dumps(state)) if state.get("schema") == SCHEMA else {"schema": SCHEMA}
    automatic = state.setdefault("automatic", {})
    catalog = Catalog(documents, automatic)
    review: list[str] = []
    for source in SOURCES:
        text = texts.get(source.provider)
        if text is None:
            continue
        seen = state.setdefault("sources", {}).setdefault(source.provider, {})
        try:
            if isinstance(text, Exception):
                raise text
            page = source.read(text, now)
            if len(page.models) < MIN_LISTED * seen.get("listed", 0):
                raise ValueError(f"it lists {len(page.models)} models, down from {seen['listed']}")
        except Exception as exc:  # noqa: BLE001 -- one unreadable page must not stop the others
            seen.setdefault("failing_since", stamp(now))
            seen["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            continue
        ready, lines = compare(source, page, catalog, state, now, hold)
        review += lines
        for key, row in ready.items():
            base = catalog.packaged_digest.get(key)
            entry = catalog.automatic.get(key) or {"provider": source.provider, "base": base, "rows": []}
            candidate = catalog.automatic | {key: {**entry, "rows": [*entry["rows"], row]}}
            try:
                Catalog(documents, candidate).engine()
            except (ValueError, KeyError) as exc:
                review.append(f"`{key}` was not applied: {str(exc)[:160]}")
                continue
            catalog.automatic = candidate
        catalog = Catalog(documents, catalog.automatic)
    state["automatic"] = catalog.automatic
    catalog.engine()
    _watch(state, documents, texts, now)
    failing = [f"{name} could not be read since {seen['failing_since']}: {seen['error']}"
               for name, seen in sorted(state.get("sources", {}).items())
               if "failing_since" in seen and now - moment(seen["failing_since"]) >= STALE_SOURCE]
    moved = [f"{name}: prices on {WATCHED[name]} changed on {seen['changed_at'][:10]}"
             for name, seen in sorted(state.get("watched", {}).items()) if seen.get("changed_at")]
    feed = {
        "schema": SCHEMA,
        "catalogVersion": version,
        "checkedAt": stamp(now),
        "sources": {name: {"readAt": seen.get("read_at"), "ok": "failing_since" not in seen}
                    for name, seen in sorted(state.get("sources", {}).items())},
        "documents": [published(document) for document in catalog.documents],
        "automatic": sorted(
            ({"modelKey": key, "provider": entry["provider"], "kind": "changed" if entry["base"] or index else "new",
              "effectiveFrom": row["effective_from"], "observedAt": row["observed_at"], "sourceUrl": row["source_url"]}
             for key, entry in catalog.automatic.items() for index, row in enumerate(entry["rows"])),
            key=lambda item: (item["observedAt"], item["modelKey"]), reverse=True),
    }
    return feed, state, report(review, ending(catalog, now), failing, moved)


def _watch(state: dict, documents: list[dict], texts: dict, now: datetime) -> None:
    watched = state.setdefault("watched", {})
    for name in WATCHED:
        text = texts.get(name)
        rows = [row for d in documents if d["provider"] == name for row in d["prices"]]
        if rows and all(row.get("effective_to") and moment(row["effective_to"]) <= now for row in rows):
            watched.pop(name, None)  # the service has ended, so its page no longer matters
            continue
        cards = _digest([d["prices"] for d in documents if d["provider"] == name])
        seen = watched.setdefault(name, {})
        if seen.get("cards") != cards:
            seen.update(cards=cards, changed_at=None)  # a person has just updated these cards
        if not isinstance(text, str):
            continue
        found = _digest(amounts(text))
        if not amounts(text):
            continue
        if seen.get("prices") not in {None, found}:
            seen["changed_at"] = stamp(now)
        seen["prices"] = found


def report(review: list[str], ends: list[str], failing: list[str], moved: list[str]) -> str:
    sections = [
        ("Prices that need a decision", "The live feed did not apply these. Set the card in `pricing/*.yaml` from the official page.", review),
        ("Rate windows ending", "After its window a model reads as unpriced until a new row is added.", ends),
        ("Pages without automatic reading", "Compare the page with the cards.", moved),
        ("Pages that cannot be read", "The cards stay as they are until the reader in `scripts/price_sources.py` is updated.", failing),
    ]
    parts = [f"### {title}\n\n{note}\n\n" + "\n".join(f"- {line}" for line in lines) for title, note, lines in sections if lines]
    if not parts:
        return ""
    return "Written by the price feed; it updates itself and closes when nothing is left.\n\n" + "\n\n".join(parts) + "\n"


def meaningful(feed: dict, state: dict, review: str) -> str:
    """What must be published now; read times alone can wait for the next heartbeat."""
    pending = {name: [seen.get("pending"), seen.get("listed"), "failing_since" in seen]
               for name, seen in state.get("sources", {}).items()}
    return _digest([feed["documents"], feed["catalogVersion"], state.get("automatic"), pending, state.get("watched"), review])


# -- folding automatic rows into the packaged cards --------------------------------------


_ORDER = ("model_key", "aliases", *RATES, *SERVED, *TIER, *PEAK, "effective_from", "effective_to", "source_url")


def _yaml_row(row: dict) -> str:
    unknown = set(row) - set(_ORDER) - {"observed_at"}
    if unknown:  # leaving a field out would change what the card charges
        raise ValueError(f"{row['model_key']}: cannot write {sorted(unknown)}")
    lines = []
    for name in _ORDER:
        if row.get(name) in (None, []):
            continue
        value = row[name]
        if name == "context_tiers":
            lines.append("    context_tiers:")
            for tier in value:
                lines += [f"      {'- ' if first == 0 else '  '}{field}: {tier[field]}"
                          for first, field in enumerate(f for f in ("min_prompt_tokens", *RATES) if tier.get(f) is not None)]
            continue
        if isinstance(value, bool):
            text = str(value).lower()
        elif isinstance(value, list):
            # "claude-opus-5[1m]" is a name; without its quotes the file would not load again.
            text = "[" + ", ".join(json.dumps(item) if isinstance(item, str) and set(item) & set("[]{},#") else str(item) for item in value) + "]"
        else:
            text = str(value)
            if name in RATES:
                text = f"{Decimal(text):f}"
                text += ".00" if "." not in text else "0" if len(text.split(".")[1]) == 1 else ""
        lines.append(f"    {name}: {text}")
    return "  - " + lines[0].lstrip() + "\n" + "\n".join(lines[1:]) + "\n"


def write_cards(pricing: Path, documents: list[dict], automatic: dict[str, dict], today: str) -> list[str]:
    """Append automatic rows to their provider's file, closing the row each one follows."""
    merged = Catalog(documents, automatic)
    touched = []
    for provider in sorted({entry["provider"] for entry in merged.automatic.values()}):
        name = next(d["file"] for d in documents if d["provider"] == provider and d.get("source_policy") != "owner-asserted")
        path = pricing / name
        text = path.read_text(encoding="utf-8")
        blocks = re.split(r"(?m)^(?=  - model_key: )", text)
        added = []
        for key, entry in sorted(merged.automatic.items()):
            if entry["provider"] != provider:
                continue
            starts = {row["effective_from"] for row in entry["rows"]}
            for row in sorted(merged.rows[key], key=lambda r: moment(r["effective_from"])):
                if row["effective_from"] in starts:
                    added.append(_yaml_row(row))
                    continue
                for index, block in enumerate(blocks):
                    same = re.match(rf"  - model_key: {re.escape(key)}\s*$", block, re.M)
                    began = re.search(r"(?m)^    effective_from: (\S+)$", block)
                    if not same or not began or moment(began[1]) != moment(row["effective_from"]) or not row.get("effective_to"):
                        continue
                    blocks[index] = re.sub(r"(?m)^    effective_to: .*\n", "", block)
                    blocks[index] = re.sub(r"(?m)^(    effective_from: \S+\n)", rf"\g<1>    effective_to: {row['effective_to']}\n", blocks[index])
        text = "".join(blocks).rstrip("\n") + "\n"
        text += f"  # Read from the provider's official page by scripts/build_price_feed.py, {today}.\n" + "".join(added)
        path.write_text(text, encoding="utf-8", newline="\n")
        touched.append(name)
    return touched


# -- command line ------------------------------------------------------------------------


def fetch_all() -> dict[str, str | Exception]:
    from concurrent.futures import ThreadPoolExecutor

    import httpx

    targets = {source.provider: (source.url, source.hosts) for source in SOURCES}
    targets |= {name: (url, (urlsplit(url).hostname,)) for name, url in WATCHED.items()}

    def fetch(item):
        name, (url, hosts) = item
        for attempt in range(2):
            try:
                with httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": "price-feed/1"}) as client:
                    response = client.get(url)
                response.raise_for_status()
                if response.url.scheme != "https" or response.url.host not in hosts:
                    raise ValueError(f"redirected to {response.url.host}")
                if len(response.content) > MAX_PAGE_BYTES:
                    raise ValueError("the page is too large")
                return name, response.content.decode("utf-8")
            except Exception as exc:  # noqa: BLE001 -- reported per source
                failure = exc
        return name, failure

    with ThreadPoolExecutor(max_workers=8) as pool:
        return dict(pool.map(fetch, targets.items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pricing", type=Path, default=ROOT / "pricing")
    parser.add_argument("--out", type=Path, help="the price-feed branch's folder")
    parser.add_argument("--pages", type=Path, help="read <provider>.txt files here instead of the network")
    parser.add_argument("--write-cards", action="store_true", help="fold the automatic rows into pricing/*.yaml")
    args = parser.parse_args(argv)
    from spend_app import __version__

    now = datetime.now(UTC).replace(microsecond=0)
    state_path = args.out / "state.json" if args.out else None
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path and state_path.exists() else {}
    if args.pages:
        texts = {path.stem: path.read_text(encoding="utf-8") for path in args.pages.glob("*.txt")}
    else:
        texts = fetch_all()
    documents = packaged(args.pricing)
    feed, new_state, review = build(documents, state, texts, now, version=__version__)
    if args.write_cards:
        # One read is enough here, OpenRouter's too: a person reviews the diff before it is committed.
        feed, new_state, review = build(documents, new_state, texts, now + timedelta(seconds=1), version=__version__,
                                        hold=timedelta(0))
        print("\n".join(write_cards(args.pricing, documents, new_state["automatic"], f"{now:%Y-%m-%d}")))
        print(review)
        return 0
    if args.out is None:
        json.dump({"automatic": feed["automatic"], "review": review}, sys.stdout, indent=1)
        return 0
    digest, last = meaningful(feed, new_state, review), moment(state.get("published_at"))
    if digest == state.get("published") and last and now - last < HEARTBEAT:
        print("unchanged")
        return 0
    new_state |= {"published": digest, "published_at": stamp(now)}
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "price-feed.json").write_text(json.dumps(feed, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    state_path.write_text(json.dumps(new_state, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    (args.out / "review.md").write_text(review, encoding="utf-8", newline="\n")
    print(f"published: {len(feed['automatic'])} automatic rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
