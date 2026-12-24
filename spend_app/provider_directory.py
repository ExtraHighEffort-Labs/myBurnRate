"""What works with each tool: the one list behind setup, Settings and the docs.

Static product facts only. Nothing here looks at this computer. The tests compare every row with
the provider registry, the limits the app collects, the balances and the consent switches, so a
row cannot promise more than the code does.

After a change, run ``python -m spend_app.provider_directory --write`` to update the docs.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

WINDOWS = {"5h": "5-hour", "weekly": "weekly", "monthly": "monthly"}

# The switches in Settings → Sources that some limits wait for (setup_checks.CONSENT_SWITCHES).
SWITCHES = {
    "zai": "Read Z.AI credits with your Coding Plan key",
    "opencode_go": "Read OpenCode Go usage with OpenCode's sign-in",
    "muse": "Read Muse quota with Muse Code's sign-in",
    "agy": "Read Antigravity limits with the agy command",
    "traycer": "Read limits and running agents with the Traycer command",
}

PLATFORM_NOTE = "macOS is not supported. The Windows app does not read tools inside WSL."


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


@dataclass(frozen=True)
class Tool:
    key: str
    name: str
    brand: str
    # Registry keys. The first one is the reader or connection behind the row.
    sources: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    usage: str = ""
    prices: str = ""
    # The quota lane that reports the limits, and its windows. No windows means no limits.
    lane: str = ""
    limits: tuple[str, ...] = ()
    limits_note: str = ""
    balance: str = ""
    needs: str = ""
    # The consent switch the limits need, or can use.
    switch: str = ""
    experimental: bool = False
    # For a tool that is not supported.
    note: str = ""

    @property
    def supported(self) -> bool:
        return bool(self.usage)

    @property
    def limits_text(self) -> str:
        if self.limits:
            text = _listed([WINDOWS[key] for key in self.limits]).capitalize()
        else:
            text = "No limits of its own" if self.limits_note else "No limits"
        return f"{text}. {self.limits_note}" if self.limits_note else text

    @property
    def summary(self) -> str:
        """The row in one line."""
        if not self.supported:
            return "Not supported"
        if self.balance:
            rest = "Prepaid balance"
        elif self.limits:
            rest = f"{_listed([WINDOWS[key] for key in self.limits]).capitalize()} limit{'s' if len(self.limits) > 1 else ''}"
        else:
            rest = "No limits"
        return f"Usage · {rest}"

    @property
    def platforms(self) -> str:
        if self.limits or self.balance:
            return "Windows. On Linux, usage and API value only."
        return "Windows and Linux"

    def public(self) -> dict:
        return {
            "key": self.key,
            "name": self.name,
            "brand": self.brand,
            "aliases": list(self.aliases),
            "supported": self.supported,
            "experimental": self.experimental,
            "summary": self.summary,
            "usage": self.usage,
            "prices": self.prices,
            "limits": [WINDOWS[key].capitalize() for key in self.limits],
            "limitsText": self.limits_text if self.supported else "",
            "balance": self.balance,
            "needs": self.needs,
            "platforms": self.platforms if self.supported else "",
            "note": self.note,
        }


def _turn_on(switch: str) -> str:
    return f"For limits, turn on “{SWITCHES[switch]}” in Settings → Sources."


TOOLS: tuple[Tool, ...] = (
    Tool(
        "claude-code", "Claude Code", "claude", ("claude_local",),
        ("anthropic", "opus", "sonnet", "haiku", "fable"),
        usage="Its session files. You can add more accounts.",
        prices="Anthropic's API prices",
        lane="claude-code", limits=("5h", "weekly"), limits_note="Claude Ultra has only the weekly one.",
    ),
    Tool(
        "codex", "Codex", "codex", ("codex_local",),
        ("openai", "chatgpt", "gpt", "vs code"),
        usage="Session files of the app, the CLI and VS Code. You can add more profiles.",
        prices="OpenAI's API prices",
        lane="codex", limits=("5h", "weekly"), limits_note="Some plans have only the weekly one.",
    ),
    Tool(
        "opencode", "OpenCode", "opencode-go", ("opencode_local",),
        ("open code", "zen"),
        usage="Its local database. You can add more profiles.",
        prices="API prices of the model you used",
        limits_note="The Z.AI Coding Plan and OpenCode Go you can use in it have theirs.",
    ),
    Tool(
        "zai", "Z.AI Coding Plan", "zai", ("opencode_local", "zcode_local"),
        ("zai", "glm", "zhipu", "bigmodel"),
        usage="Runs in OpenCode and ZCode, counted under those tools",
        prices="Z.AI's API prices",
        lane="opencode", limits=("5h", "weekly"), limits_note="Both count credits.",
        needs=_turn_on("zai"), switch="zai",
    ),
    Tool(
        "zcode", "ZCode", "zcode", ("zcode_local",),
        ("zai", "z.ai", "glm"),
        usage="Its local database. Only runs on the Z.AI Coding Plan.",
        prices="Z.AI's API prices",
        lane="opencode", limits=("5h", "weekly"), limits_note="The same ones as Z.AI Coding Plan.",
        needs=_turn_on("zai"), switch="zai",
    ),
    Tool(
        "opencode-go", "OpenCode Go", "opencode-go", ("opencode_local",),
        ("open code", "go plus"),
        usage="Runs in OpenCode. You can add more profiles.",
        prices="OpenCode Go's own prices",
        lane="opencode-go", limits=("5h", "weekly", "monthly"),
        needs=_turn_on("opencode_go"), switch="opencode_go", experimental=True,
    ),
    Tool(
        "grok", "Grok Build", "grok", ("grok_local",),
        ("xai", "supergrok"),
        usage="Its session files",
        prices="The charge it records, or xAI's API prices",
        lane="grok", limits=("weekly",), limits_note="Read from its own log, so use it once for a new reading.",
        experimental=True,
    ),
    Tool(
        "antigravity", "Antigravity", "antigravity", ("antigravity_local",),
        ("google", "gemini", "agy"),
        usage="The open Antigravity app, and conversations started in T3 Code",
        prices="API prices of the model you used",
        lane="antigravity", limits=("5h", "weekly"),
        limits_note="Gemini models have their own, and Claude and GPT models share theirs.",
        needs=f"The app open. For limits, that or “{SWITCHES['agy']}” in Settings → Sources.", switch="agy",
        experimental=True,
    ),
    Tool(
        "muse", "Muse Code", "muse", ("muse_local",),
        ("meta", "ember", "wonder"),
        usage="Its session files",
        prices="Meta's API prices",
        lane="muse", limits=("5h", "weekly"), limits_note="Meta reports them only for a few hours after you use Muse.",
        needs=_turn_on("muse"), switch="muse", experimental=True,
    ),
    Tool(
        "copilot", "GitHub Copilot CLI", "copilot", ("copilot_local",),
        ("microsoft",),
        usage="Each call in its session files",
        prices="The charge it records, or GitHub's published prices",
        experimental=True,
    ),
    Tool(
        "qoder", "Qoder", "qoder", ("qoder_local",),
        usage="Tokens and credits in its session files",
        prices="API prices of the model. Credits without tokens count at Qoder's list price.",
        experimental=True,
    ),
    Tool(
        "minimax", "MiniMax Agent", "minimax", ("minimax_local",),
        ("mini max",),
        usage="Token counts in its local database",
        prices="API prices of the model you used",
        experimental=True,
    ),
    Tool(
        "traycer", "Traycer", "traycer", ("traycer_local",),
        usage="Runs you started from Traycer",
        prices="A charge the provider reported, or API prices of the model",
        limits_note="It can add those of Claude Code and Grok Build.",
        needs=f"To add them, turn on “{SWITCHES['traycer']}” in Settings → Sources.", switch="traycer", experimental=True,
    ),
    Tool(
        "openrouter", "OpenRouter", "openrouter", ("openrouter",),
        ("open router",),
        usage="Runs in OpenCode and Traycer, counted under those tools",
        prices="The charge it reports through Traycer, or OpenRouter's prices",
        balance="Prepaid balance, with a management key",
        needs="A management key, for the balance. A normal API key does not work.",
    ),
    Tool(
        "deepseek", "DeepSeek", "deepseek", ("deepseek",),
        ("deep seek",),
        usage="Runs in OpenCode, counted under that tool",
        prices="DeepSeek's API prices",
        balance="Prepaid balance in US dollars, with an API key",
        needs="An API key, for the balance. An account that reports only CNY shows no balance.",
    ),
    Tool(
        "openai-admin", "OpenAI Admin", "openai", ("openai_admin",),
        ("organization", "chatgpt"),
        usage="OpenAI's reports for your whole organization",
        prices="The charges OpenAI reports",
        needs="An organization Admin API key. A ChatGPT sign-in does not work.",
    ),
    Tool(
        "anthropic-admin", "Anthropic Admin", "anthropic", ("anthropic_admin",),
        ("organization", "claude"),
        usage="Anthropic's reports for your whole organization",
        prices="The charges Anthropic reports",
        needs="An organization Admin API key. A Claude sign-in does not work.",
    ),
    Tool("cursor", "Cursor", "cursor", note="Older versions read it. This one does not."),
    Tool("xai-api", "xAI API", "xai", ("xai",), ("grok",), note="Only Grok Build is read, not direct use of the API."),
    Tool("requesty", "Requesty", "custom", note="Its usage and balance are not read."),
)


def directory() -> dict:
    """The list as the window shows it."""
    return {"tools": [tool.public() for tool in TOOLS], "note": PLATFORM_NOTE}


# A chosen ZCode folder does not touch the Z.AI limits, and organization reports have no folder.
_SOURCE_NOTES = {
    "zcode_local": "A folder gives usage. The limits of the Z.AI Coding Plan are read separately, with their own switch.",
    "openai_admin": "Usage and charges of your whole organization.",
    "anthropic_admin": "Usage and charges of your whole organization.",
}


def source_note(source: str) -> str:
    """What one source in Settings gives, and what a folder chosen by hand leaves out."""
    if source in _SOURCE_NOTES:
        return _SOURCE_NOTES[source]
    tools = [tool for tool in TOOLS if source in tool.sources]
    if any(tool.balance for tool in tools):
        return "Your prepaid balance. Usage comes from the tools you use it in."
    if any(tool.limits for tool in tools):
        return "The usual folder gives usage and limits. A folder you choose yourself gives usage only."
    return "Gives usage only."


def _label(tool: Tool) -> str:
    return f"{tool.name} *(experimental)*" if tool.experimental else tool.name


def _unsupported() -> str:
    return f"**Not supported:** {_listed([tool.name for tool in TOOLS if not tool.supported])}."


def readme_table() -> str:
    rows = ["| Tool | Usage and API value | Limit or balance |", "| --- | --- | --- |"]
    rows += [f"| {_label(t)} | {t.usage} | {t.balance or t.limits_text} |" for t in TOOLS if t.supported]
    return "\n".join([*rows, "", _unsupported()])


def docs_table() -> str:
    rows = ["| Tool | API value comes from | Limit or balance | What it needs |", "| --- | --- | --- | --- |"]
    rows += [
        f"| **{t.name}**{' (experimental)' if t.experimental else ''} | {t.prices} | {t.balance or t.limits_text} | {t.needs or 'Nothing'} |"
        for t in TOOLS if t.supported
    ]
    notes = [f"- **{t.name}:** {t.note}" for t in TOOLS if not t.supported]
    return "\n".join([*rows, "", f"On Linux you get usage and API value only. {PLATFORM_NOTE}", "", "**Not supported:**", "", *notes])


START = "<!-- What works with each tool. Made by python -m spend_app.provider_directory --write -->"
END = "<!-- End of what works with each tool -->"
DOCS = {"README.md": readme_table, "docs/providers.md": docs_table}


def with_table(text: str, table: str) -> str:
    """``text`` with ``table`` between the two marks."""
    if text.count(START) != 1 or text.count(END) != 1:
        raise ValueError("The marks around the tool table are missing.")
    before, _, rest = text.partition(START)
    return f"{before}{START}\n\n{table}\n\n{END}{rest.partition(END)[2]}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Keep the tool tables in the docs the same as in the app.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="update the docs")
    mode.add_argument("--check", action="store_true", help="fail when the docs are out of date")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    stale = []
    for name, table in DOCS.items():
        raw = (root / name).read_bytes().decode("utf-8")
        text = raw.replace("\r\n", "\n")
        new = with_table(text, table())
        if new == text:
            continue
        stale.append(name)
        if args.write:
            # A Windows checkout can have CRLF endings. Keep them.
            (root / name).write_bytes((new.replace("\n", "\r\n") if "\r\n" in raw else new).encode("utf-8"))
    if args.check and stale:
        print(f"Out of date: {', '.join(stale)}. Run python -m spend_app.provider_directory --write.")
        return 1
    print("Updated: " + ", ".join(stale) if stale else "The tool tables are up to date.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
