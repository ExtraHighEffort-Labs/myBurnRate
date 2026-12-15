# BURNRATE 0.6.32

- **Multi-computer Claude quota freshness:** synced quota origins now collapse per machine instead of keeping retired collectors (such as legacy `claude_desktop_history`) alive as separate origins, and undated synced Claude readings older than 7 days expire automatically. Idle computers can no longer override a live computer's fresher Claude quota reading on the hub.
- **Faster large Codex session ingest without SQLite lock contention:** replaced the quadratic counter-interval overlap check with an indexed O(log N) check, raised the incremental Codex append cursor limit from 16,384 to 131,072 events for long-running sessions, and switched local HUD quota overlays to read-only connections.

No database migration or re-pairing is required.
