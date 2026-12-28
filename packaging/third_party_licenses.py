"""Write THIRD_PARTY_LICENSES.txt for the software PyInstaller put in the native bundle.

build_native.py runs this after PyInstaller. The list comes from PyInstaller's own record of the
files it bundled, and the texts from each installed package. A few projects ship no text with
their binaries; their official texts are in packaging/licenses/ (see UPSTREAM). A bundled file
that nobody here can account for, or a package without a text, stops the build.
"""

from __future__ import annotations

import ast
import importlib.metadata
import json
import re
import sys
import sysconfig
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM_DIR = ROOT / "packaging" / "licenses"
OUTPUT_NAME = "THIRD_PARTY_LICENSES.txt"

# Unchanged copies of the official files. Fetch them again when the version changes.
UPSTREAM = {
    "cpython-license.rst": "https://github.com/python/cpython/blob/v3.12.10/Doc/license.rst",
    "expat-copying.txt": "https://github.com/libexpat/libexpat/blob/R_2_7_1/expat/COPYING",
    "libffi-license.txt": "https://github.com/libffi/libffi/blob/v3.4.4/LICENSE",
    "libtommath-license.txt": "https://github.com/tcltk/tcl/blob/core-8-6-15/libtommath/LICENSE",
    "openssl-license.txt": "https://github.com/openssl/openssl/blob/openssl-3.0.16/LICENSE.txt",
    "proxy-tools-license.txt": "https://github.com/jtushman/proxy_tools/blob/master/LICENSE.txt",
    "sqlite-license.md": "https://github.com/sqlite/sqlite/blob/version-3.49.1/LICENSE.md",
    "webview2-sdk-license.txt": "https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49",
    "webview2-sdk-notice.txt": "https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3856.49",
    "xz-copying.txt": "https://github.com/python/cpython-source-deps/blob/xz-5.2.5/COPYING",
    "zlib-license.txt": "https://github.com/madler/zlib/blob/v1.3.1/LICENSE",
}
# Packages that install without a licence file: the official text and its SPDX name.
PACKAGE_TEXTS = {"proxy-tools": ("proxy-tools-license.txt", "BSD-2-Clause")}

WEBVIEW2 = "Microsoft Edge WebView2 SDK"
RENDERER = "myBurnRate WebView2 adapter"
# Every DLL in the bundle must be named here. None: the package that ships it covers it.
NATIVE_LIBRARIES = (
    (r"burnrate_webview\.dll", RENDERER),
    (r"python3\d*\.dll", "Python"),
    # Microsoft Distributable Code. Its terms are part of Python's LICENSE.txt.
    (r"(vcruntime140(_1)?|msvcp140(_\w+)?|ucrtbase|api-ms-win-[\w-]+)\.dll", "Python"),
    (r"lib(crypto|ssl)-3(-x64)?\.dll", "OpenSSL"),
    (r"libffi-\d+\.dll", "libffi"),
    (r"zlib1\.dll", "zlib"),
    (r"sqlite3\.dll", "SQLite"),
    (r"(tcl|tk)86t?\.dll", "Tcl/Tk"),
    (r"(microsoft\.web\.webview2\.\w+|webview2loader)\.dll", WEBVIEW2),
    (r"(clrloader|python\.runtime|webbrowserinterop\.x(64|86))\.dll", None),
)
# PyInstaller's licence allows these parts in a program under any licence. The rest is GPL only.
PYINSTALLER_RUNTIME = ("bootloader/", "loader/", "hooks/rthooks/", "fake-modules/", "rthooks/")
PYINSTALLER_NOTE = """\
BURNRATE.exe starts with PyInstaller's bootloader. PyInstaller is under the GNU General Public
License, version 2 or later, with an exception for the bootloader and its related files: they
may be combined with other programs, and those combinations may be distributed without any
restriction coming from their use. PyInstaller's start-up hooks and helper modules are under
the Apache License, Version 2.0. So the GPL does not apply to myBurnRate. No other part of
PyInstaller is included. The full terms, with the "Bootloader Exception", follow."""


class LicenseError(RuntimeError):
    """The bundle contains something without a known licence text."""


@dataclass
class Component:
    name: str
    version: str = ""
    licence: str = ""
    source: str = ""
    note: str = ""
    texts: list[tuple[str, str]] = field(default_factory=list)


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _upstream(name: str) -> tuple[str, str]:
    text = (UPSTREAM_DIR / name).read_text(encoding="utf-8")
    if not text.strip():
        raise LicenseError(f"packaging/licenses/{name} is empty")
    return UPSTREAM[name], text


def bundled_files(work: Path) -> set[Path]:
    """The source of every file PyInstaller bundled, from the tables it leaves in its work folder."""
    found: set[Path] = set()
    for name in ("PYZ-00.toc", "PKG-00.toc", "COLLECT-00.toc"):
        try:
            tables = ast.literal_eval((work / name).read_text(encoding="utf-8"))
        except (OSError, ValueError, SyntaxError) as exc:
            raise LicenseError(f"cannot read PyInstaller's {name}: {exc}") from exc
        for table in tables:
            for row in table if isinstance(table, list) else ():
                if isinstance(row, tuple) and len(row) == 3 and row[1] not in ("", "-", None):
                    found.add(Path(row[1]).resolve())
    if not found:
        raise LicenseError("PyInstaller's tables list no files")
    return found


def package_texts(dist: importlib.metadata.Distribution) -> list[tuple[str, str]]:
    texts = []
    for entry in dist.files or ():
        if (
            entry.parts[0].endswith((".dist-info", ".egg-info"))
            and len(entry.parts) > 1
            and re.match(r"(licen[cs]e|copying|copyright|notice|authors)", entry.name, re.I)
        ):
            text = Path(dist.locate_file(entry)).read_text(encoding="utf-8", errors="replace")
            if text.strip():
                texts.append((entry.name, text))
    return texts


# Listed without a licence by cryptography's Linux package. The text is in the OpenSSL entry.
COMPILED_IN = {"openssl": "Apache-2.0"}


def _compiled_in(dist: importlib.metadata.Distribution) -> str:
    """Libraries compiled into the package, from the bill of materials it ships (Rust packages)."""
    lines = []
    for entry in dist.files or ():
        if len(entry.parts) < 3 or entry.parts[1] != "sboms" or entry.suffix != ".json":
            continue
        for item in json.loads(Path(dist.locate_file(entry)).read_text(encoding="utf-8")).get("components", ()):
            licences = [
                row.get("expression") or row.get("license", {}).get("id") or row.get("license", {}).get("name", "")
                for row in item.get("licenses", ())
            ]
            if not any(licences) and item["name"] in COMPILED_IN:
                licences = [COMPILED_IN[item["name"]]]
            if not any(licences):
                raise LicenseError(f"{item['name']} inside {dist.metadata['Name']} names no licence")
            links = [ref["url"] for ref in item.get("externalReferences", ()) if ref.get("type") == "vcs"]
            lines.append(
                "  "
                + " | ".join(
                    filter(None, (f"{item['name']} {item.get('version', '')}", ", ".join(licences), item.get("author", ""), *links[:1]))
                )
            )
    if not lines:
        return ""
    return "Compiled into this package, as listed by its authors:\n\n" + "\n".join(sorted(lines))


def _package(dist: importlib.metadata.Distribution) -> Component:
    name, version = dist.metadata["Name"], dist.version
    texts, licence = package_texts(dist), dist.metadata.get("License-Expression") or ""
    if not texts and _normal(name) in PACKAGE_TEXTS:
        text, licence = PACKAGE_TEXTS[_normal(name)]
        texts = [_upstream(text)]
    if not texts:
        raise LicenseError(
            f"{name} {version} is in the bundle but has no licence text. Add its official text to "
            "packaging/licenses/ and name it in packaging/third_party_licenses.py"
        )
    if not licence:
        found = [row.rsplit(" :: ", 1)[-1] for row in dist.metadata.get_all("Classifier") or () if row.startswith("License ::")]
        licence = ", ".join(found) or (dist.metadata.get("License") or "").strip().split("\n")[0]
    return Component(
        name, version, licence, f"https://pypi.org/project/{name}/{version}/", _compiled_in(dist), texts
    )


def _python(base: Path) -> list[Component]:
    """Python and the libraries that are part of every Windows build of it."""
    import _tkinter
    import pyexpat
    import sqlite3
    import ssl
    import zlib

    own = next((base / name for name in ("LICENSE.txt", "LICENSE") if (base / name).is_file()), None)
    if own is None:
        raise LicenseError(f"Python's LICENSE.txt is missing from {base}")
    licence = own.read_text(encoding="utf-8", errors="replace")
    for required in ("PYTHON SOFTWARE FOUNDATION LICENSE", "bzip2", "Microsoft Distributable Code", "Regents of the University"):
        if required not in licence:
            raise LicenseError(f"{own} does not cover {required!r}")
    source, listed = _upstream("cpython-license.rst")
    listed = listed[listed.index("Licenses and Acknowledgements for Incorporated Software"):]
    python_text = [("LICENSE.txt", licence), (source, listed)]
    return [
        Component("Python", sys.version.split()[0], "PSF-2.0", "https://www.python.org/", "Also covers bzip2, libmpdec and the Microsoft Visual C++ runtime files.", python_text),
        Component("OpenSSL", ssl.OPENSSL_VERSION.split()[1], "Apache-2.0", "https://openssl-library.org/", "", [_upstream("openssl-license.txt")]),
        Component("libffi", "", "MIT", "https://sourceware.org/libffi/", "", [_upstream("libffi-license.txt")]),
        Component("zlib", zlib.ZLIB_RUNTIME_VERSION, "Zlib", "https://zlib.net/", "", [_upstream("zlib-license.txt")]),
        Component("Expat", pyexpat.EXPAT_VERSION.removeprefix("expat_"), "MIT", "https://libexpat.github.io/", "", [_upstream("expat-copying.txt")]),
        Component("liblzma (XZ Utils)", "", "public domain", "https://tukaani.org/xz/", "", [_upstream("xz-copying.txt")]),
        Component("SQLite", sqlite3.sqlite_version, "public domain", "https://sqlite.org/", "", [_upstream("sqlite-license.md")]),
        Component("Tcl/Tk", _tkinter.TK_VERSION, "TCL", "https://www.tcl-lang.org/", "Tcl includes LibTomMath.", [_tcl_text(licence), _upstream("libtommath-license.txt")]),
    ]


def _tcl_text(licence: str) -> tuple[str, str]:
    start = licence.index("This software is copyrighted by the Regents of the University")
    return "LICENSE.txt (from Python)", licence[start:]


def collect(work: Path, *, site_dirs: list[Path] | None = None, base: Path | None = None, own: Path = ROOT) -> list[Component]:
    """What the bundle in ``work`` contains. Raises LicenseError for anything unaccounted for."""
    if site_dirs is None:
        site_dirs = list({Path(sysconfig.get_path(name)).resolve() for name in ("purelib", "platlib")})
        # setuptools carries copies of other packages, each with its own licence.
        site_dirs += [path for path in (site / "setuptools" / "_vendor" for site in site_dirs) if path.is_dir()]
    site_dirs = [path.resolve() for path in site_dirs]
    base, own = Path(base or sys.base_prefix).resolve(), own.resolve()
    owners = {}
    for dist in importlib.metadata.distributions(path=[str(path) for path in site_dirs]):
        for entry in dist.files or ():
            owners[Path(dist.locate_file(entry)).resolve()] = dist

    parts = {part.name: part for part in _python(base)}
    packages: dict[tuple[str, str], importlib.metadata.Distribution] = {}
    unknown = []
    for path in sorted(bundled_files(work)):
        dist = owners.get(path)
        if path.suffix.lower() == ".dll":
            library = next((part for pattern, part in NATIVE_LIBRARIES if re.fullmatch(pattern, path.name, re.I)), "")
            if library == RENDERER:
                notices = own / "native" / "desktop" / "NOTICE"
                if not notices.is_file() or not notices.read_text(encoding="utf-8").strip():
                    raise LicenseError("Native renderer notices are missing")
                parts[library] = Component(
                    library, "", "Apache-2.0 and included third-party notices",
                    "https://github.com/ExtraHighEffort-Labs/myBurnRate", "",
                    [("native/desktop/NOTICE", notices.read_text(encoding="utf-8"))],
                )
                library = WEBVIEW2  # The Microsoft loader is statically linked.
            if library == WEBVIEW2:
                parts[library] = Component(
                    library, "", "BSD-3-Clause", "https://www.nuget.org/packages/Microsoft.Web.WebView2",
                    "", [_upstream("webview2-sdk-license.txt"), _upstream("webview2-sdk-notice.txt")],
                )
            elif library == "":
                unknown.append(path)
            if library is not None:
                continue
        if dist is None:
            in_site = any(path.is_relative_to(site) for site in site_dirs)
            if in_site or not (path.is_relative_to(base) or path.is_relative_to(own)):
                unknown.append(path)
            continue
        name = _normal(dist.metadata["Name"])
        if name in ("pyinstaller", "pyinstaller-hooks-contrib"):
            inside = path.relative_to(Path(dist.locate_file("")).resolve()).as_posix().split("/", 1)[-1]
            if not inside.startswith(PYINSTALLER_RUNTIME):
                raise LicenseError(
                    f"PyInstaller's {inside} is GPL and must not ship: add its module to excludes "
                    "in packaging/burnrate-native.spec"
                )
        packages[name, dist.version] = dist
    if unknown:
        raise LicenseError("no licence is known for bundled files: " + ", ".join(sorted(str(path) for path in unknown)[:10]))

    # The bootloader is in every build, whether or not a hook was needed.
    bootloader = next(
        (dist for dist in importlib.metadata.distributions(path=[str(path) for path in site_dirs]) if _normal(dist.metadata["Name"]) == "pyinstaller"),
        None,
    )
    if bootloader is None:
        raise LicenseError("PyInstaller's own licence is missing")
    packages["pyinstaller", bootloader.version] = bootloader
    listed = [_package(dist) for _key, dist in sorted(packages.items(), key=lambda item: item[0])]
    for part in listed:
        if _normal(part.name) == "pyinstaller":
            part.licence, part.note = "GPL-2.0-or-later WITH Bootloader-exception, Apache-2.0", PYINSTALLER_NOTE
            if not any("Bootloader Exception" in text for _name, text in part.texts):
                raise LicenseError("PyInstaller's licence no longer contains the bootloader exception")
    return [*parts.values(), *listed]


def render(parts: list[Component], version: str) -> str:
    rule, thin = "=" * 80, "-" * 80
    lines = [
        f"Third-party software in myBurnRate {version}",
        rule,
        "",
        "The Windows installer and the portable zip include the software below. Each part keeps its",
        "own license. myBurnRate itself is under the Apache License, Version 2.0; see LICENSE.",
        "Fonts, provider logos and adapted code are covered in NOTICE.",
        "",
        *(" - ".join(filter(None, (f"{part.name} {part.version}".strip(), part.licence))) for part in parts),
        "",
    ]
    for part in parts:
        lines += ["", rule, f"{part.name} {part.version}".strip(), part.source, rule, ""]
        if part.note:
            lines += [part.note, ""]
        for name, text in part.texts:
            lines += [thin, name, thin, "", *(line.rstrip() for line in text.strip("\r\n").splitlines()), ""]
    return "\n".join(lines)


def write(work: Path, output: Path, version: str) -> list[Component]:
    parts = collect(work)
    output.write_text(render(parts, version), encoding="utf-8", newline="\n")
    return parts
