# BURNRATE 0.6.33

- **Automatic sync recovery after reconnects:** spokes now clear `hub_unreachable` backoff as soon as any live hub read succeeds (`200 OK`) instead of staying stuck on a 4–15 minute retry countdown after Tailscale or Wi-Fi comes back, while preserving credential-rejection circuits and rate-limit backoffs. Hub HTTP clients also fail fast on dead TCP routes (`5s` connect cap) without cutting read timeouts.
- **Aligned offline fallback without contradictory banners:** `/api/spend/usage` and `/api/spend/summary` now expire stale hub cache fallbacks on the same 5-minute window as `/api/spend/hud`, eliminating the green `Live` + `"Could not refresh limits"` mismatch when offline.
- **Clearer sync diagnostics:** spoke sync failures now emit redacted diagnostic warnings to `dashboard.log`, and the notice banner distinguishes `"Hub sync failed"` from `"Could not reach the hub"`.

No database migration or re-pairing is required.
