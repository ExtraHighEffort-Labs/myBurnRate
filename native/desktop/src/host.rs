//! Windows STA WebView2 COM host for `burnrate_webview.dll`.
//!
//! All calls must occur on the owning UI STA thread. No `RefCell` borrow is
//! ever held across COM calls, Win32 message-pumping waits, or host callbacks.

use crate::policy::{
    allow_document_request, allow_top_navigation, allow_web_message_source, normalize_profile_key,
    split_argb, validate_utf8_payload, HandleTable, BLOCKED_HEADERS, DOCUMENT_HEADERS, EVENT_EVAL,
    EVENT_FAILED, EVENT_LOADED, EVENT_MESSAGE, MAX_HTML_BYTES, MAX_MESSAGE_BYTES,
    MAX_PROFILE_UNITS, MAX_SCRIPT_BYTES, ORIGIN_URL,
};
use crate::EventCallback;
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    ffi::c_void,
    ptr,
    rc::Rc,
    sync::mpsc,
};
use webview2_com::{
    CoTaskMemPWSTR, CreateCoreWebView2ControllerCompletedHandler,
    CreateCoreWebView2EnvironmentCompletedHandler, DownloadStartingEventHandler,
    ExecuteScriptCompletedHandler, Microsoft::Web::WebView2::Win32::*,
    NavigationCompletedEventHandler, NavigationStartingEventHandler,
    NewWindowRequestedEventHandler, PermissionRequestedEventHandler, ProcessFailedEventHandler,
    WebMessageReceivedEventHandler, WebResourceRequestedEventHandler,
};
use windows::{
    core::{Interface, BOOL, HSTRING, PCWSTR, PWSTR},
    Win32::{
        Foundation::{HWND, RECT},
        UI::{
            Shell::SHCreateMemStream,
            WindowsAndMessaging::{GetClientRect, IsWindow},
        },
    },
};

struct ViewEntry {
    hwnd: HWND,
    controller: ICoreWebView2Controller,
    core: ICoreWebView2,
    alive: Rc<Cell<bool>>,
    html_slot: Rc<RefCell<Option<Vec<u8>>>>,
    cb: EventCallback,
    profile_key: String,
}

impl ViewEntry {
    fn shutdown(&self) {
        if self.alive.replace(false) {
            self.html_slot.borrow_mut().take();
            // SAFETY: STA thread owns the controller; callbacks are suppressed above.
            unsafe {
                let _ = self.controller.Close();
            }
        }
    }
}

impl Drop for ViewEntry {
    fn drop(&mut self) {
        self.shutdown();
    }
}

thread_local! {
    static VIEWS: RefCell<HandleTable<ViewEntry>> = RefCell::new(HandleTable::new());
    static ENVIRONMENTS: RefCell<HashMap<String, ICoreWebView2Environment>> =
        RefCell::new(HashMap::new());
}

unsafe fn read_wide_z(ptr: *const u16, max_units: usize) -> Option<Vec<u16>> {
    if ptr.is_null() {
        return None;
    }
    let mut out = Vec::new();
    for i in 0..=max_units {
        // SAFETY: caller supplies a valid NUL-terminated UTF-16 string.
        let unit = *ptr.add(i);
        if unit == 0 {
            return (!out.is_empty()).then_some(out);
        }
        if i == max_units {
            return None;
        }
        out.push(unit);
    }
    None
}

fn create_environment(profile: &HSTRING) -> Option<ICoreWebView2Environment> {
    let path = profile.clone();
    let (tx, rx) = mpsc::channel();
    CreateCoreWebView2EnvironmentCompletedHandler::wait_for_async_operation(
        Box::new(move |callback| unsafe {
            Ok(CreateCoreWebView2EnvironmentWithOptions(
                PCWSTR::null(),
                &path,
                None,
                &callback,
            )?)
        }),
        Box::new(move |hr, env| {
            hr?;
            let _ = tx.send(env);
            Ok(())
        }),
    )
    .ok()?;
    rx.recv().ok()?
}

fn create_controller(
    env: &ICoreWebView2Environment,
    hwnd: HWND,
) -> Option<ICoreWebView2Controller> {
    let env = env.clone();
    let (tx, rx) = mpsc::channel();
    CreateCoreWebView2ControllerCompletedHandler::wait_for_async_operation(
        Box::new(move |callback| unsafe { Ok(env.CreateCoreWebView2Controller(hwnd, &callback)?) }),
        Box::new(move |hr, ctl| {
            hr?;
            let _ = tx.send(ctl);
            Ok(())
        }),
    )
    .ok()?;
    rx.recv().ok()?
}

fn create_env_and_controller(
    profile_wide: &[u16],
    profile_key: &str,
    hwnd: HWND,
) -> Option<(ICoreWebView2Environment, ICoreWebView2Controller)> {
    // Reuse the STA environment for simultaneous windows (e.g. tab + full) on the
    // same profile; if the cached browser process died, evict and recreate once.
    let cached = ENVIRONMENTS.with(|envs| envs.borrow().get(profile_key).cloned());
    if let Some(env) = cached {
        if let Some(ctl) = create_controller(&env, hwnd) {
            return Some((env, ctl));
        }
        ENVIRONMENTS.with(|envs| {
            envs.borrow_mut().remove(profile_key);
        });
    }

    let profile_hstr = HSTRING::from_wide(profile_wide);
    let env = create_environment(&profile_hstr)?;
    let ctl = create_controller(&env, hwnd)?;
    ENVIRONMENTS.with(|envs| {
        envs.borrow_mut()
            .insert(profile_key.to_owned(), env.clone());
    });
    Some((env, ctl))
}

fn evict_unused_environment(profile_key: &str) {
    let still_used =
        VIEWS.with(|views| views.borrow().any(|entry| entry.profile_key == profile_key));
    if !still_used {
        ENVIRONMENTS.with(|envs| {
            envs.borrow_mut().remove(profile_key);
        });
    }
}

fn apply_background(controller: &ICoreWebView2Controller, argb: u32) -> bool {
    let c = split_argb(argb);
    let Ok(ctl2) = controller.cast::<ICoreWebView2Controller2>() else {
        return false;
    };
    let color = COREWEBVIEW2_COLOR {
        A: c.a,
        R: c.r,
        G: c.g,
        B: c.b,
    };
    // SAFETY: `ctl2` is a live `ICoreWebView2Controller2` on the owning STA.
    unsafe { ctl2.SetDefaultBackgroundColor(color).is_ok() }
}

fn configure_settings(core: &ICoreWebView2) -> windows::core::Result<()> {
    // SAFETY: `core` is a live `ICoreWebView2` on the owning STA.
    unsafe {
        let config = core.Settings()?;
        config.SetAreDevToolsEnabled(false)?;
        config.SetAreDefaultContextMenusEnabled(false)?;
        config.SetIsStatusBarEnabled(false)?;
        config.SetAreDefaultScriptDialogsEnabled(false)?;
        config.SetIsBuiltInErrorPageEnabled(false)?;
        config.SetAreHostObjectsAllowed(false)?;
        config.SetIsZoomControlEnabled(false)?;
        config.SetIsScriptEnabled(true)?;
        config.SetIsWebMessageEnabled(true)?;
        if let Ok(s3) = config.cast::<ICoreWebView2Settings3>() {
            let _ = s3.SetAreBrowserAcceleratorKeysEnabled(false);
        }
        if let Ok(s4) = config.cast::<ICoreWebView2Settings4>() {
            let _ = s4.SetIsGeneralAutofillEnabled(false);
            let _ = s4.SetIsPasswordAutosaveEnabled(false);
        }
        if let Ok(s5) = config.cast::<ICoreWebView2Settings5>() {
            let _ = s5.SetIsPinchZoomEnabled(false);
        }
        if let Ok(s6) = config.cast::<ICoreWebView2Settings6>() {
            let _ = s6.SetIsSwipeNavigationEnabled(false);
        }
    }
    Ok(())
}

fn register_handlers(
    id: u64,
    env: &ICoreWebView2Environment,
    core: &ICoreWebView2,
    html_slot: &Rc<RefCell<Option<Vec<u8>>>>,
    alive: &Rc<Cell<bool>>,
    profile_key: &str,
    cb: EventCallback,
) -> windows::core::Result<()> {
    let mut token = 0i64;
    let initial_nav_id: Rc<Cell<Option<u64>>> = Rc::new(Cell::new(None));
    let nav_done: Rc<Cell<bool>> = Rc::new(Cell::new(false));

    // SAFETY: all handlers execute on the UI STA and never capture `core` or `controller`.
    unsafe {
        core.AddWebResourceRequestedFilter(
            &HSTRING::from("*"),
            COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL,
        )?;
        let req_env = env.clone();
        let req_html = html_slot.clone();
        let req_alive = alive.clone();
        core.add_WebResourceRequested(
            &WebResourceRequestedEventHandler::create(Box::new(move |_, args| {
                let Some(args) = args else {
                    return Ok(());
                };
                let request = args.Request()?;
                let mut addr = PWSTR::null();
                request.Uri(&mut addr)?;
                let addr = CoTaskMemPWSTR::from(addr).to_string();
                let mut method = PWSTR::null();
                request.Method(&mut method)?;
                let method = CoTaskMemPWSTR::from(method).to_string();
                let mut context = COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL;
                args.ResourceContext(&mut context)?;
                let allow = req_alive.get()
                    && allow_document_request(
                        &method,
                        &addr,
                        context == COREWEBVIEW2_WEB_RESOURCE_CONTEXT_DOCUMENT,
                    );
                let content = if allow {
                    let guard = req_html.borrow();
                    guard.as_deref().and_then(|b| SHCreateMemStream(Some(b)))
                } else {
                    None
                };
                let ok = allow && content.is_some();
                let body = if ok {
                    content
                } else {
                    SHCreateMemStream(Some(b" "))
                };
                let response = req_env.CreateWebResourceResponse(
                    body.as_ref(),
                    if ok { 200 } else { 403 },
                    &HSTRING::from(if ok { "OK" } else { "Forbidden" }),
                    &HSTRING::from(if ok {
                        DOCUMENT_HEADERS
                    } else {
                        BLOCKED_HEADERS
                    }),
                )?;
                args.SetResponse(&response)
            })),
            &mut token,
        )?;

        let first_nav = Cell::new(true);
        let nav_start_id = initial_nav_id.clone();
        core.add_NavigationStarting(
            &NavigationStartingEventHandler::create(Box::new(move |_, args| {
                if let Some(args) = args {
                    let mut uri = PWSTR::null();
                    args.Uri(&mut uri)?;
                    let uri = CoTaskMemPWSTR::from(uri).to_string();
                    if allow_top_navigation(first_nav.replace(false), &uri) {
                        let mut nav_id = 0u64;
                        if args.NavigationId(&mut nav_id).is_ok() {
                            nav_start_id.set(Some(nav_id));
                        }
                    } else {
                        args.SetCancel(true)?;
                    }
                }
                Ok(())
            })),
            &mut token,
        )?;

        core.add_FrameNavigationStarting(
            &NavigationStartingEventHandler::create(Box::new(|_, args| {
                if let Some(args) = args {
                    args.SetCancel(true)?;
                }
                Ok(())
            })),
            &mut token,
        )?;

        core.add_NewWindowRequested(
            &NewWindowRequestedEventHandler::create(Box::new(|_, args| {
                if let Some(args) = args {
                    args.SetHandled(true)?;
                }
                Ok(())
            })),
            &mut token,
        )?;

        core.add_PermissionRequested(
            &PermissionRequestedEventHandler::create(Box::new(|_, args| {
                if let Some(args) = args {
                    args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY)?;
                }
                Ok(())
            })),
            &mut token,
        )?;

        if let Ok(core4) = core.cast::<ICoreWebView2_4>() {
            let mut dl_token = 0i64;
            core4.add_DownloadStarting(
                &DownloadStartingEventHandler::create(Box::new(|_, args| {
                    if let Some(args) = args {
                        args.SetCancel(true)?;
                        args.SetHandled(true)?;
                    }
                    Ok(())
                })),
                &mut dl_token,
            )?;
        }

        let nav_alive = alive.clone();
        let nav_html = html_slot.clone();
        core.add_NavigationCompleted(
            &NavigationCompletedEventHandler::create(Box::new(move |_, args| {
                if !nav_alive.get() {
                    return Ok(());
                }
                let Some(args) = args else {
                    return Ok(());
                };
                let mut ok = BOOL::default();
                args.IsSuccess(&mut ok)?;
                let mut nav_id = 0u64;
                let has_id = args.NavigationId(&mut nav_id).is_ok();
                if ok.as_bool() {
                    if !nav_done.replace(true) {
                        // Release the in-memory HTML copy once the document has loaded.
                        nav_html.borrow_mut().take();
                        cb(id, EVENT_LOADED, 0, ptr::null(), 0);
                    }
                } else if !nav_done.get()
                    || initial_nav_id
                        .get()
                        .is_some_and(|expected| has_id && nav_id == expected)
                {
                    nav_done.set(true);
                    nav_html.borrow_mut().take();
                    cb(id, EVENT_FAILED, 0, ptr::null(), 0);
                }
                Ok(())
            })),
            &mut token,
        )?;

        let fail_alive = alive.clone();
        let fail_profile = profile_key.to_owned();
        core.add_ProcessFailed(
            &ProcessFailedEventHandler::create(Box::new(move |_, _| {
                ENVIRONMENTS.with(|envs| {
                    envs.borrow_mut().remove(&fail_profile);
                });
                if fail_alive.get() {
                    cb(id, EVENT_FAILED, 0, ptr::null(), 0);
                }
                Ok(())
            })),
            &mut token,
        )?;

        let msg_alive = alive.clone();
        core.add_WebMessageReceived(
            &WebMessageReceivedEventHandler::create(Box::new(move |_, args| {
                if !msg_alive.get() {
                    return Ok(());
                }
                let Some(args) = args else {
                    return Ok(());
                };
                let mut source = PWSTR::null();
                args.Source(&mut source)?;
                if !allow_web_message_source(&CoTaskMemPWSTR::from(source).to_string()) {
                    return Ok(());
                }
                let mut json = PWSTR::null();
                if args.WebMessageAsJson(&mut json).is_err() {
                    return Ok(());
                }
                let payload = CoTaskMemPWSTR::from(json).to_string();
                let bytes = payload.as_bytes();
                let ptr = if bytes.is_empty() {
                    ptr::null()
                } else {
                    bytes.as_ptr()
                };
                if msg_alive.get() {
                    cb(id, EVENT_MESSAGE, 0, ptr, bytes.len());
                }
                Ok(())
            })),
            &mut token,
        )?;
    }
    Ok(())
}

pub unsafe fn create(
    hwnd_raw: isize,
    profile: *const u16,
    html: *const u8,
    length: usize,
    cb: EventCallback,
    background: u32,
) -> u64 {
    if hwnd_raw == 0 || html.is_null() || length == 0 || length > MAX_HTML_BYTES {
        return 0;
    }
    let hwnd = HWND(hwnd_raw as *mut c_void);
    if !IsWindow(Some(hwnd)).as_bool() {
        return 0;
    }
    let Some(profile_wide) = read_wide_z(profile, MAX_PROFILE_UNITS) else {
        return 0;
    };
    let Some(profile_key) = normalize_profile_key(&profile_wide) else {
        return 0;
    };
    let html_slice = std::slice::from_raw_parts(html, length);
    if validate_utf8_payload(html_slice, MAX_HTML_BYTES).is_none() {
        return 0;
    }
    // Copy trusted HTML before any STA-pumping COM wait.
    let html_bytes = html_slice.to_vec();

    let Some(id) = VIEWS.with(|views| views.borrow_mut().alloc_id()) else {
        return 0;
    };

    let Some((env, controller)) = create_env_and_controller(&profile_wide, &profile_key, hwnd)
    else {
        return 0;
    };

    // Re-check HWND after the STA message-pumping controller wait.
    if !IsWindow(Some(hwnd)).as_bool() {
        let _ = controller.Close();
        evict_unused_environment(&profile_key);
        return 0;
    }

    let Ok(core) = controller.CoreWebView2() else {
        let _ = controller.Close();
        evict_unused_environment(&profile_key);
        return 0;
    };

    let alive = Rc::new(Cell::new(true));
    let html_slot = Rc::new(RefCell::new(Some(html_bytes)));
    let entry = ViewEntry {
        hwnd,
        controller: controller.clone(),
        core: core.clone(),
        alive: alive.clone(),
        html_slot: html_slot.clone(),
        cb,
        profile_key: profile_key.clone(),
    };

    if configure_settings(&core).is_err()
        || register_handlers(id, &env, &core, &html_slot, &alive, &profile_key, cb).is_err()
        || !apply_background(&controller, background)
    {
        drop(entry);
        evict_unused_environment(&profile_key);
        return 0;
    }

    let mut bounds = RECT::default();
    if GetClientRect(hwnd, &mut bounds).is_err()
        || controller.SetBounds(bounds).is_err()
        || controller.NotifyParentWindowPositionChanged().is_err()
        || controller.SetIsVisible(true).is_err()
    {
        drop(entry);
        evict_unused_environment(&profile_key);
        return 0;
    }

    // Insert before Navigate so synchronous or early re-entrant callbacks find `id`.
    VIEWS.with(|views| {
        views.borrow_mut().insert(id, entry);
    });

    if core.Navigate(&HSTRING::from(ORIGIN_URL)).is_err() {
        let removed = VIEWS.with(|views| views.borrow_mut().remove(id));
        if let Some(view) = removed {
            view.shutdown();
            drop(view);
        }
        evict_unused_environment(&profile_key);
        return 0;
    }

    if !alive.get() {
        return 0;
    }
    id
}

pub fn resize(id: u64) -> i32 {
    if id == 0 {
        return 0;
    }
    let found = VIEWS.with(|views| {
        views
            .borrow()
            .get(id)
            .map(|entry| (entry.hwnd, entry.controller.clone()))
    });
    let Some((hwnd, controller)) = found else {
        return 0;
    };
    let mut bounds = RECT::default();
    // SAFETY: `hwnd` and `controller` live on the owning UI STA thread.
    let ok = unsafe {
        IsWindow(Some(hwnd)).as_bool()
            && GetClientRect(hwnd, &mut bounds).is_ok()
            && controller.SetBounds(bounds).is_ok()
            && controller.NotifyParentWindowPositionChanged().is_ok()
    };
    i32::from(ok)
}

pub fn show(id: u64, visible: i32) -> i32 {
    if id == 0 {
        return 0;
    }
    let found = VIEWS.with(|views| views.borrow().get(id).map(|entry| entry.controller.clone()));
    let Some(controller) = found else {
        return 0;
    };
    // SAFETY: `controller` is live on the owning UI STA thread.
    let ok = unsafe { controller.SetIsVisible(visible != 0).is_ok() };
    i32::from(ok)
}

pub fn focus(id: u64) -> i32 {
    if id == 0 {
        return 0;
    }
    let found = VIEWS.with(|views| views.borrow().get(id).map(|entry| entry.controller.clone()));
    let Some(controller) = found else {
        return 0;
    };
    // SAFETY: `controller` is live on the owning UI STA thread.
    let ok = unsafe {
        controller
            .MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC)
            .is_ok()
    };
    i32::from(ok)
}

pub fn color(id: u64, argb: u32) -> i32 {
    if id == 0 {
        return 0;
    }
    let found = VIEWS.with(|views| views.borrow().get(id).map(|entry| entry.controller.clone()));
    let Some(controller) = found else {
        return 0;
    };
    i32::from(apply_background(&controller, argb))
}

pub unsafe fn send(id: u64, data: *const u8, len: usize) -> i32 {
    if id == 0 || data.is_null() || len == 0 || len > MAX_MESSAGE_BYTES {
        return 0;
    }
    let raw = std::slice::from_raw_parts(data, len);
    let Some(json) = validate_utf8_payload(raw, MAX_MESSAGE_BYTES) else {
        return 0;
    };
    let found = VIEWS.with(|views| views.borrow().get(id).map(|entry| entry.core.clone()));
    let Some(core) = found else {
        return 0;
    };
    let ok = core.PostWebMessageAsJson(&HSTRING::from(json)).is_ok();
    i32::from(ok)
}

pub unsafe fn eval(id: u64, token: u64, js: *const u8, len: usize) -> i32 {
    if id == 0 || js.is_null() || len == 0 || len > MAX_SCRIPT_BYTES {
        return 0;
    }
    let raw = std::slice::from_raw_parts(js, len);
    let Some(script) = validate_utf8_payload(raw, MAX_SCRIPT_BYTES) else {
        return 0;
    };
    let found = VIEWS.with(|views| {
        views
            .borrow()
            .get(id)
            .map(|entry| (entry.core.clone(), entry.alive.clone(), entry.cb))
    });
    let Some((core, alive, cb)) = found else {
        return 0;
    };
    let handler = ExecuteScriptCompletedHandler::create(Box::new(move |hr, json| {
        if alive.get() {
            match hr {
                Ok(()) if !json.is_empty() => {
                    let bytes = json.as_bytes();
                    cb(id, EVENT_EVAL, token, bytes.as_ptr(), bytes.len());
                }
                _ => cb(id, EVENT_EVAL, token, ptr::null(), 0),
            }
        }
        Ok(())
    }));
    let ok = core.ExecuteScript(&HSTRING::from(script), &handler).is_ok();
    i32::from(ok)
}

pub fn close(id: u64) -> i32 {
    if id == 0 {
        return 0;
    }
    let removed = VIEWS.with(|views| views.borrow_mut().remove(id));
    let Some(view) = removed else {
        return 0;
    };
    let profile_key = view.profile_key.clone();
    // Disable callbacks and close controller only AFTER releasing `VIEWS` borrow.
    view.shutdown();
    drop(view);
    evict_unused_environment(&profile_key);
    1
}
