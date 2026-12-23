"""The frozen native app the installer ships (packaging/)."""

from __future__ import annotations

import base64
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import shlex
import sys
import tomllib
import types
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import pytest
import yaml

from spend_app import build, service

ROOT = Path(__file__).resolve().parents[1]


def _parse_dockerfile_copy_sources(dockerfile_text: str) -> tuple[list[tuple[int, str]], int]:
    """Return ``[(line_index, src), ...]`` for every ``COPY`` instruction and the first ``pip install`` line."""
    raw_lines = dockerfile_text.splitlines()
    logical: list[tuple[int, str]] = []
    idx = 0
    while idx < len(raw_lines):
        start_idx = idx
        buf = raw_lines[idx]
        while buf.rstrip().endswith("\\") and idx + 1 < len(raw_lines):
            buf = buf.rstrip()[:-1] + " " + raw_lines[idx + 1].lstrip()
            idx += 1
        logical.append((start_idx, buf.strip()))
        idx += 1

    copy_sources: list[tuple[int, str]] = []
    pip_install_line = -1
    for line_no, stmt in logical:
        if not stmt or stmt.startswith("#"):
            continue
        if pip_install_line == -1 and re.search(r"\bpip\s+install\b", stmt):
            pip_install_line = line_no
        upper = stmt.upper()
        if upper.startswith(("COPY ", "COPY\t")):
            rest = stmt[4:].strip()
            if rest.startswith("["):
                tokens = json.loads(rest)
            else:
                tokens = shlex.split(rest)
            args = [tok for tok in tokens if not tok.startswith("--")]
            assert len(args) >= 2, f"Malformed COPY instruction: {stmt!r}"
            for src in args[:-1]:
                clean = src.rstrip("/") or "."
                copy_sources.append((line_no, clean))
    assert pip_install_line != -1, "Dockerfile must run pip install"
    return copy_sources, pip_install_line


def _dockerignore_pattern_to_regex(pattern: str) -> re.Pattern[str]:
    pat = pattern.strip().lstrip("/").rstrip("/")
    parts = pat.split("/")
    regex_parts: list[str] = ["^"]
    for i, part in enumerate(parts):
        if part == "**":
            if i == len(parts) - 1:
                regex_parts.append(".*")
            else:
                regex_parts.append("(?:.+/)?")
            continue
        seg = ""
        for ch in part:
            if ch == "*":
                seg += "[^/]*"
            elif ch == "?":
                seg += "[^/]"
            else:
                seg += re.escape(ch)
        if i < len(parts) - 1:
            if parts[i + 1] == "**":
                regex_parts.append(seg + "(?:/|$)")
            else:
                regex_parts.append(seg + "/")
        else:
            regex_parts.append(seg + "(?:/.*)?$")
    return re.compile("".join(regex_parts))


def _dockerignore_admits(rel_posix: str, rules: list[str]) -> bool:
    """Evaluate ``.dockerignore`` rules (last matching rule wins, ``!`` un-ignores)."""
    rel = PurePosixPath(rel_posix).as_posix().lstrip("./")
    ignored = False
    for raw_rule in rules:
        line = raw_rule.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        pattern = line[1:].strip() if negated else line
        if not pattern:
            continue
        if _dockerignore_pattern_to_regex(pattern).match(rel):
            ignored = not negated
    return not ignored


def _load_hatch_build(monkeypatch: pytest.MonkeyPatch):
    try:
        import hatchling.builders.hooks.plugin.interface  # noqa: F401
    except ImportError:

        class _StubBuildHookInterface:
            def __init__(self, root, config, build_config, metadata, directory, target_name):
                self.root = root
                self.config = config
                self.build_config = build_config
                self.metadata = metadata
                self.directory = directory
                self.target_name = target_name

        hatchling_pkg = types.ModuleType("hatchling")
        builders_pkg = types.ModuleType("hatchling.builders")
        hooks_pkg = types.ModuleType("hatchling.builders.hooks")
        plugin_pkg = types.ModuleType("hatchling.builders.hooks.plugin")
        iface_mod = types.ModuleType("hatchling.builders.hooks.plugin.interface")
        iface_mod.BuildHookInterface = _StubBuildHookInterface
        for mod_name, mod in (
            ("hatchling", hatchling_pkg),
            ("hatchling.builders", builders_pkg),
            ("hatchling.builders.hooks", hooks_pkg),
            ("hatchling.builders.hooks.plugin", plugin_pkg),
            ("hatchling.builders.hooks.plugin.interface", iface_mod),
        ):
            monkeypatch.setitem(sys.modules, mod_name, mod)

    spec = importlib.util.spec_from_file_location("test_pkg_hatch_build", ROOT / "hatch_build.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_packaged_build_reads_its_recorded_commit(tmp_path: Path) -> None:
    assert build.commit_at(tmp_path) is None
    (tmp_path / "BUILD_COMMIT").write_text("0123456789abcdef0123\n", encoding="utf-8")
    assert build.commit_at(tmp_path) == "0123456789ab"


def test_another_data_root_gets_its_own_service_mutex(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("BURNRATE_DATA_ROOT", raising=False)
    assert service.mutex_name() == service.MUTEX_NAME
    monkeypatch.setenv("BURNRATE_DATA_ROOT", str(tmp_path))
    separate = service.mutex_name()
    assert separate.startswith(service.MUTEX_NAME + "-") and separate != service.MUTEX_NAME
    # The data root override moves the database, settings and logs together.
    assert service.data_root() == tmp_path
    from spend_app.config import default_app_dir, default_database_path

    assert default_app_dir() == tmp_path
    monkeypatch.delenv("SPEND_DATABASE_PATH", raising=False)
    monkeypatch.delenv("BURNRATE_DEV", raising=False)
    assert default_database_path() == tmp_path / "spend.db"


def test_the_spec_ships_what_the_service_reads() -> None:
    spec = (ROOT / "packaging" / "burnrate-native.spec").read_text(encoding="utf-8")
    for needed in (
        '"pricing"',
        'collect_data_files("tzdata")',
        'copy_metadata("APScheduler")',
        "console=False",
        "assets",
    ):
        assert needed in spec
    assert "spend_web" not in spec
    entry = (ROOT / "packaging" / "burnrate_native.py").read_text(encoding="utf-8")
    assert "multiprocessing.freeze_support()" in entry


def _licence_module(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "packaging"))
    import third_party_licenses

    return third_party_licenses


def _fake_dist(site: Path, name: str, files: dict[str, str]) -> None:
    info = f"{name}-1.0.dist-info"
    files = {**files, f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n"}
    for path, text in files.items():
        (site / path).parent.mkdir(parents=True, exist_ok=True)
        (site / path).write_text(text, encoding="utf-8")
    (site / info / "RECORD").write_text("".join(f"{path},,\n" for path in files), encoding="utf-8")


def test_the_licence_list_covers_every_bundled_file_or_stops_the_build(tmp_path, monkeypatch) -> None:
    licences = _licence_module(monkeypatch)
    site, base, work = tmp_path / "site", tmp_path / "python", tmp_path / "work"
    for folder in (site, base, work):
        folder.mkdir()
    (base / "os.py").write_text("", encoding="utf-8")
    (base / "libcrypto-3.dll").write_bytes(b"")
    _fake_dist(site, "good", {"good.py": "", "good-1.0.dist-info/licenses/LICENSE": "Copyright Good\n"})
    _fake_dist(site, "bare", {"bare.py": "", "bare_new.dll": ""})
    _fake_dist(site, "proxy_tools", {"proxy_tools.py": ""})
    _fake_dist(site, "pywebview", {"Microsoft.Web.WebView2.Core.dll": "", "pywebview-1.0.dist-info/LICENSE": "BSD\n"})
    _fake_dist(
        site,
        "pyinstaller",
        {
            "PyInstaller/loader/pyiboot01_bootstrap.py": "",
            "PyInstaller/compat.py": "",
            "pyinstaller-1.0.dist-info/licenses/COPYING.txt": "Bootloader Exception\n",
        },
    )
    (site / "stray.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(licences, "_python", lambda _base: [licences.Component("Python", texts=[("LICENSE.txt", "PSF\n")])])

    def collect(*paths: Path):
        rows = [(path.name, str(path), "PYMODULE") for path in paths]
        for name, value in (("PYZ-00.toc", ("x.pyz", rows)), ("PKG-00.toc", ("x.pkg", [])), ("COLLECT-00.toc", ([],))):
            (work / name).write_text(repr(value), encoding="utf-8")
        return licences.collect(work, site_dirs=[site], base=base, own=tmp_path / "repo")

    parts = collect(
        base / "os.py",
        base / "libcrypto-3.dll",
        site / "good.py",
        site / "proxy_tools.py",
        site / "Microsoft.Web.WebView2.Core.dll",
        site / "PyInstaller/loader/pyiboot01_bootstrap.py",
    )
    text = licences.render(parts, "1.2.3")
    assert [part.name for part in parts] == [
        "Python", "Microsoft Edge WebView2 SDK", "good", "proxy_tools", "pyinstaller",
    ]
    for expected in ("myBurnRate 1.2.3", "Copyright Good", "Armin Ronacher", "Microsoft Corporation", "Bootloader Exception"):
        assert expected in text
    assert "the GPL does not apply to myBurnRate" in text
    # The bootloader is in every build, even when no PyInstaller module is listed.
    assert "pyinstaller" in [part.name for part in collect(base / "os.py")]

    for path, reason in (
        (site / "bare.py", "bare 1.0 is in the bundle but has no licence text"),
        (site / "bare_new.dll", "bare_new.dll"),
        (site / "stray.py", "stray.py"),
        (tmp_path / "elsewhere" / "tool.py", "tool.py"),
        (site / "PyInstaller/compat.py", "is GPL and must not ship"),
    ):
        with pytest.raises(licences.LicenseError, match=re.escape(reason)):
            collect(path)


def test_every_package_of_the_native_build_has_a_licence_text(monkeypatch) -> None:
    """Finds a new dependency without a licence here, not in the release build."""
    licences = _licence_module(monkeypatch)
    names = re.findall(r"^([A-Za-z0-9._-]+)==", (ROOT / "requirements-build.txt").read_text(encoding="utf-8"), re.M)
    assert "fastapi" in names and "pywebview" in names
    checked = 0
    for name in names:
        try:
            dist = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            continue  # another platform's dependency, or a smaller test environment
        assert all(text.strip() for _name, text in licences._package(dist).texts), name
        checked += 1
    assert checked > 20

    folder = ROOT / "packaging" / "licenses"
    assert {path.name for path in folder.iterdir()} == set(licences.UPSTREAM)
    for file, words in {
        "cpython-license.rst": "Stefan Krah",
        "expat-copying.txt": "Expat maintainers",
        "libffi-license.txt": "Red Hat",
        "libtommath-license.txt": "public domain",
        "openssl-license.txt": "Apache License",
        "sqlite-license.md": "Public Domain",
        "webview2-sdk-license.txt": "Microsoft Corporation",
        "xz-copying.txt": "liblzma is in the public domain",
        "zlib-license.txt": "Mark Adler",
    }.items():
        assert words in licences._upstream(file)[1], file


def test_package_metadata_names_the_licence_and_where_to_get_help() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == "burnrate"  # the updater checks the wheel's file name
    assert project["license"] == "Apache-2.0"
    # PyPI refuses a licence classifier next to an SPDX licence.
    assert not [row for row in project["classifiers"] if row.startswith("License ::")]
    assert "spend_app/fonts/OFL.txt" in project["license-files"]
    for file in project["license-files"]:
        assert (ROOT / file).is_file(), file
    assert {"Homepage", "Documentation", "Repository", "Issues", "Changelog"} <= set(project["urls"])


def test_the_fonts_carry_their_licence() -> None:
    fonts = ROOT / "spend_app" / "fonts"
    licence = (fonts / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007" in licence
    assert "OTHER DEALINGS IN THE FONT SOFTWARE." in licence
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert len(list(fonts.glob("*.woff2"))) == 3
    for project in ("The Inter Project Authors", "The JetBrains Mono Project Authors", "The Manrope Project Authors"):
        assert project in licence and project in notice


def test_b1_docker_context_copy_sources_admitted_and_omit_spend_web() -> None:
    dockerfile_text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    dockerignore_text = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    rules = dockerignore_text.splitlines()

    assert "spend_web" not in dockerfile_text
    assert "spend_web" not in dockerignore_text

    copy_sources, pip_install_line = _parse_dockerfile_copy_sources(dockerfile_text)
    assert copy_sources, "Dockerfile must contain COPY instructions"

    copied_paths = {src for _, src in copy_sources}
    for required in ("hatch_build.py", "packaging/build_config.py"):
        assert required in copied_paths, f"{required} missing from Dockerfile COPY"
        assert _dockerignore_admits(required, rules), (
            f".dockerignore must admit {required}"
        )

    for line_no, src in copy_sources:
        if src == "requirements-runtime.txt":
            # The runtime export belongs to the final stage, after the build
            # stage creates the wheel and before its own dependencies install.
            assert dockerfile_text.splitlines()[line_no].startswith("COPY requirements-runtime.txt")
            assert dockerfile_text.index("COPY requirements-runtime.txt") < dockerfile_text.index("-r requirements-runtime.txt")
            continue
        assert line_no < pip_install_line, (
            f"COPY {src} (line {line_no + 1}) must appear before pip install (line {pip_install_line + 1})"
        )
        target = ROOT / src
        assert target.exists(), f"Dockerfile COPY source does not exist in repo: {src}"
        if target.is_file():
            assert _dockerignore_admits(src, rules), (
                f".dockerignore must admit copied file {src}"
            )
        else:
            files = [
                p
                for p in target.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"
            ]
            assert files, f"Copied directory {src} has no non-cache files"
            for child in files:
                rel = child.relative_to(ROOT).as_posix()
                assert _dockerignore_admits(rel, rules), (
                    f".dockerignore must admit {rel} inside copied directory {src}"
                )

    # Sanity check: .dockerignore still blocks unrelated files and caches
    assert not _dockerignore_admits("spend_app/__pycache__/api.cpython-312.pyc", rules)
    assert not _dockerignore_admits("tests_spend/test_packaging.py", rules)
    assert not _dockerignore_admits("packaging/burnrate-native.spec", rules)


def test_b1_hatch_build_hook_imports_packaging_build_config_and_validates_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hatch_build = _load_hatch_build(monkeypatch)
    assert hasattr(hatch_build, "CustomBuildHook")

    monkeypatch.setenv("BURNRATE_BUILTIN_HUB_URL", "https://hub.example.com:8449")
    hook = hatch_build.CustomBuildHook(
        str(ROOT), {}, {}, None, str(tmp_path / "dist"), "wheel"
    )
    build_data: dict = {}
    try:
        hook.initialize("standard", build_data)
        force_include = build_data["force_include"]
        assert len(force_include) == 1
        src_path, dest_path = next(iter(force_include.items()))
        assert dest_path == "spend_app/_build_config.py"
        generated = Path(src_path).read_text(encoding="utf-8")
        assert "https://hub.example.com:8449" in generated
    finally:
        hook.finalize("standard", build_data, "")

    monkeypatch.setenv("BURNRATE_BUILTIN_HUB_URL", "http://insecure.example.com")
    bad_hook = hatch_build.CustomBuildHook(
        str(ROOT), {}, {}, None, str(tmp_path / "dist"), "wheel"
    )
    with pytest.raises(ValueError, match="https://"):
        bad_hook.initialize("standard", {})


def test_b2_hub_image_workflow_candidate_and_tag_promotion() -> None:
    wf_path = ROOT / ".github" / "workflows" / "hub-image.yml"
    data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)

    triggers = data["on"]
    assert triggers["push"]["tags"] == ["v*"]

    version_input = triggers["workflow_dispatch"]["inputs"]["version"]
    assert version_input["required"] is True
    assert version_input["type"] == "string"
    assert "spend_app.__version__" in version_input["description"]

    steps = data["jobs"]["image"]["steps"]
    by_id = {step["id"]: step for step in steps if "id" in step}

    release_step = by_id["release_ref"]
    assert "${{ inputs.version }}" in release_step["env"]["INPUT_VERSION"]
    release_run = release_step["run"]
    assert 'Path("spend_app/__init__.py")' in release_run
    assert "ver != app_version" in release_run
    assert "-rc." in release_run
    assert "candidate_tag=" in release_run
    assert "pinned_digest=" in release_run

    meta_step = by_id["meta"]
    assert meta_step["if"] == "github.event_name == 'workflow_dispatch'"
    assert "steps.release_ref.outputs.candidate_tag" in meta_step["with"]["tags"]

    push_step = by_id["push"]
    assert push_step["if"] == "github.event_name == 'workflow_dispatch'"
    assert push_step["with"]["push"] is True

    print_step = next(
        step for step in steps if step.get("name") == "Print candidate digest"
    )
    assert print_step["if"] == "github.event_name == 'workflow_dispatch'"
    assert "steps.release_ref.outputs.candidate_tag" in print_step["run"]
    assert "steps.push.outputs.digest" in print_step["run"]

    retag_step = by_id["retag"]
    assert retag_step["if"] == "github.event_name == 'push'"
    retag_run = retag_step["run"]
    assert 'docker buildx imagetools inspect "${IMAGE}:${CANDIDATE_TAG}"' in retag_run
    assert "docker buildx imagetools create" in retag_run
    assert '--tag "${IMAGE}:${VERSION}"' in retag_run
    assert '--tag "${IMAGE}:latest"' in retag_run
    assert '"${IMAGE}@${PINNED_DIGEST}"' in retag_run
    assert 'docker buildx imagetools inspect "${IMAGE}:${VERSION}"' in retag_run

    attest_step = next(
        step
        for step in steps
        if str(step.get("uses", "")).startswith("actions/attest-build-provenance@")
    )
    assert "steps.resolve_digest.outputs.digest" in attest_step["with"]["subject-digest"]


def test_the_update_feed_points_each_platform_at_its_signed_bundle(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("make_latest_json", ROOT / "packaging" / "make_latest_json.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    name = "myBurnRate_0.5.0_x64-setup.exe"
    installer = tmp_path / name
    installer.write_bytes(b"bundle")
    sig_text = base64.b64encode(
        (
            "untrusted comment: signature from tauri secret key\n"
            "RUR0\n"
            f"trusted comment: timestamp:1\tfile:{name}\n"
            "AAAA\n"
        ).encode()
    ).decode("ascii")
    (tmp_path / (name + ".sig")).write_text(sig_text + "\n", encoding="utf-8")

    feed = module.build_native_feed(tmp_path, tag="v0.5.0", repo="owner/repo", now=datetime(2026, 11, 1, tzinfo=UTC))
    assert feed["version"] == "0.5.0" and feed["pub_date"] == "2026-11-01T00:00:00Z"
    assert set(feed["platforms"]) == {"windows-x86_64"}
    windows = feed["platforms"]["windows-x86_64"]
    assert windows["url"] == f"https://github.com/owner/repo/releases/download/v0.5.0/{name}"
    assert windows["signature"] == sig_text
    assert windows["sha256"] == hashlib.sha256(b"bundle").hexdigest()
    assert windows["size"] == len(b"bundle")

    argv = sys.argv
    sys.argv = ["make_latest_json", "--native", "--tag", "v0.5.0", "--repo", "owner/repo", "--dir", str(tmp_path)]
    try:
        assert module.main() == 0
    finally:
        sys.argv = argv
    written = json.loads((tmp_path / "native-latest.json").read_text(encoding="utf-8"))
    assert written["version"] == "0.5.0"
    assert written["platforms"]["windows-x86_64"] == windows

    (tmp_path / (name + ".sig")).unlink()
    with pytest.raises(SystemExit, match="no update signature"):
        module.build_native_feed(tmp_path, tag="v0.5.0", repo="owner/repo")


def test_the_installed_program_accepts_the_uninstallers_wipe_command(monkeypatch) -> None:
    """The uninstaller removes saved keys with `BURNRATE.exe wipe`; it used to become `burnrate desktop wipe`, an error."""
    import runpy

    seen = []
    monkeypatch.setattr("spend_app.cli.main", lambda: seen.append(sys.argv[1:]) or 0)
    entry = runpy.run_path(str(ROOT / "packaging" / "burnrate_native.py"))["main"]
    installer = (ROOT / "packaging" / "burnrate-native.nsi").read_text(encoding="utf-8")
    (command,) = re.findall(r"""nsExec::Exec '"\$INSTDIR\\\$\{EXE_NAME\}" ([^']+)'""", installer)
    for arguments in (command.split(), ["--demo"], []):
        monkeypatch.setattr(sys, "argv", ["BURNRATE.exe", *arguments])
        assert entry() == 0
    assert seen == [["wipe", "--credentials", "--yes"], ["desktop", "--demo"], ["desktop"]]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")
def test_notifications_carry_the_apps_name_and_logo(monkeypatch, tmp_path) -> None:
    import winreg

    from spend_app import notify

    installer = (ROOT / "packaging" / "burnrate-native.nsi").read_text(encoding="utf-8")
    (key,) = re.findall(r'!define TOAST_KEY "([^"]+)"', installer)
    assert key == "Software\\Classes\\AppUserModelId\\" + notify.APP_ID
    assert installer.count('WriteRegStr HKCU "${TOAST_KEY}"') == 2 and 'DeleteRegKey HKCU "${TOAST_KEY}"' in installer
    icon = re.search(r'"IconUri" "\$INSTDIR\\_internal\\([^"]+)"', installer)[1]
    for picture in (icon, "128x128.png"):
        assert f'"{picture}"' in (ROOT / "packaging" / "burnrate-native.spec").read_text(encoding="utf-8")
        assert (ROOT / "pyproject.toml").read_text(encoding="utf-8").count(f'"assets/icons/{picture}" = ') == 2

    # The Python package has no installer, so the app registers itself. An installed app's values stay.
    monkeypatch.setattr(notify, "APP_ID", f"ExtraHighEffort.myBurnRate.Test.{os.getpid()}")
    path = rf"Software\Classes\AppUserModelId\{notify.APP_ID}"

    def saved(name):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as opened:
            return winreg.QueryValueEx(opened, name)[0]

    installed = tmp_path / "installed.png"
    installed.write_bytes(b"")
    try:
        assert notify._register()
        assert saved("DisplayName") == "myBurnRate" and Path(saved("IconUri")) == ROOT / "assets" / "icons" / icon
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as opened:
            winreg.SetValueEx(opened, "IconUri", 0, winreg.REG_SZ, str(installed))
        assert notify._register() and Path(saved("IconUri")) == installed
        installed.unlink()  # an app that has moved
        assert notify._register() and Path(saved("IconUri")) == ROOT / "assets" / "icons" / icon
    finally:
        removed = notify.unregister()
    assert removed and not notify.unregister()  # ``burnrate wipe --data`` leaves nothing behind
    scripts = (ROOT / "scripts" / "BurnrateRuntime.ps1").read_text(encoding="utf-8")
    assert f"'HKCU:\\{key}'" in scripts
