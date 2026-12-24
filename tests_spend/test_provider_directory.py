"""The list of what works with each tool matches the code, the docs and the window."""

from __future__ import annotations

import re
import subprocess
import sys

import pytest

from spend_app import provider_directory
from spend_app.native_desktop import DemoClient
from spend_app.native_onboarding import LOCAL_TOOLS, brand_for, build_onboarding_data
from spend_app.provider_directory import (
    DOCS,
    TOOLS,
    WINDOWS,
    directory,
    main,
    source_note,
    with_table,
)
from spend_app.providers import CONNECTION_SPECS, PROVIDERS, REGISTRY
from spend_app.quotas import BALANCE_SOURCES, OPENCODE_GO_WINDOWS, REQUIRED_LIMITS
from spend_app.setup_checks import CONSENT_SWITCHES, LANE_USAGE_SOURCES
from spend_app.setup_wizard import HARNESS_CATALOG
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.test_page_math import plain, run_page

BY_KEY = {tool.key: tool for tool in TOOLS}
USAGE_ONLY = [spec.key for spec in PROVIDERS if spec.has_ingest and "quota" not in spec.capabilities and spec.key != "zcode_local"]


def test_every_registered_source_and_setup_tool_has_a_row():
    covered = {source for tool in TOOLS for source in tool.sources}
    assert covered == {spec.key for spec in PROVIDERS}
    assert {row[0] for row in LOCAL_TOOLS} | set(HARNESS_CATALOG) <= covered
    assert len(BY_KEY) == len(TOOLS)
    for source, name, *_rest in LOCAL_TOOLS:
        assert any(tool.name == name and tool.sources[0] == source and tool.brand == brand_for(source) for tool in TOOLS)


def test_a_row_is_supported_only_when_the_registry_reads_something():
    for tool in TOOLS:
        assert tool.supported == any(REGISTRY.get(source).capabilities for source in tool.sources), tool.key
        assert bool(tool.prices) == tool.supported and bool(tool.note) == (not tool.supported), tool.key
    assert [tool.name for tool in TOOLS if not tool.supported] == ["Cursor", "xAI API", "Requesty"]


def test_experimental_matches_the_registry():
    for tool in TOOLS:
        if tool.supported and tool.key != "opencode-go":  # its reader is official, its limits are not documented
            assert tool.experimental == (REGISTRY.get(tool.sources[0]).stability == "experimental"), tool.key


def test_limits_are_the_ones_the_app_collects():
    collected = {lane: {key.split("-")[-1] for key, _label in rows} for lane, rows in REQUIRED_LIMITS.items() if lane not in BALANCE_SOURCES}
    collected["opencode-go"] = {key for key, _label in OPENCODE_GO_WINDOWS}
    collected["codex"].add("5h")  # stored only for a plan that has it
    shown = {}
    for tool in TOOLS:
        assert bool(tool.lane) == bool(tool.limits), tool.key
        if tool.lane:
            shown.setdefault(tool.lane, set()).update(tool.limits)
            assert set(tool.limits) == collected[tool.lane], tool.key
            if tool.key != "zcode":
                assert tool.sources[0] == LANE_USAGE_SOURCES[tool.lane], tool.key
                assert "quota" in REGISTRY.get(tool.sources[0]).capabilities, tool.key
    assert shown == collected
    assert set(WINDOWS) == set().union(*collected.values())


def test_balances_and_keys_match_the_connections():
    assert {tool.sources[0] for tool in TOOLS if tool.balance} == set(BALANCE_SOURCES)
    for tool in TOOLS:
        spec = CONNECTION_SPECS.get(tool.sources[0]) if tool.sources else None
        assert bool(re.match(r"An? .*key", tool.needs)) == bool(spec and spec.credential_env), tool.key


def test_limits_that_wait_for_a_switch_name_it():
    assert provider_directory.SWITCHES == {row["key"]: row["label"] for row in CONSENT_SWITCHES}
    lanes = {lane: row["key"] for row in CONSENT_SWITCHES for lane in row["lanes"]}
    for tool in TOOLS:
        assert tool.switch == ("traycer" if tool.key == "traycer" else lanes.get(tool.lane, "")), tool.key
        if tool.switch:
            assert provider_directory.SWITCHES[tool.switch] in tool.needs, tool.key


def test_a_tool_without_limits_says_so():
    for tool in TOOLS:
        if tool.supported and not tool.limits:
            assert tool.limits_text.startswith("No limits"), tool.key
            assert "limits" not in tool.summary.replace("No limits", ""), tool.key
    assert BY_KEY["opencode-go"].limits_text == "5-hour, weekly and monthly"
    assert BY_KEY["grok"].summary == "Usage · Weekly limit"
    assert BY_KEY["copilot"].summary == "Usage · No limits"
    assert BY_KEY["copilot"].platforms == "Windows and Linux"
    assert BY_KEY["muse"].platforms == BY_KEY["deepseek"].platforms == "Windows. On Linux, usage and API value only."


@pytest.mark.parametrize("source", USAGE_ONLY)
def test_a_usage_only_source_never_mentions_limits(source):
    assert "limit" not in source_note(source).lower()


def test_source_notes_for_the_other_sources():
    assert len(USAGE_ONLY) == 6
    for source in ("claude_local", "codex_local", "opencode_local", "grok_local", "antigravity_local", "muse_local"):
        assert source_note(source).startswith("The usual folder gives usage and limits.")
    assert "their own switch" in source_note("zcode_local")
    for source in BALANCE_SOURCES:
        assert "balance" in source_note(source) and "limit" not in source_note(source)


def test_setup_and_settings_carry_the_same_list(tmp_path):
    class Client:
        def request(self, path, body=None):
            return {}

    data = build_onboarding_data(Client(), which=lambda _name: None, env={}, home=tmp_path)
    demo = DesktopBridge(DemoClient(), demo=True)
    assert data["directory"] == demo.get_onboarding_data()["directory"] == demo.get_settings_data()["directory"] == directory()
    assert str(tmp_path) not in str(directory())


def test_the_docs_match(capsys):
    assert main(["--check"]) == 0, capsys.readouterr().out


def test_the_generator_replaces_only_its_own_block():
    old = f"before\n{provider_directory.START}\nold\n{provider_directory.END}\nafter\n"
    new = with_table(old, "new")
    assert new.startswith("before\n") and new.endswith("\nafter\n") and "\nnew\n" in new and "old" not in new
    assert with_table(new, "new") == new
    with pytest.raises(ValueError):
        with_table("no marks", "new")
    assert set(DOCS) == {"README.md", "docs/providers.md"}


def test_the_list_loads_nothing_else():
    code = "import sys, spend_app.provider_directory; print([m for m in sys.modules if m.startswith('spend_app.')])"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "['spend_app.provider_directory']"


SEARCH = """
return Object.fromEntries(fixture.queries.map(q => [q, [...directoryMatches(fixture.tools, q)]]));
"""


def test_search_finds_names_and_aliases(tmp_path):
    expected = {
        "": [tool.key for tool in TOOLS],
        "GLM": ["zai", "zcode"],
        "chatgpt": ["codex", "openai-admin"],
        "gemini": ["antigravity"],
        "  copilot  github ": ["copilot"],
        "requesty": ["requesty"],
        "northwind": [],
        "limits": [],
    }
    found = run_page(tmp_path, SEARCH, fixture={"tools": directory()["tools"], "queries": list(expected)})
    assert found == expected


def test_settings_shows_every_tool_and_counts_a_search(tmp_path):
    out = run_page(
        tmp_path,
        """
        state.settingsData = { directory: fixture };
        const out = { all: directoryCardHtml() };
        const group = keep => {
          const rows = fixture.tools.filter(keep).map(t => ({ dataset: { dirTool: t.key }, hidden: false }));
          return { rows, hidden: false, querySelectorAll: () => rows };
        };
        const groups = [group(t => t.supported), group(t => !t.supported)];
        document.getElementById("dirTools_settings").children = groups;
        const search = query => {
          findInDirectory("settings", query);
          return [groups.filter(g => !g.hidden).flatMap(g => g.rows).filter(r => !r.hidden).map(r => r.dataset.dirTool),
            document.getElementById("dirCount_settings").textContent];
        };
        out.glm = search("glm");
        out.none = search("northwind");
        out.cleared = search("")[1];
        findInDirectory("settings", 'glm"><b>');
        out.escaped = directoryCardHtml().includes('glm"><b>');
        out.setup = directoryHtml("setup", fixture).includes(" hidden");
        state.settingsData = {};
        out.older = directoryCardHtml();
        return out;
        """,
        fixture=directory(),
    )
    text = plain(out["all"].replace("<", " <"))
    assert out["all"].count("<details") == len(TOOLS)
    groups = {plain(name): plain(rows.replace("<", " <")) for name, rows in
              re.findall(r"<h4>(.*?)</h4>(.*?)</section>", out["all"], re.DOTALL)}
    assert list(groups) == ["Usage and limits", "Usage and balance", "Usage only", "Not supported"]
    assert "GitHub Copilot CLI" in groups["Usage only"] and "OpenRouter" in groups["Usage and balance"]
    assert "Weekly" not in groups["Usage only"] and "Claude Code" in groups["Usage and limits"]
    assert "Limits No limits Works on Windows and Linux" in text
    assert "Cursor" in groups["Not supported"]
    assert "macOS is not supported" in text
    assert out["glm"] == [["zai", "zcode"], f"2 of {len(TOOLS)} tools"]
    assert out["none"] == [[], "No matching tools. Try another name."]
    assert out["cleared"] == ""
    assert out["escaped"] is False
    assert out["setup"] is False  # each list keeps its own search
    assert out["older"] == ""


def test_setup_folds_the_list_under_the_other_tools(tmp_path):
    out = run_page(
        tmp_path,
        """
        const tools = [{ source: "codex_local", name: "Codex", detected: true }, { source: "qoder_local", name: "Qoder" }];
        state.onboarding.data = { tools, directory: fixture };
        const full = onboardingExtrasHtml(null);
        state.onboarding.data = { tools };
        return { full, older: onboardingExtrasHtml(null) };
        """,
        fixture=directory(),
    )
    assert "<span>Other tools it can read</span>" in out["full"]
    assert 'id="dirQuery_setup"' in out["full"] and 'data-ob-more="tools">' in out["full"]
    assert "Qoder. A tool shows up here by itself" in plain(out["older"]) and "dirQuery" not in out["older"]
