"""Owner-modal Windows file pickers. Called only on the window's UI thread."""

from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w

from spend_app.win32_webview import FileDialog, bind


def choose(hwnd, kind, filename="", file_types=()):
    if kind is FileDialog.FOLDER:
        return _folder(hwnd)
    if kind not in (FileDialog.OPEN, FileDialog.SAVE):
        raise ValueError("Unsupported file dialog")
    dialog = c.WinDLL("comdlg32")
    save = kind is FileDialog.SAVE
    run = bind(
        dialog.GetSaveFileNameW if save else dialog.GetOpenFileNameW,
        w.BOOL,
        c.POINTER(_OpenFile),
    )
    path = c.create_unicode_buffer(filename, 32768)
    label = file_types[0] if file_types else "All files (*.*)"
    mask = label.rpartition("(")[2].removesuffix(")")
    extension = mask.removeprefix("*.") if save and mask in ("*.csv", "*.zip") else None
    choices = c.create_unicode_buffer(f"{label}\0{mask}\0\0")
    options = _OpenFile(
        size=c.sizeof(_OpenFile),
        owner=hwnd,
        file=c.cast(path, w.LPWSTR),
        filters=c.cast(choices, w.LPCWSTR),
        index=1,
        maximum=len(path),
        extension=extension,
        # Explorer dialog, no cwd changes or recent-items entry, require a real
        # directory, and confirm overwrite or require an existing source.
        flags=0x02080808 | (0x2 if save else 0x1000),
    )
    if not run(c.byref(options)):
        return None
    return [path.value]


class _OpenFile(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("owner", w.HWND),
        ("instance", w.HINSTANCE),
        ("filters", w.LPCWSTR),
        ("custom", w.LPWSTR),
        ("custom_length", w.DWORD),
        ("index", w.DWORD),
        ("file", w.LPWSTR),
        ("maximum", w.DWORD),
        ("file_title", w.LPWSTR),
        ("title_length", w.DWORD),
        ("directory", w.LPCWSTR),
        ("title", w.LPCWSTR),
        ("flags", w.DWORD),
        ("offset", w.WORD),
        ("ext_offset", w.WORD),
        ("extension", w.LPCWSTR),
        ("data", w.LPARAM),
        ("hook", c.c_void_p),
        ("template", w.LPCWSTR),
        ("reserved", c.c_void_p),
        ("reserved_size", w.DWORD),
        ("extended_flags", w.DWORD),
    ]


class _BrowseInfo(c.Structure):
    _fields_ = [
        ("owner", w.HWND),
        ("root", c.c_void_p),
        ("name", w.LPWSTR),
        ("title", w.LPCWSTR),
        ("flags", w.UINT),
        ("callback", c.c_void_p),
        ("param", w.LPARAM),
        ("image", c.c_int),
    ]


def _folder(hwnd):
    shell = c.WinDLL("shell32")
    browse = bind(shell.SHBrowseForFolderW, c.c_void_p, c.POINTER(_BrowseInfo))
    get_path = bind(
        shell.SHGetPathFromIDListEx, w.BOOL, c.c_void_p, w.LPWSTR, w.DWORD, w.DWORD
    )
    free = bind(c.WinDLL("ole32").CoTaskMemFree, None, c.c_void_p)
    name = c.create_unicode_buffer(32768)
    info = _BrowseInfo(
        owner=hwnd, name=c.cast(name, w.LPWSTR), title="Select a folder", flags=0x0051
    )
    item = browse(c.byref(info))
    if not item:
        return None
    try:
        return [name.value] if get_path(item, name, len(name), 0) else None
    finally:
        free(item)
