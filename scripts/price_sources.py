"""Readers for the providers' own price pages, used by build_price_feed.py.

Each reader turns one official page into ``Listed`` rows: the standard rates a
provider lists for a model, in the fields a rate card uses (USD per million
tokens). A reader reports only what the page states and never guesses: a page
whose layout is not the expected one raises ``PageChanged``, and one model that a
rate card cannot express is returned as a ``problem`` for a person to look at.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser

MILLION = Decimal(1_000_000)
RATES = ("input_per_mtok", "cached_input_per_mtok", "cache_write_per_mtok",
         "cache_write_1h_per_mtok", "output_per_mtok")
TIER = ("long_context_threshold", "long_context_inclusive", "long_context_includes_cache_writes",
        "long_input_multiplier", "long_output_multiplier", "context_tiers")
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_PRICE = re.compile(r"\$\s?([0-9][0-9,]*(?:\.[0-9]+)?)")


class PageChanged(ValueError):
    """The page no longer has the layout its reader knows; nothing on it is used."""


class Unsupported(ValueError):
    """One listed model has a price shape that a rate card cannot express."""


@dataclass(frozen=True)
class Listed:
    model: str
    rates: dict  # rate-card fields the page states; a field that is absent says nothing

    @property
    def free(self) -> bool:
        """The page itself says so: a "Free" cell, or a name such as "x-1-free"."""
        return bool(self.rates.get("free")) or self.model.endswith(("-free", "-contributor"))


@dataclass
class Page:
    models: list[Listed] = field(default_factory=list)
    problems: dict[str, str] = field(default_factory=dict)  # model -> why it needs a person


def price(cell: str) -> Decimal | None:
    """The one dollar amount in a cell; None for "-" or an empty cell."""
    text = re.sub(r"<sup>.*?</sup>", "", cell).replace("\\", "").strip()
    if text in {"", "-", "–", "—", "N/A"}:
        return None
    if text.lower() == "free":
        return Decimal(0)
    found = _PRICE.findall(text)
    if len(found) != 1:
        raise Unsupported(f"not a single price: {text[:60]!r}")
    return Decimal(found[0].replace(",", ""))


def tier(short: dict, long: dict, *, threshold: int, inclusive: bool) -> dict:
    """The long-context card fields for two price rows of one model.

    One multiplier for every input class and one for output when the page's prices
    move that way, otherwise the long prompt's own rates.
    """
    ratios = {name: round(long[name] / short[name], 9) for name in RATES
              if short.get(name) and long.get(name) is not None}
    inputs = {value for name, value in ratios.items() if name != "output_per_mtok"}
    if len(inputs) != 1 or "output_per_mtok" not in ratios:
        return context_tiers(short, [(threshold if inclusive else threshold + 1, long)])
    return {"long_context_threshold": threshold, "long_context_inclusive": inclusive,
            "long_input_multiplier": inputs.pop(), "long_output_multiplier": ratios["output_per_mtok"]}


def context_tiers(short: dict, longer: list[tuple[int, dict]]) -> dict:
    """The card field for prompt lengths that each have their own rates.

    ``longer`` holds (first prompt length, rates). Every tier must state what the
    short prompt states; a rate that is missing is never filled in.
    """
    tiers = []
    for minimum, rates in sorted(longer, key=lambda item: item[0]):
        stated = {name for name in RATES if short.get(name) is not None}
        if stated != {name for name in RATES if rates.get(name) is not None}:
            raise Unsupported("a long-context tier that leaves out a price")
        full = {"cached_input_per_mtok": rates["input_per_mtok"], "cache_write_per_mtok": Decimal(0)} | rates
        tiers.append({"min_prompt_tokens": minimum, **{name: full[name] for name in RATES if name in full}})
    if len({item["min_prompt_tokens"] for item in tiers}) != len(tiers):
        raise Unsupported("two long-context tiers that start at the same length")
    return {"context_tiers": tiers}


def served(standard: dict, listed: dict) -> Decimal | None:
    """What a speed costs against the Standard price, when one multiplier fits all it lists.

    A listed price can be rounded to the cent ($0.13 for half of $0.25).
    """
    ratio = round(listed["input_per_mtok"] / standard["input_per_mtok"], 9)
    if all(abs(value - standard[name] * ratio) <= Decimal("0.005") for name, value in listed.items()
           if standard.get(name)) and round(listed["output_per_mtok"] / standard["output_per_mtok"], 9) == ratio:
        return ratio
    return None


def _rates(**values: Decimal | None) -> dict:
    return {f"{name}_per_mtok": value for name, value in values.items() if value is not None}


def markdown_tables(text: str) -> Iterable[tuple[list[str], list[list[str]]]]:
    header: list[str] | None = None
    rows: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        line = line.strip().removeprefix(">").strip()  # older models sit in a quoted table
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if header is None:
                header = cells
            elif not all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                rows.append(cells)
        elif header is not None:
            yield header, rows
            header, rows = None, []


class _Tables(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._cell: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.tables[-1].append([])
        elif tag in {"td", "th"} and self.tables and self.tables[-1]:
            self._cell = ""

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self._cell is not None:
            self.tables[-1][-1].append(" ".join(self._cell.split()))
            self._cell = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell += data + " "


def html_tables(text: str) -> list[list[list[str]]]:
    parser = _Tables()
    parser.feed(text)
    return parser.tables


def _collect(page: Page, rows: Iterable[tuple[str, Callable[[], dict]]]) -> Page:
    for model, read in rows:
        try:
            page.models.append(Listed(model, read()))
        except Unsupported as exc:
            page.problems[model] = str(exc)
    return page


# -- providers ---------------------------------------------------------------------------


def anthropic(text: str, now: datetime) -> Page:
    wanted = ["Model", "Base input tokens", "5m cache writes", "1h cache writes", "Cache hits and refreshes", "Output tokens"]
    rows = next((rows for header, rows in markdown_tables(text) if header == wanted), None)
    if not rows:
        raise PageChanged("the model pricing table was not found")
    grouped: dict[str, list[tuple[str, list[str]]]] = {}
    for cells in rows:
        name = re.match(r"Claude ([A-Za-z]+) ([0-9]+(?:\.[0-9]+)?)", cells[0])
        if name is None or len(cells) != 6:
            raise PageChanged(f"unexpected model row {cells[0][:60]!r}")
        model = f"claude-{name[1].lower()}-{name[2].replace('.', '-')}"
        grouped.setdefault(model, []).append((cells[0], cells))
    fast = {}
    for header, table in markdown_tables(text[text.find("### Fast mode pricing"):]):
        if header == ["Model", "Input", "Output"]:
            for cells in table:
                for name in re.findall(r"Claude ([A-Za-z]+) ([0-9]+(?:\.[0-9]+)?)", cells[0]):
                    fast[f"claude-{name[0].lower()}-{name[1].replace('.', '-')}"] = cells
        break
    local = re.search(r"For Claude ([0-9.]+) and later models, specifying US-only inference .{0,120}? incurs a ([0-9.]+)x multiplier "
                      r"on all token pricing categories", text)

    def extras(model, rates):
        """Fast mode and US-only inference, both multipliers on every token class."""
        if model in fast:
            multiplier = served(rates, _rates(input=price(fast[model][1]), output=price(fast[model][2])))
            if multiplier is None:
                raise Unsupported("Fast mode does not move input and output alike")
            rates["fast_multiplier"] = multiplier
        if local and Decimal(".".join(model.split("-")[2:])) >= Decimal(local[1]):
            rates["us_multiplier"] = Decimal(local[2])
        return rates

    def read(entries):
        def one(cells):
            return _rates(input=price(cells[1]), cache_write=price(cells[2]), cache_write_1h=price(cells[3]),
                          cached_input=price(cells[4]), output=price(cells[5]))

        if len(entries) == 1:
            return one(entries[0][1])
        short = next((e for e in entries if "up to" in e[0]), None)
        long = next((e for e in entries if "over" in e[0]), None)
        limit = re.search(r"over ([0-9,]+) tokens", long[0]) if long else None
        if len(entries) != 2 or short is None or limit is None:
            raise Unsupported("listed more than once without a prompt-length tier")
        base = one(short[1])
        # Anthropic counts cache reads and writes in the prompt length.
        return base | tier(base, one(long[1]), threshold=int(limit[1].replace(",", "")), inclusive=False) | {
            "long_context_includes_cache_writes": True}

    return _collect(Page(), ((model, lambda m=model, e=entries: extras(m, read(e))) for model, entries in grouped.items()))


def openai(text: str, now: datetime) -> Page:
    start = text.find("### Standard pricing data")
    end = text.find("### Fast pricing data")
    if start < 0 or end < start or "272K" not in text:
        raise PageChanged("the Standard pricing section was not found")
    def one(cells, columns):
        rates = _rates(**{name: price(cells[index]) for name, index in columns.items()})
        if "input_per_mtok" not in rates or "output_per_mtok" not in rates:
            raise Unsupported("no input or output price")
        # "-" means the model has no cached rate (every input token is billed in
        # full) and no cache-write charge.
        return {"cached_input_per_mtok": rates["input_per_mtok"], "cache_write_per_mtok": Decimal(0)} | rates

    speeds: dict[str, dict[str, tuple[dict, dict]]] = {}
    for name, heading in (("fast", "### Fast pricing data"), ("ultrafast", "### Ultrafast pricing data"), ("flex", "#### Flex")):
        section = text[text.find(heading) + len(heading):] if heading in text else ""
        for header, table in markdown_tables(re.split(r"(?m)^#{2,4} ", section)[0]):
            for cells in table:
                if header[:3] == ["Model", "Short context input", "Short context output"] and len(cells) == 11:
                    listed = _rates(input=price(cells[1]), output=price(cells[2]), cached_input=price(cells[3]), cache_write=price(cells[4]))
                    long = _rates(input=price(cells[6]), output=price(cells[7]))
                elif header == ["Model", "Input", "Output", "Cached input"]:
                    listed, long = _rates(input=price(cells[1]), output=price(cells[2]), cached_input=price(cells[3])), {}
                else:
                    continue  # the Cyber and ChatGPT models, which have no Standard price
                if {"input_per_mtok", "output_per_mtok"} <= set(listed):
                    speeds.setdefault(cells[0].split(" ")[0], {})[name] = listed, long

    def with_speeds(model, rates):
        for name, (listed, long) in speeds.get(model, {}).items():
            multiplier = served(rates, listed)
            if multiplier is None or long and any(
                long[f"{side}_per_mtok"] != listed[f"{side}_per_mtok"] * rates.get(f"long_{side}_multiplier", 1) for side in ("input", "output")
            ):
                raise Unsupported(f"{name} does not move every price alike")
            if "long_context_threshold" in rates:
                rates[f"{name}_long_context"] = bool(long)
            rates[f"{name}_multiplier"] = multiplier
        return rates

    rows: list[tuple[str, Callable[[], dict]]] = []
    for header, table in markdown_tables(text[start:end]):
        if header[:2] == ["Model", "Short context input"] and len(header) == 11:
            def read(cells):
                short = one(cells, {"input": 1, "output": 2, "cached_input": 3, "cache_write": 4})
                long = one(cells, {"input": 6, "output": 7, "cached_input": 8, "cache_write": 9})
                return short | tier(short, long, threshold=272_000, inclusive=False)
        elif header == ["Model", "Input", "Output", "Cached input"]:
            def read(cells):
                return one(cells, {"input": 1, "output": 2, "cached_input": 3})
        else:
            raise PageChanged("the Standard pricing tables have new columns")
        rows += [(cells[0].split(" ")[0], lambda c=cells, r=read: with_speeds(c[0].split(" ")[0], r(c))) for cells in table]
    if len(rows) < 10:
        raise PageChanged("the Standard pricing tables are nearly empty")

    # Specialised models, standard tier only. A row that names no context length has one
    # price for every prompt.
    grouped: dict[str, dict[str, list[str]]] = {}
    for header, table in markdown_tables(text):
        if header != ["Category", "Model", "Input", "Output", "Cached input", "30m write", "12h write"]:
            continue
        for cells in table:
            name = re.fullmatch(r"([a-z0-9.\-]+)(?: \((short|long) context\))?", cells[1])
            # A model without an output price (an embedding, a transcriber) is not one a card can price.
            if name and (name[2] == "long" or price(cells[3]) is not None):
                grouped.setdefault(name[1], {}).setdefault(name[2] or "short", cells)
        break

    def special(entry):
        columns = {"input": 2, "output": 3, "cached_input": 4, "cache_write": 5}
        short = one(entry["short"], columns)
        if "long" not in entry or price(entry["long"][2]) is None:
            return short
        return short | tier(short, one(entry["long"], columns), threshold=272_000, inclusive=False)

    listed = {model for model, _ in rows}
    rows += [(model, lambda e=entry: special(e)) for model, entry in grouped.items()
             if "short" in entry and model not in listed]
    return _collect(Page(), rows)


def xai(text: str, now: datetime) -> Page:
    wanted = ["Model", "Context", "Input / 1M tokens", "Cached input / 1M tokens", "Output / 1M tokens"]
    rows = next((rows for header, rows in markdown_tables(text) if header == wanted), None)
    if not rows:
        raise PageChanged("the text model table was not found")
    grouped: dict[str, dict[str, tuple[str, list[str]]]] = {}
    for cells in rows:
        name = re.fullmatch(r"([a-z0-9.\-]+)(?: \((<|≥) ([0-9]+)k prompt tokens\))?", cells[0])
        if name is None:
            raise PageChanged(f"unexpected model row {cells[0][:60]!r}")
        grouped.setdefault(name[1], {})[name[2] or "<"] = (name[3] or "", cells)

    def read(entry):
        def one(cells):
            return _rates(input=price(cells[2]), cached_input=price(cells[3]), output=price(cells[4]))

        short = one(entry["<"][1])
        if "≥" not in entry:
            return short
        return short | tier(short, one(entry["≥"][1]), threshold=int(entry["≥"][0]) * 1000, inclusive=True)

    return _collect(Page(), ((model, lambda e=entry: read(e)) for model, entry in grouped.items() if "<" in entry))


def zai(text: str, now: datetime) -> Page:
    wanted = ["Model", "Input", "Cached Input", "Cached Input Storage", "Output"]
    tables = [rows for header, rows in markdown_tables(text) if header == wanted]
    if not tables:
        raise PageChanged("the model tables were not found")

    def read(cells):
        # Cache storage is listed as free; a price there would be a new charge.
        if "free" not in cells[3].lower() and price(cells[3]) is not None:
            raise Unsupported("cached input storage is no longer free")
        found = _rates(input=price(cells[1]), cached_input=price(cells[2]), output=price(cells[4]))
        return found | {"free": True} if cells[1].lower() == "free" else found

    return _collect(Page(), ((cells[0].lower(), lambda c=cells: read(c)) for rows in tables for cells in rows))


def deepseek(text: str, now: datetime) -> Page:
    table = next((t for t in html_tables(text) if t and t[0] and t[0][0] == "MODEL"), None)
    if table is None:
        raise PageChanged("the model table was not found")
    models = [re.sub(r"\s*\([0-9]+\)$", "", cell) for cell in table[0][1:]]
    prices: dict[str, list[list[str]]] = {}
    label = ""
    for row in table[1:]:
        kind = next((cell for cell in row if cell in {"OFF-PEAK", "PEAK"}), None)
        if kind is None:
            continue
        label = next((cell for cell in row if cell.startswith("1M ")), label)
        prices.setdefault(label, []).append([kind, *row[-len(models):]])
    names = {"1M INPUT TOKENS (CACHE HIT)": "cached_input_per_mtok",
             "1M INPUT TOKENS (CACHE MISS)": "input_per_mtok", "1M OUTPUT TOKENS": "output_per_mtok"}
    if set(prices) != set(names) or any([r[0] for r in rows] != ["OFF-PEAK", "PEAK"] for rows in prices.values()):
        raise PageChanged("the off-peak and peak rows changed")

    def read(index):
        rates, peaks = {}, set()
        for label, name in names.items():
            low, high = (price(row[index + 1]) for row in prices[label])
            if not low or not high:
                raise Unsupported("a price is missing")
            rates[name] = low
            peaks.add(high / low)
        if len(peaks) != 1:
            raise Unsupported("peak prices do not share one multiplier")
        return rates | {"peak_multiplier": peaks.pop()}

    return _collect(Page(), ((model, lambda i=index: read(i)) for index, model in enumerate(models)))


_GOOGLE_DATED = re.compile(
    r"^(?P<now>\$[0-9.,]+)(?: \([^)]*\))? through (?P<end>[A-Z][a-z]+ [0-9]{1,2}, [0-9]{4})\. "
    r"(?P<next>\$[0-9.,]+)(?: \([^)]*\))? starting ")
_GOOGLE_TIER = re.compile(
    r"^(?P<low>\$[0-9.,]+), prompts <= (?P<limit>[0-9]+)k tokens (?P<high>\$[0-9.,]+), prompts > [0-9]+k")
_GOOGLE_OTHER = re.compile(r"image|banana|tts|live|audio|transcribe|omni|embedding|robotics|decision|computer-use")
_GOOGLE_FLAT = re.compile(r"^(?P<now>\$[0-9.,]+)(?: \((?P<kind>[^)]*)\))?")


def _google_cell(cell: str, now: datetime) -> tuple[Decimal, Decimal | None, int | None]:
    """(price now, long-context price, tier limit) for the text tokens in one cell."""
    dated = _GOOGLE_DATED.match(cell)
    if dated:
        last = datetime.strptime(dated["end"], "%B %d, %Y").replace(tzinfo=UTC)
        return price(dated["now"] if now.date() <= last.date() else dated["next"]), None, None
    tiered = _GOOGLE_TIER.match(cell)
    if tiered:
        return price(tiered["low"]), price(tiered["high"]), int(tiered["limit"]) * 1000
    flat = _GOOGLE_FLAT.match(cell)
    if flat is None or (flat["kind"] and "text" not in flat["kind"]):
        raise Unsupported(f"not a text-token price: {cell[:60]!r}")
    return price(flat["now"]), None, None


def google(text: str, now: datetime) -> Page:
    page, sections = Page(), re.split(r"(?m)^## ", text)[1:]
    if len(sections) < 5:
        raise PageChanged("the model sections were not found")
    rows = []
    for section in sections:
        name = re.search(r"\[`(gemini-[a-z0-9.\-]+)`\]\(", section[:600])
        table = re.search(r"(?ms)^\s*Standard\s*$.*?<table>(.*?)</table>", section)
        # Image, speech, live-audio, robotics and decision models are not text-token chat models.
        if name is None or table is None or _GOOGLE_OTHER.search(name[1]):
            continue
        cells = {}
        for row in re.findall(r"(?s)<tr>(.*?)</tr>", table[1]):
            parts = [" ".join(re.sub(r"</?[a-z][^>]*>", " ", html.unescape(part)).split())
                     for part in re.findall(r"(?s)<t[hd][^>]*>(.*?)</t[hd]>", row)]
            if len(parts) >= 2:
                cells[parts[0].split(" (")[0].lower()] = parts[-1]
        output = cells.get("output price", "")
        if "input price" not in cells or not output or re.search(r"\([^)]*(image|audio|video|music)|/min", output):
            continue

        def read(cells=cells, output=output):
            base = {"input": _google_cell(cells["input price"], now), "output": _google_cell(output, now)}
            if "context caching price" in cells and cells["context caching price"].startswith("$"):
                base["cached_input"] = _google_cell(cells["context caching price"], now)
            else:
                base["cached_input"] = base["input"]
            short = _rates(**{name: value[0] for name, value in base.items()})
            limits = {value[2] for value in base.values()}
            if limits == {None}:
                return short
            if len(limits) != 1:
                raise Unsupported("only some prices have a long-context tier")
            long = _rates(**{name: value[1] for name, value in base.items()})
            return short | tier(short, long, threshold=limits.pop(), inclusive=False)

        rows.append((name[1], read))
    if not rows:
        raise PageChanged("no text model was found")
    return _collect(page, rows)


def _number(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise Unsupported(f"not a number: {value!r}")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation as exc:
        raise Unsupported(f"not a number: {value!r}") from exc
    if not parsed.is_finite() or parsed < 0:
        raise Unsupported(f"not a price: {value!r}")
    return parsed


def opencode_go(text: str, now: datetime) -> Page:
    document = json.loads(text)
    rows = document.get("data") if isinstance(document, dict) else None
    if not isinstance(rows, list) or not rows:
        raise PageChanged("no model list")

    def rates(entry, output):
        cache = entry.get("cache") or {}
        write = cache.get("write", 0)
        by_age = write if isinstance(write, dict) else {}
        if by_age:
            write = by_age.get("5m", by_age.get("30m"))
        return _rates(input=_number(entry.get("price")), output=_number(output),
                      cached_input=_number(cache.get("read", entry.get("price"))), cache_write=_number(write),
                      cache_write_1h=_number(by_age["1h"]) if "1h" in by_age else None)

    def read(row):
        cost = row.get("cost") or {}
        entry, output = cost["text"]["input"], cost["text"]["output"]
        found = rates(entry, output["price"])
        over_in, over_out = entry.get("overrides") or [], output.get("overrides") or []
        if over_in or over_out:
            if len(over_in) != 1 or len(over_out) != 1 or over_in[0]["when"] != over_out[0]["when"]:
                raise Unsupported("more than one price tier")
            limit = over_in[0]["when"].get("context", {}).get("gt")
            if type(limit) is not int or len(over_in[0]["when"]) != 1:
                raise Unsupported("a price tier that is not a prompt length")
            found |= tier(found, rates(over_in[0], over_out[0]["price"]), threshold=limit, inclusive=False)
        multipliers = cost.get("multipliers") or []
        if multipliers:
            if len(multipliers) != 1:
                raise Unsupported("more than one price multiplier")
            found |= _peak(multipliers[0])
        return found

    page = Page()
    chat = []
    for row in rows:
        # Embedding and decision models list no output price; they are not chat usage.
        output = (((row.get("cost") or {}).get("text") or {}).get("output") or {}).get("price")
        entry = (((row.get("cost") or {}).get("text") or {}).get("input") or {}).get("price")
        if isinstance(row.get("id"), str) and output is not None and entry is not None and (output or not entry):
            chat.append(row)

    def guarded(row):
        try:
            return read(row)
        except (KeyError, TypeError, AttributeError) as exc:
            raise Unsupported(f"unexpected price fields ({type(exc).__name__})") from exc

    return _collect(page, ((row["id"].lower(), lambda r=row: guarded(r)) for row in chat))


def _peak(entry: dict) -> dict:
    when = entry["when"]
    if set(when) != {"utc_days", "any"}:
        raise Unsupported("a multiplier that is not a UTC peak window")
    hours = []
    for window in when["any"]:
        bounds = {key: value for part in window["all"] for key, value in part["utc_hours"].items()}
        start, end = re.fullmatch(r"(\d\d):00", bounds["gte"]), re.fullmatch(r"(\d\d):00", bounds["lt"])
        if not start or not end:
            raise Unsupported("a peak window that does not start on the hour")
        hours.append([int(start[1]), int(end[1])])
    days = list(when["utc_days"]["in"])
    if not set(days) <= set(_DAYS):
        raise Unsupported("unknown peak days")
    return {"peak_hours_utc": hours, "peak_weekdays": days, "peak_multiplier": _number(entry["factor"])}


_CLOCK = {"utc_start", "utc_end", "utc_days"}


def _clock(overrides: list[dict], rates: Callable[[dict], dict]) -> dict:
    """Time-of-day prices as the off-peak rates plus the card's peak fields."""
    grid: dict[tuple[int, int], dict] = {}
    for day in range(7):
        for hour in range(24):
            for item in overrides:
                days = [str(name)[:3].lower() for name in item.get("utc_days") or _DAYS]
                start, end = item.get("utc_start", 0), item.get("utc_end", 2400)
                if type(start) is not int or type(end) is not int or start % 100 or end % 100:
                    raise Unsupported("a time-of-day price that does not start on the hour")
                now = hour * 100
                inside = start <= now < end if start < end else now >= start or now < end
                if _DAYS[day] in days and inside:
                    if (day, hour) in grid:
                        raise Unsupported("time-of-day prices that overlap")
                    grid[day, hour] = rates(item)
    if len(grid) != 7 * 24:
        raise Unsupported("time-of-day prices that leave hours open")
    low = min(grid.values(), key=lambda item: item["input_per_mtok"])
    high = max(grid.values(), key=lambda item: item["input_per_mtok"])
    if any(value not in (low, high) for value in grid.values()) or set(low) != set(high):
        raise Unsupported("more than two time-of-day prices")
    ratios = {round(high[name] / low[name], 9) for name in low if low[name]}
    if len(ratios) != 1:
        raise Unsupported("peak prices do not share one multiplier")
    peak = {day: [hour for hour in range(24) if grid[day, hour] is not low and grid[day, hour] == high] for day in range(7)}
    if low == high:
        return low
    hours = next(value for value in peak.values() if value)
    if any(value not in ([], hours) for value in peak.values()):
        raise Unsupported("peak hours that differ between days")
    windows = [[hour, hour + 1] for hour in hours]
    merged = [windows[0]]
    for start, end in windows[1:]:
        if start == merged[-1][1]:
            merged[-1][1] = end
        else:
            merged.append([start, end])
    return low | {"peak_hours_utc": merged, "peak_weekdays": [_DAYS[d] for d in range(7) if peak[d]],
                  "peak_multiplier": ratios.pop()}


def openrouter(text: str, now: datetime) -> Page:
    document = json.loads(text)
    rows = document.get("data") if isinstance(document, dict) else None
    if not isinstance(rows, list) or len(rows) < 50:
        raise PageChanged("the model list is missing or nearly empty")
    names = {"input_per_mtok": "prompt", "output_per_mtok": "completion", "cached_input_per_mtok": "input_cache_read",
             "cache_write_per_mtok": "input_cache_write", "cache_write_1h_per_mtok": "input_cache_write_1h"}

    def rates(pricing):
        return {name: _number(pricing[key]) * MILLION for name, key in names.items() if pricing.get(key) is not None}

    def with_overrides(pricing):
        found = rates(pricing)
        overrides = pricing.get("overrides") or []
        if any(set(item) & _CLOCK for item in overrides):
            if any("min_prompt_tokens" in item for item in overrides):
                raise Unsupported("a long-context tier and time-of-day prices together")
            return _clock(overrides, rates)
        # OpenRouter's schema (components.schemas.PricingOverride): the entry with the highest
        # threshold strictly below the total prompt prices the whole request, and a price it
        # leaves out stays at the base price.
        longer = []
        for item in overrides:
            limit = item.get("min_prompt_tokens")
            if type(limit) is not int or set(item) - {"min_prompt_tokens"} - set(pricing):
                raise Unsupported("a price tier that is not a prompt length")
            longer.append((limit, found | rates(item)))
        if len(longer) == 1:
            found |= tier(found, longer[0][1], threshold=longer[0][0], inclusive=False)
        elif longer:
            found |= context_tiers(found, [(limit + 1, item) for limit, item in longer])
        if longer and "context_tiers" not in found:
            found["long_context_includes_cache_writes"] = True
        return found

    def read(row):
        found = with_overrides(row["pricing"])
        # A host with no separate read price offers no discount. Resolve this after
        # overrides so a partial tier keeps the base price and an explicit zero survives.
        found.setdefault("cached_input_per_mtok", found["input_per_mtok"])
        return found

    listed = []
    for row in rows:
        model, pricing = str(row.get("id") or "").lower(), row.get("pricing")
        modalities = (row.get("architecture") or {}).get("output_modalities") or ["text"]
        # ":batch"/":free" variants, "~vendor/latest" aliases, routers (priced -1 or 0)
        # and models that return images or audio are not standard token prices.
        if (not re.fullmatch(r"[a-z0-9][a-z0-9.\-]*/[a-z0-9][a-z0-9._\-]*", model) or not isinstance(pricing, dict)
                or modalities != ["text"] or not re.fullmatch(r"[0-9.eE\-]*[1-9][0-9.eE\-]*", str(pricing.get("prompt")))
                or str(pricing.get("prompt")).startswith("-")):
            continue
        listed.append((model, lambda r=row: read(r)))
    if len(listed) < 50:
        raise PageChanged("the model list is nearly empty")
    return _collect(Page(), listed)


@dataclass(frozen=True)
class Source:
    """One official page, and how its model names map to rate-card keys."""

    provider: str
    url: str
    hosts: tuple[str, ...]  # hosts the request may end on after redirects
    read: Callable[[str, datetime], Page]
    card_url: str  # source_url written on a card; "{model}" is the listed name
    keys: tuple[str, ...]  # card keys to look for, the first is used for a new card
    aliases: tuple[str, ...] = ()  # for a new card
    adds: bool = True  # False: a model without a card needs a person


def _dotted(model: str) -> str:
    return re.sub(r"(?<=\d)-(?=\d)", ".", model)


def expand(patterns: Iterable[str], model: str) -> list[str]:
    return list(dict.fromkeys(p.format(model=model, dotted=_dotted(model), name=model.rsplit("/", 1)[-1]) for p in patterns))


SOURCES = (
    Source("anthropic", "https://platform.claude.com/docs/en/about-claude/pricing.md", ("platform.claude.com",),
           anthropic, "https://platform.claude.com/docs/en/about-claude/pricing", ("{model}",),
           ("opencode:{model}", "opencode:anthropic/{dotted}", "antigravity:{model}", "antigravity:{model}-low",
            "antigravity:{model}-medium", "antigravity:{model}-high")),
    Source("openai", "https://developers.openai.com/api/docs/pricing.md", ("developers.openai.com",),
           openai, "https://developers.openai.com/api/docs/pricing", ("{model}",),
           ("opencode:{model}", "opencode:openai/{model}")),
    Source("google", "https://ai.google.dev/gemini-api/docs/pricing.md.txt", ("ai.google.dev", "aistudio.google.com"),
           google, "https://ai.google.dev/gemini-api/docs/pricing#{model}", ("antigravity:{model}", "{model}"),
           ("{model}", "antigravity:{model}-minimal", "antigravity:{model}-low", "antigravity:{model}-medium",
            "antigravity:{model}-high", "antigravity:{model}-xhigh", "antigravity:{model}-tiered",
            "antigravity:{model}-tiered-high", "opencode:{model}", "opencode:google/{model}")),
    Source("xai", "https://docs.x.ai/developers/pricing.md", ("docs.x.ai", "docs.grok.com"),
           xai, "https://docs.x.ai/developers/pricing", ("xai:{model}",),
           ("supergrok:{model}", "opencode:{model}", "opencode:xai/{model}")),
    Source("zai", "https://docs.z.ai/guides/overview/pricing.md", ("docs.z.ai",),
           zai, "https://docs.z.ai/guides/overview/pricing.md", ("zcode:{model}", "opencode:{model}"),
           ("opencode:{model}", "opencode:z-ai/{model}", "opencode:zhipuai/{model}", "zai:{model}", "{model}")),
    Source("deepseek", "https://api-docs.deepseek.com/quick_start/pricing", ("api-docs.deepseek.com",),
           deepseek, "https://api-docs.deepseek.com/quick_start/pricing", ("deepseek:{model}",), adds=False),
    Source("opencode-go", "https://opencode.ai/zen/go/v1/models", ("opencode.ai",),
           opencode_go, "https://opencode.ai/docs/go/", ("opencode-go:{model}",)),
    Source("openrouter", "https://openrouter.ai/api/v1/models", ("openrouter.ai",),
           openrouter, "https://openrouter.ai/api/v1/models?q={model}", ("openrouter:{model}", "openrouter:{name}"),
           ("opencode:{model}", "opencode:{name}", "{name}")),
)
# OpenRouter's list shows the cheapest host of a model. Only for these makers does a model's
# short name go to an OpenRouter row, until the reader of the maker's own page takes it back.
# For anyone else a short name would put one host's price on usage that never went there.
SHORT_NAMES = frozenset({"anthropic", "openai", "google", "x-ai", "z-ai", "deepseek"})


def card_names(source: Source, model: str) -> list[str]:
    """The other names a new card for this listed model answers to."""
    if source.provider == "openrouter" and model.split("/")[0] not in SHORT_NAMES:
        return expand(("opencode:{model}",), model)
    return expand(source.aliases, model)

# Pages without a table a reader can trust: only a change in their prices is reported.
WATCHED = {
    "meta": "https://dev.meta.ai/docs/pricing-rate-limits",
    "inception": "https://docs.inceptionlabs.ai/get-started/models",
    "isoquant": "https://api.isoquant.ai/v1/models",
    "opencode-zen": "https://opencode.ai/docs/console/models",
    "copilot": "https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing",
}


def amounts(text: str) -> list[str]:
    """Every price a watched page or model list shows, for noticing that one moved."""
    if text.lstrip().startswith(("{", "[")):
        found: list[str] = []

        def walk(value: object, path: str, priced: bool) -> None:
            if isinstance(value, dict):
                for name, item in value.items():
                    walk(item, f"{path}/{name}", priced or "pric" in name.lower())
            elif isinstance(value, list):
                for item in value:  # by its own name, so a new order is not a new price
                    walk(item, f"{path}/{item.get('id', '')}" if isinstance(item, dict) else path, priced)
            elif priced and value is not None:
                found.append(f"{path}={value}")

        try:
            walk(json.loads(text), "", False)
        except ValueError:
            return []
        return sorted(found)
    visible = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", text)
    return sorted(_PRICE.findall(html.unescape(re.sub(r"<[^>]+>", " ", visible))))
