"""Release the Windows renderer only when both surfaces are parked.

All release/show requests use the existing serial SurfaceController queue.
"""

from __future__ import annotations

import threading

GRACE_SECONDS = 30.0


class TrayIdle:
    """A delayed request can become stale even after the timer fired."""

    def __init__(self, enqueue, *, delay=GRACE_SECONDS, timer=threading.Timer):
        self.enqueue = enqueue
        self.delay = delay
        self.timer = timer
        self._pending = None
        self._lock = threading.Lock()

    def cancel(self):
        with self._lock:
            old, self._pending = self._pending, None
        if old is not None:
            old.cancel()

    def arm(self):
        self.cancel()
        request = self.timer(self.delay, lambda: self.enqueue(request))
        request.daemon = True
        with self._lock:
            self._pending = request
        request.start()

    def claim(self, request):
        with self._lock:
            if request is None or request is not self._pending:
                return False
            self._pending = None
            return True


def _on_form(form, work):
    """Surface workers may wait for the UI thread, never the reverse."""
    if form.InvokeRequired:
        from System import Action

        form.Invoke(Action(work))
    else:
        work()


def _unhook_browser(browser, control):
    # pythonnet delegates can keep the entire prior page (including its HTML)
    # reachable from the CLR after Dispose. Release both sides of that cycle.
    core = control.CoreWebView2
    for source, handlers in (
        (
            core,
            (
                ("SourceChanged", "on_source_changed"),
                ("NewWindowRequested", "on_new_window_request"),
                ("WebResourceResponseReceived", "on_web_resource_response"),
                ("WebResourceRequested", "on_web_resource_request"),
                ("DownloadStarting", "on_download_starting"),
            ),
        ),
        (
            control,
            (
                ("CoreWebView2InitializationCompleted", "on_webview_ready"),
                ("NavigationStarting", "on_navigation_start"),
                ("NavigationCompleted", "on_navigation_completed"),
                ("WebMessageReceived", "on_script_notify"),
            ),
        ),
    ):
        for event, handler in handlers:
            try:
                hook = getattr(source, event)
                hook -= getattr(browser, handler)
            except (AttributeError, RuntimeError, TypeError, ValueError):
                # Dispose remains authoritative across backend versions.
                continue


def release_view(host) -> bool:
    """Dispose EdgeChromium's child control, retaining WinForms event owners."""
    window = host.window
    if not window or host.unloaded or not window.events.loaded.is_set():
        return False
    form = window.native
    if form is None:
        return False

    if getattr(form, "is_win32", False) is True:
        host.unloaded = form.park()
        return host.unloaded

    def release():
        if host.quitting or form.Visible or form.IsDisposed:
            return
        browser = getattr(form, "browser", None)
        control = getattr(browser, "webview", None)
        # This seam is specific to the pinned pywebview WinForms backend.
        if (
            type(browser).__name__ != "EdgeChrome"
            or not getattr(browser, "user_data_folder", None)
            or control is None
            or control.IsDisposed
            or not control.CoreWebView2
        ):
            return
        host.unloaded = True
        try:
            host.crash_guard.detach()
            _unhook_browser(browser, control)
            control.Dispose()
        finally:
            host.unloaded = bool(control.IsDisposed)
            if not host.unloaded:
                host.crash_guard.attach(form)
        if host.unloaded:
            browser.html = ""
            browser.webview = None
            form.webview = None
            for event in (
                window.events.loaded,
                window.events.before_load,
                window.events._pywebviewready,
            ):
                event.clear()

    _on_form(form, release)
    return host.unloaded


def restore_view(host):
    if not host.unloaded:
        return
    window = host.window
    form = window.native
    if getattr(form, "is_win32", False) is True:
        form.restore()
        host.unloaded = False
        return

    def restore():
        if not host.unloaded or host.quitting:
            return
        prior = form.browser
        # The backend owns JS dispatch, new-window policy, and core initialization.
        browser = type(prior)(form, window, prior.user_data_folder)
        form.browser = browser
        form.webview = browser.webview
        host.unloaded = False
        host.crash_guard.attach(form)

    _on_form(form, restore)
