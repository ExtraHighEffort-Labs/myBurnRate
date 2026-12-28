"""Portable native usage application, with WebView2 / Tk and the existing collector."""
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
datas = [(str(ROOT / "pricing"), "pricing")]
datas += [(str(ROOT / "assets" / "icons" / name), ".") for name in ("32x32.png", "128x128.png")]
# The compiled HTML pages are at package root. Keep build inputs out of the installer.
datas += collect_data_files("spend_app", excludes=["ui/**/*"])
datas += collect_data_files("tzdata") + collect_data_files("certifi")
datas += copy_metadata("APScheduler") + copy_metadata("keyring")
stamp = ROOT / "packaging" / "build" / "BUILD_COMMIT"
if stamp.is_file():
    datas.append((str(stamp), "."))

binaries = [(str(ROOT / "packaging" / "build" / "renderer" / "release" / "burnrate_webview.dll"), ".")]
hiddenimports = (
    collect_submodules("spend_app")
    + collect_submodules("uvicorn")
    + collect_submodules("apscheduler")
    + collect_submodules("keyring.backends")
    + ["tkinter", "tkinter.ttk"]
)

a = Analysis(
    [str(ROOT / "packaging" / "burnrate_native.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # The frozen renderer uses WebView2 directly. Keep managed and build-time modules out.
    excludes=["webview", "clr", "pythonnet", "clr_loader", "PyInstaller", "pytest", "_pytest", "IPython", "unittest", "pydoc", "doctest", "idlelib", "turtledemo"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="BURNRATE",
    console=False,
    icon=str(ROOT / "assets" / "icons" / "icon.ico") if sys.platform == "win32" else None,
    upx=False,
)
COLLECT(exe, a.binaries, a.datas, name="BURNRATE", upx=False)
