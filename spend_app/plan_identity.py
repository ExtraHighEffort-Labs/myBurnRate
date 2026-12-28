"""Resolve plan associations for reports without modifying plans or usage."""

import re

PROFILE_TOOL_FAMILIES = (
    "claude-code",
    "opencode-go",
    "zcode",
    "codex",
    "grok",
    "antigravity",
    "muse",
    "copilot",
    "qoder",
    "minimax",
)

# Adapter IDs and older setup preset keys are not necessarily event tool keys.
_ALIASES = {
    "zcode": "opencode",
    "cursor": "grok",
    "z.ai": "opencode",
    "zai": "opencode",
    "zcode_local": "opencode",
    "opencode_local": "opencode-go",
    "opencode_go": "opencode-go",
    "claude_local": "claude-code",
    "claude": "claude-code",
    "codex_local": "codex",
    "chatgpt": "codex",
    "grok_local": "grok",
    "antigravity_local": "antigravity",
    "google_ai_ultra": "antigravity",
    "google_ai_pro": "antigravity",
    "google_ai_ultra_5x": "antigravity",
    "google-ai": "antigravity",
    "google-ai-ultra": "antigravity",
    "muse_local": "muse",
    "muse-code": "muse",
    "muse_code": "muse",
    "muse code": "muse",
    "muse_power": "muse",
    "github-copilot": "copilot",
    "copilot_local": "copilot",
}


def canonical_tool_key(tool_key: str) -> str:
    key = str(tool_key or "").strip().lower()
    return _ALIASES.get(key, key)


def profile_family_tool_key(tool_key: str) -> str:
    """Extra profiles use a family prefix, e.g. claude-code-work."""
    key = str(tool_key or "").strip().lower()
    for family in PROFILE_TOOL_FAMILIES:
        if key.startswith(family + "-"):
            return family
    return key


# Only whole, recognizable plan names may disambiguate an old Custom entry.
# A free-form label mentioning more than one product must remain unassigned.
_NAMES = {
    "antigravity": r"(?:antigravity|google ai)(?: (?:pro|ultra))?",
    "muse": r"muse(?: code)?(?: power usage)?",
    "copilot": r"github copilot(?: (?:pro\+?|business|enterprise))?",
    "codex": r"(?:codex|chatgpt)(?: (?:pro|plus|team|business))?",
    "claude-code": r"claude(?: code)?(?: (?:pro|max|ultra))?",
    "grok": r"(?:super ?grok|grok)(?: (?:heavy|premium|super|ultra))?",
    "opencode": r"(?:z\.?ai|glm)(?: coding plan)?(?: lite)?",
    "opencode-go": r"opencode go(?: plus)?",
}


def normalized_name(name: str) -> str:
    return " ".join(name.casefold().split())


def named_tool(name: str) -> str | None:
    label = normalized_name(name)
    label = re.sub(
        r" (?:\((?:personal|work)\)|(?:[·–-] )?(?:personal|work))$", "", label
    )
    label = re.sub(r" \$?\d+(?:\.\d{1,2})?(?:x|/mo)?$", "", label)
    return next(
        (key for key, pattern in _NAMES.items() if re.fullmatch(pattern, label)), None
    )


def plan_usage_key(term: dict) -> str:
    key = canonical_tool_key(profile_family_tool_key(term["tool_key"]))
    if key == "custom":
        return named_tool(term.get("name", "")) or key
    return key


def duplicate_candidates(plans: list[dict]) -> None:
    """Flag overlapping equal terms. Keep different labels and profile IDs distinct."""
    buckets = {}
    matches = {p["id"]: set() for p in plans}
    for plan in plans:
        if plan.get("excluded"):
            continue
        for term in plan["terms"]:
            start = term["start_date"]
            end = min(term["end_date"] or "9999", plan["end_date"] or "9999")
            if end < start:
                continue
            raw = canonical_tool_key(term["tool_key"])
            key = term["usage_key"] if raw == "custom" else raw
            identity = (
                key,
                normalized_name(term["name"]),
                term["amount_usd"],
                term["cadence"],
            )
            for other, first, last in buckets.setdefault(identity, []):
                if start <= last and first <= end and other != plan["id"]:
                    matches[plan["id"]].add(other)
                    matches[other].add(plan["id"])
            buckets[identity].append((plan["id"], start, end))
    for plan in plans:
        plan["duplicate_ids"] = sorted(matches[plan["id"]])
