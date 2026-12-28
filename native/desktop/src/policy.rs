//! Pure, portable WebView2 policy, bounds, ARGB decoding, and handle-table logic.
#![cfg_attr(not(windows), allow(dead_code))]

use std::collections::HashMap;

/// Exact reserved top-level URL served from in-memory HTML.
pub const ORIGIN_URL: &str = "https://myburnrate.invalid/";

/// Security headers for the intercepted in-memory HTML document.
/// CSP is supplied inside the trusted HTML document so inline styles and `data:`
/// assets needed by the main and mini pages are governed without conflict.
pub const DOCUMENT_HEADERS: &str = "Content-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nX-Frame-Options: DENY";

/// Response headers for every blocked non-document or external request.
pub const BLOCKED_HEADERS: &str =
    "Content-Type: text/plain; charset=utf-8\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff";

/// Callback event kinds shared with the C ABI.
pub const EVENT_MESSAGE: u32 = 1;
pub const EVENT_EVAL: u32 = 2;
pub const EVENT_LOADED: u32 = 3;
pub const EVENT_FAILED: u32 = 4;

/// Defensive size ceilings on FFI byte buffers and UTF-16 profile paths.
pub const MAX_HTML_BYTES: usize = 32 * 1024 * 1024;
pub const MAX_MESSAGE_BYTES: usize = 16 * 1024 * 1024;
pub const MAX_SCRIPT_BYTES: usize = 4 * 1024 * 1024;
pub const MAX_PROFILE_UNITS: usize = 32_768;

/// Unpacked ARGB color channels (`0xAARRGGBB`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Argb {
    pub a: u8,
    pub r: u8,
    pub g: u8,
    pub b: u8,
}

pub const fn split_argb(argb: u32) -> Argb {
    Argb {
        a: ((argb >> 24) & 0xFF) as u8,
        r: ((argb >> 16) & 0xFF) as u8,
        g: ((argb >> 8) & 0xFF) as u8,
        b: (argb & 0xFF) as u8,
    }
}

/// Only `GET https://myburnrate.invalid/` for the top-level document is served.
/// All other origins, paths, methods, and subresource requests return 403.
pub fn allow_document_request(method: &str, uri: &str, is_document: bool) -> bool {
    is_document && method == "GET" && uri == ORIGIN_URL
}

/// Only the initial top-level navigation to `https://myburnrate.invalid/` is allowed.
/// Reloads, fragment/path changes, and remote or local URLs are cancelled.
pub fn allow_top_navigation(is_first: bool, uri: &str) -> bool {
    is_first && uri == ORIGIN_URL
}

/// Bridge messages are accepted strictly from the exact top-level document origin.
pub fn allow_web_message_source(source: &str) -> bool {
    source == ORIGIN_URL
}

/// Validate a non-empty bounded UTF-8 FFI payload.
pub fn validate_utf8_payload(bytes: &[u8], max_len: usize) -> Option<&str> {
    if bytes.is_empty() || bytes.len() > max_len {
        return None;
    }
    std::str::from_utf8(bytes).ok()
}

/// Normalize a non-empty UTF-16 profile path into a lookup key for environment sharing.
pub fn normalize_profile_key(wide: &[u16]) -> Option<String> {
    if wide.is_empty() || wide.len() > MAX_PROFILE_UNITS || wide.contains(&0) {
        return None;
    }
    let text = String::from_utf16_lossy(wide);
    let trimmed = text.trim_end_matches(['\\', '/']);
    if trimmed.is_empty() {
        return None;
    }
    Some(trimmed.to_ascii_lowercase())
}

/// Monotonic `u64` handle table (`0` reserved for failure; IDs are never reused).
pub struct HandleTable<T> {
    next_id: u64,
    entries: HashMap<u64, T>,
}

impl<T> Default for HandleTable<T> {
    fn default() -> Self {
        Self::new()
    }
}

impl<T> HandleTable<T> {
    pub fn new() -> Self {
        Self {
            next_id: 1,
            entries: HashMap::new(),
        }
    }

    pub fn alloc_id(&mut self) -> Option<u64> {
        let id = self.next_id;
        self.next_id = id.checked_add(1)?;
        Some(id)
    }

    pub fn insert(&mut self, id: u64, value: T) -> Option<T> {
        self.entries.insert(id, value)
    }

    pub fn get(&self, id: u64) -> Option<&T> {
        self.entries.get(&id)
    }

    pub fn remove(&mut self, id: u64) -> Option<T> {
        self.entries.remove(&id)
    }

    pub fn any(&self, predicate: impl FnMut(&T) -> bool) -> bool {
        self.entries.values().any(predicate)
    }

    #[cfg(test)]
    pub fn len(&self) -> usize {
        self.entries.len()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn document_request_policy_only_allows_exact_origin_get_document() {
        assert!(allow_document_request("GET", ORIGIN_URL, true));
        for (method, uri, is_doc) in [
            ("GET", ORIGIN_URL, false),
            ("POST", ORIGIN_URL, true),
            ("HEAD", ORIGIN_URL, true),
            ("get", ORIGIN_URL, true),
            ("GET", "https://myburnrate.invalid", true),
            ("GET", "https://myburnrate.invalid/favicon.ico", true),
            ("GET", "https://myburnrate.invalid/?q=1", true),
            ("GET", "https://myburnrate.invalid/#hash", true),
            ("GET", "http://myburnrate.invalid/", true),
            ("GET", "https://example.com/", true),
            ("GET", "http://127.0.0.1:17331/", true),
            ("GET", "file:///C:/Windows/win.ini", true),
            ("GET", "about:blank", true),
            ("GET", "javascript:alert(1)", true),
            ("GET", "data:text/html,<h1>x</h1>", true),
        ] {
            assert!(
                !allow_document_request(method, uri, is_doc),
                "unexpected allow for ({method}, {uri}, {is_doc})"
            );
        }
    }

    #[test]
    fn top_navigation_and_message_source_strictly_pinned_to_origin() {
        assert!(allow_top_navigation(true, ORIGIN_URL));
        assert!(!allow_top_navigation(false, ORIGIN_URL));
        assert!(!allow_top_navigation(true, "https://myburnrate.invalid"));
        assert!(!allow_top_navigation(
            true,
            "https://myburnrate.invalid/other"
        ));
        assert!(!allow_top_navigation(true, "https://example.com/"));
        assert!(!allow_top_navigation(true, "about:blank"));

        assert!(allow_web_message_source(ORIGIN_URL));
        assert!(!allow_web_message_source("https://myburnrate.invalid"));
        assert!(!allow_web_message_source("https://myburnrate.invalid/sub"));
        assert!(!allow_web_message_source("null"));
        assert!(!allow_web_message_source("about:blank"));
        assert!(!allow_web_message_source(""));
    }

    #[test]
    fn argb_unpacks_transparent_and_opaque_colors() {
        assert_eq!(
            split_argb(0x0000_0000),
            Argb {
                a: 0,
                r: 0,
                g: 0,
                b: 0
            }
        );
        assert_eq!(
            split_argb(0xFF0A_0D14),
            Argb {
                a: 0xFF,
                r: 0x0A,
                g: 0x0D,
                b: 0x14
            }
        );
        assert_eq!(
            split_argb(0x8011_2233),
            Argb {
                a: 0x80,
                r: 0x11,
                g: 0x22,
                b: 0x33
            }
        );
    }

    #[test]
    fn payload_and_profile_validation_rejects_empty_oversized_and_invalid_utf8() {
        assert_eq!(validate_utf8_payload(b"{}", 16), Some("{}"));
        assert_eq!(validate_utf8_payload(b"", 16), None);
        assert_eq!(validate_utf8_payload(b"12345", 4), None);
        assert_eq!(validate_utf8_payload(&[0xFF, 0xFE], 16), None);

        let wide: Vec<u16> = r"C:\Temp\Profile\".encode_utf16().collect();
        assert_eq!(
            normalize_profile_key(&wide),
            Some(r"c:\temp\profile".to_owned())
        );
        assert_eq!(normalize_profile_key(&[]), None);
        assert_eq!(normalize_profile_key(&[b'\\' as u16]), None);
        assert_eq!(normalize_profile_key(&[b'a' as u16, 0, b'b' as u16]), None);
    }

    #[test]
    fn handle_table_supports_simultaneous_windows_and_monotonic_recreation() {
        let mut table: HandleTable<&str> = HandleTable::new();
        let tab = table.alloc_id().unwrap();
        let full = table.alloc_id().unwrap();
        assert_eq!(tab, 1);
        assert_eq!(full, 2);
        table.insert(tab, "profile-a");
        table.insert(full, "profile-a");
        assert_eq!(table.len(), 2);

        // Unload full while tab stays alive on the same profile.
        assert_eq!(table.remove(full), Some("profile-a"));
        assert!(table.any(|p| *p == "profile-a"));
        assert_eq!(table.remove(full), None);

        // Recreate full gets a strictly monotonic new ID (never reuses 2).
        let full2 = table.alloc_id().unwrap();
        assert_eq!(full2, 3);
        table.insert(full2, "profile-a");
        assert_eq!(table.get(tab), Some(&"profile-a"));
        assert_eq!(table.get(full2), Some(&"profile-a"));

        // Close both releases the last reference to profile-a.
        assert_eq!(table.remove(tab), Some("profile-a"));
        assert_eq!(table.remove(full2), Some("profile-a"));
        assert!(!table.any(|p| *p == "profile-a"));
    }
}
