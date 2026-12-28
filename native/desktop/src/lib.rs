//! Native WebView2 COM controller cdylib (`burnrate_webview.dll`) for myBurnRate.
//!
//! Exports a minimal C ABI (`extern "system"`) meant to be called strictly on
//! the owning UI STA thread. Python owns Win32 HWND creation, `CoInitializeEx`,
//! the message loop, hotkeys, RPC, and injected page HTML/CSP/JS.

#[cfg(windows)]
mod host;
mod policy;

use std::panic::{catch_unwind, AssertUnwindSafe};

/// Host event callback invoked on the UI STA thread.
///
/// - `kind = 1`: raw `WebMessageAsJson` UTF-8 bytes (`token = 0`)
/// - `kind = 2`: `ExecuteScript` JSON result UTF-8 bytes (or `null, 0` on error)
/// - `kind = 3`: top-level document loaded (`token = 0, bytes = null, len = 0`)
/// - `kind = 4`: process failure or navigation failure (`token = 0, bytes = null, len = 0`)
pub type EventCallback =
    extern "system" fn(id: u64, kind: u32, token: u64, bytes: *const u8, len: usize);

/// Attach a restricted WebView2 controller to `hwnd` and load trusted HTML at
/// `https://myburnrate.invalid/`. Returns a monotonic non-zero handle ID, or `0`
/// on failure.
///
/// # Safety
/// Must be called on an initialized UI STA thread. `profile` must be a valid
/// NUL-terminated UTF-16 string and `html` must point to `length` valid bytes
/// for the duration of the call.
#[no_mangle]
pub unsafe extern "system" fn wv_create(
    hwnd: isize,
    profile: *const u16,
    html: *const u8,
    length: usize,
    cb: Option<EventCallback>,
    background: u32,
) -> u64 {
    let Some(cb) = cb else {
        return 0;
    };
    #[cfg(windows)]
    {
        catch_unwind(AssertUnwindSafe(|| {
            host::create(hwnd, profile, html, length, cb, background)
        }))
        .unwrap_or(0)
    }
    #[cfg(not(windows))]
    {
        let _ = (hwnd, profile, html, length, cb, background);
        0
    }
}

/// Resize the WebView2 controller to its parent HWND's current client rect and
/// call `NotifyParentWindowPositionChanged`. Returns `1` on success, `0` on failure.
#[no_mangle]
pub extern "system" fn wv_resize(id: u64) -> i32 {
    #[cfg(windows)]
    {
        catch_unwind(AssertUnwindSafe(|| host::resize(id))).unwrap_or(0)
    }
    #[cfg(not(windows))]
    {
        let _ = id;
        0
    }
}

/// Set controller visibility (`visible != 0` shows, `0` hides). Returns `1` or `0`.
#[no_mangle]
pub extern "system" fn wv_show(id: u64, visible: i32) -> i32 {
    #[cfg(windows)]
    {
        catch_unwind(AssertUnwindSafe(|| host::show(id, visible))).unwrap_or(0)
    }
    #[cfg(not(windows))]
    {
        let _ = (id, visible);
        0
    }
}

/// Move programmatic focus into the WebView2 controller. Returns `1` or `0`.
#[no_mangle]
pub extern "system" fn wv_focus(id: u64) -> i32 {
    #[cfg(windows)]
    {
        catch_unwind(AssertUnwindSafe(|| host::focus(id))).unwrap_or(0)
    }
    #[cfg(not(windows))]
    {
        let _ = id;
        0
    }
}

/// Update controller background color (`0xAARRGGBB`) via `ICoreWebView2Controller2`
/// (supports `A = 0` transparency). Returns `1` on success, `0` on failure.
#[no_mangle]
pub extern "system" fn wv_color(id: u64, argb: u32) -> i32 {
    #[cfg(windows)]
    {
        catch_unwind(AssertUnwindSafe(|| host::color(id, argb))).unwrap_or(0)
    }
    #[cfg(not(windows))]
    {
        let _ = (id, argb);
        0
    }
}

/// Post a raw UTF-8 JSON web message to the page. Returns `1` on success, `0` on failure.
///
/// # Safety
/// `data` must point to `len` readable bytes for the duration of the call.
#[no_mangle]
pub unsafe extern "system" fn wv_send(id: u64, data: *const u8, len: usize) -> i32 {
    #[cfg(windows)]
    {
        catch_unwind(AssertUnwindSafe(|| host::send(id, data, len))).unwrap_or(0)
    }
    #[cfg(not(windows))]
    {
        let _ = (id, data, len);
        0
    }
}

/// Asynchronously evaluate trusted UTF-8 JavaScript in the page and deliver the
/// JSON result (or `null, 0` on failure) to `cb(id, 2, token, ...)`.
/// Returns `1` if queued, `0` on immediate failure.
///
/// # Safety
/// `js` must point to `len` readable bytes for the duration of the call.
#[no_mangle]
pub unsafe extern "system" fn wv_eval(id: u64, token: u64, js: *const u8, len: usize) -> i32 {
    #[cfg(windows)]
    {
        catch_unwind(AssertUnwindSafe(|| host::eval(id, token, js, len))).unwrap_or(0)
    }
    #[cfg(not(windows))]
    {
        let _ = (id, token, js, len);
        0
    }
}

/// Disable all further callbacks for `id`, close the WebView2 controller, and
/// drop its COM references. Returns `1` if `id` was active, `0` otherwise.
#[no_mangle]
pub extern "system" fn wv_close(id: u64) -> i32 {
    #[cfg(windows)]
    {
        catch_unwind(AssertUnwindSafe(|| host::close(id))).unwrap_or(0)
    }
    #[cfg(not(windows))]
    {
        let _ = id;
        0
    }
}
