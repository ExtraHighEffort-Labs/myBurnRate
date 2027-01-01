"""Exercise the installer and wheel update routes without touching a real installation."""

from __future__ import annotations

import hashlib
import json
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from spend_app import __version__, native_links
from spend_app import native_update as nu
from tests_spend import test_native_update as fixtures

PERSONAL = "ExtraHighEffort/myBurnRate"
LABS = "ExtraHighEffort-Labs/myBurnRate"
ROOT = Path(__file__).resolve().parents[1]


def release(folder, owner, version):
    """Use the release workflow's manifest builder and disposable signed fixtures."""
    folder.mkdir()
    for name in (nu.installer_name(version), nu.wheel_name(version)):
        payload = b"synthetic test package: " + name.encode()
        key, sig = fixtures.minisign(
            fixtures.KEY_SEED,
            payload,
            alg=b"ED",
            trusted=f"timestamp:1\tfile:{name}".encode(),
        )
        (folder / name).write_bytes(payload)
        (folder / (name + ".sig")).write_text(sig, encoding="utf-8")
    generate = runpy.run_path(str(ROOT / "packaging/make_latest_json.py"))[
        "build_native_feed"
    ]
    return key, generate(folder, tag="v" + version, repo=owner, require_wheel=True)


@pytest.mark.parametrize("wheel", [False, True], ids=["native", "managed"])
@pytest.mark.parametrize(
    ("owner", "current", "version"),
    [
        (PERSONAL, "0.6.40", "0.6.41"),
        (PERSONAL, "0.6.40", "0.6.42"),
        (PERSONAL, "0.6.41", "0.6.42"),
        (LABS, "0.6.41", "0.6.42"),
        (LABS, "0.6.42", "0.6.43"),
        (LABS, "0.6.43", "0.6.44"),
        (LABS, "0.6.44", "0.6.45"),
        (LABS, "0.6.45", "0.6.46"),
        (LABS, "0.6.45", "0.6.47"),
        (LABS, "0.6.47", "0.6.48"),
        (LABS, "0.6.48", "0.6.49"),
        (LABS, "0.6.49", "0.7.0"),
        (LABS, "0.7.0", "0.7.1"),
    ],
)
def test_verified_handoff(tmp_path, monkeypatch, wheel, owner, current, version):
    artifacts = tmp_path / "assets"
    key, manifest = release(artifacts, owner, version)
    name = nu.wheel_name(version) if wheel else nu.installer_name(version)
    base = f"https://github.com/{owner}/releases"
    feed_url = base + "/latest/download/native-latest.json"
    target = f"{base}/download/v{version}/{name}"
    assert manifest["platforms"][nu.PLATFORM_KEY]["url"].startswith(base + "/download/")
    assert manifest["wheel"]["url"].startswith(base + "/download/")
    versioned_feed = f"{base}/download/v{version}/native-latest.json"
    routes = {
        feed_url: lambda: fixtures.Resp(302, headers={"location": versioned_feed}),
        versioned_feed: lambda: fixtures.Resp(200, json.dumps(manifest).encode()),
        target: lambda: fixtures.Resp(302, headers={"location": fixtures.ASSET_HOST}),
        fixtures.ASSET_HOST: lambda: fixtures.Resp(
            200, (artifacts / name).read_bytes()
        ),
    }
    expected = [feed_url, versioned_feed]
    if owner == PERSONAL:
        routes[nu.FEED_URL] = lambda: fixtures.Resp(404)
        expected.insert(0, nu.FEED_URL)
    network = fixtures.Net(routes)
    launched = []

    def launch(path, args):
        if wheel:
            assert path.name == "powershell.exe"
            job = Path(args[-1]).parent
            request = json.loads((job / "request.json").read_text(encoding="utf-8"))
            assert request["wheel"] == name and request["version"] == version
            assert (job / name).read_bytes() == (artifacts / name).read_bytes()
            (job / "ready").touch()
        else:
            assert (
                path.name == name
                and path.read_bytes() == (artifacts / name).read_bytes()
            )
            assert args == ["/S", "/UPDATE"]
        launched.append(path)

    fx = fixtures.Fixture(
        tmp_path, network, key, frozen=not wheel, launcher=launch, current=current
    )
    if wheel:
        runtime = tmp_path / "native-python"
        runtime.mkdir()
        monkeypatch.setattr(fx.updater, "_managed_runtime", lambda: runtime)
        monkeypatch.setattr(
            "spend_app.config.default_database_path", lambda: tmp_path / "spend.db"
        )
    info = fx.updater.check()
    assert info["canInstall"] and info["pageUrl"] == f"{base}/tag/v{version}"
    assert native_links.is_allowed_external_url(info["pageUrl"])
    assert fx.updater.install()["ok"]
    assert len(launched) == 1
    assert network.calls == expected * 2 + [target, fixtures.ASSET_HOST]


@pytest.mark.parametrize("status", [200, 401, 403, 410, 429, 500, 503])
def test_only_an_absent_organization_feed_allows_retry(status):
    response = fixtures.Resp(status, b"invalid")
    net = fixtures.Net({nu.FEED_URL: response})
    result = nu.Updater(fetcher=net, env={}).check()
    assert not result["ok"] and response.closed
    assert net.calls == [nu.FEED_URL]


def test_no_retry_after_redirect_or_on_network_error():
    missing = fixtures.Resp(404)
    net = fixtures.Net(
        {
            nu.FEED_URL: fixtures.Resp(302, headers={"Location": fixtures.ASSET_HOST}),
            fixtures.ASSET_HOST: missing,
        }
    )
    assert not nu.Updater(fetcher=net, env={}).check()["ok"]
    assert missing.closed and net.calls == [nu.FEED_URL, fixtures.ASSET_HOST]

    def offline():
        raise TimeoutError

    net = fixtures.Net({nu.FEED_URL: offline})
    assert not nu.Updater(fetcher=net, env={}).check()["ok"]
    assert net.calls == [nu.FEED_URL]


def test_not_found_on_both_feeds_stops_after_two_requests():
    primary, bridge = fixtures.Resp(404), fixtures.Resp(404)
    net = fixtures.Net({nu.FEED_URL: primary, nu.BRIDGE_FEED_URL: bridge})
    assert not nu.Updater(fetcher=net, env={}).check()["ok"]
    assert net.calls == [nu.FEED_URL, nu.BRIDGE_FEED_URL]
    assert primary.closed and bridge.closed


@pytest.mark.parametrize("version", ["0.6.40", "0.6.41", "0.6.41rc1"])
def test_organization_cannot_downgrade_or_reinstall(tmp_path, version):
    key, manifest = release(tmp_path / "files", LABS, version)
    net = fixtures.Net(
        {nu.FEED_URL: lambda: fixtures.Resp(200, json.dumps(manifest).encode())}
    )
    fx = fixtures.Fixture(tmp_path, net, key, current="0.6.41")
    check = fx.updater.check()
    assert check["ok"] and not check["available"]
    assert check["pageUrl"] == f"https://github.com/{LABS}/releases/latest"
    assert not fx.updater.install()["ok"] and not fx.launched
    assert net.calls == [nu.FEED_URL, nu.FEED_URL]


@pytest.mark.parametrize(
    "problem", ["size", "hash", "signature", "missing", "redirect"]
)
def test_failed_organization_download_never_retries_on_personal_repo(tmp_path, problem):
    folder = tmp_path / "assets"
    key, manifest = release(folder, LABS, "0.6.42")
    entry = manifest["platforms"][nu.PLATFORM_KEY]
    content = (folder / nu.installer_name("0.6.42")).read_bytes()
    if problem == "size":
        entry["size"] += 1
    if problem == "hash":
        entry["sha256"] = "0" * 64
    if problem == "signature":
        entry["signature"] = manifest["wheel"]["signature"]
    status = {"missing": 404, "redirect": 302}.get(problem, 200)
    net = fixtures.Net(
        {
            nu.FEED_URL: fixtures.Resp(200, json.dumps(manifest).encode()),
            entry["url"]: fixtures.Resp(
                status, content, {"location": "https://example.com/x"}
            ),
        }
    )
    fx = fixtures.Fixture(tmp_path, net, key, current="0.6.41")
    assert not fx.updater.install()["ok"]
    assert not fx.launched and not fx.leftovers()
    assert net.calls == [nu.FEED_URL, entry["url"]]


@pytest.mark.parametrize(
    "bad",
    [
        "https://github.com/ExtraHighEffort-Labs/myBurnRateX/releases/download/v1/x",
        "https://github.com/ExtraHighEffort-Labs/other/releases/download/v1/x",
        "https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/%2e%2e/v1/x",
        "https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/../v1/x",
        "https://github.com.evil.example/ExtraHighEffort-Labs/myBurnRate/releases/download/v1/x",
        "https://user@github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v1/x",
        "http://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v1/x",
    ],
)
def test_organization_trust_is_path_and_host_scoped(bad):
    with pytest.raises(nu.FeedError):
        nu.validate_asset_url(bad)
    with pytest.raises(nu.UpdateError):
        nu.validate_redirect(bad)
    assert not native_links.is_allowed_external_url(bad)


def test_draft_gathers_only_release_files_with_native_sources_present(tmp_path):
    """Exercise the actual publish step with synthetic signed downloads."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["publish"]["steps"]
    destinations = {
        step["with"]["name"]: step["with"]["path"]
        for step in steps
        if step.get("uses", "").startswith("actions/download-artifact@")
    }
    assert set(destinations) == {"release-wheel", "native-windows"}
    checkout = tmp_path / "checkout"
    (checkout / "native/desktop/src").mkdir(parents=True)
    (checkout / "native/desktop/src/lib.rs").touch()
    for name in ("assets/icons/icon.ico", "scripts/install-native.ps1", "packaging/make_latest_json.py"):
        (checkout / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, checkout / name)

    version = __version__
    signed = tmp_path / "signed"
    release(signed, LABS, version)
    (signed / f"burnrate-{version}.tar.gz").write_bytes(b"synthetic source distribution")
    for asset in signed.iterdir():
        kind = "native-windows" if ".exe" in asset.name else "release-wheel"
        target = (checkout / destinations[kind]).resolve()
        assert target.is_relative_to(checkout)
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(asset, target / asset.name)

    gather = next(step["run"] for step in steps if step.get("name") == "Gather files")
    if os.name == "nt":
        git = shutil.which("git")
        bash = Path(git).parents[1] / "bin/bash.exe" if git else None
    else:
        bash = shutil.which("bash")
    if not bash or not Path(bash).is_file():
        pytest.skip("The release step requires Bash")
    env = dict(os.environ, TAG="v" + version, VERSION=version, GITHUB_REPOSITORY=LABS)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env["PATH"]
    subprocess.run([str(bash), "-eo", "pipefail", "-c", gather], cwd=checkout, env=env, check=True, timeout=30)
    folder = checkout / "release"
    wanted = {file.name for file in signed.iterdir()} | {
        "install-native.ps1", "icon.ico", "native-latest.json"
    }
    assert {file.name for file in folder.iterdir()} == wanted | {"SHA256SUMS"}
    sums = (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert len(sums) == len(wanted)
    hashes = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in wanted}
    # Git Bash marks binary input with "*". The Ubuntu release job uses a space.
    assert {
        name.removeprefix("*"): digest for digest, name in (line.split() for line in sums)
    } == hashes
    feed = json.loads((folder / "native-latest.json").read_text(encoding="utf-8"))
    assert feed["platforms"][nu.PLATFORM_KEY]["sha256"] == hashes[nu.installer_name(version)]
    assert feed["wheel"]["sha256"] == hashes[nu.wheel_name(version)]
