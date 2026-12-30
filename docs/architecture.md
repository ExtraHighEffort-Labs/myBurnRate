# Architecture

This page is for people who want to change the code. It explains how data moves through the app and which rules a change must keep.

myBurnRate has two parts. A local service reads usage files, stores usage in SQLite and answers requests on `127.0.0.1:17331`. A desktop window shows the results. The Python package is `spend_app`, and the command is `burnrate`. The app is never between a coding tool and its provider.

## How data moves

![Local records and optional APIs feed the collector. SQLite stores usage locally, and the desktop reads the results through the loopback API.](images/architecture.svg)

<details>
<summary>The same diagram as text</summary>

```text
  Coding tools (Codex, Claude Code, OpenCode, Grok Build, ...)
        │  keep talking to their providers as usual
        ▼
  Their local files                  Provider APIs
  JSONL, SQLite, logs                plan limits, balances, billing
        │  read-only                       │  HTTPS
        ▼                                  ▼
  Adapters  →  persist_rows()  →  PricingEngine (pricing/*.yaml, price feed)
        │
        ▼
  SQLite in the data folder
        │
        ▼
  FastAPI service on 127.0.0.1:17331
        │
        ▼
  Desktop window and mini monitor
```

</details>

The data folder is `%LOCALAPPDATA%\BURNRATE` on Windows and `~/.local/share/BURNRATE` on Linux. `BURNRATE_DEV=1` keeps data inside the repository instead.

## Where to look

| Part | Code |
| --- | --- |
| Reading a tool's files | `spend_app/adapters/`, one reader per source |
| Schedule | `scheduler.py`, `collector.py`, `cadence.py` |
| Plan limits | `limits.py`, `quotas.py`. Allowed addresses are in `integration_policy.py` |
| Prices | `pricing/`, `pricing.py`, `price_feed.py` |
| Database, migrations, backups | `db.py`, `db_recovery.py` |
| Totals and reports | `aggregate.py`, `usage_rollup.py` |
| Forecasts | `capacity_forecast.py` |
| API | `service.py`, `api.py`, `product_api.py` |
| Window and mini monitor | `spend_app/wealthfront/`, `wealthfront_window.py`, `tab_window.py` |
| Page inside the window | `spend_app/ui/`, built into `wealthfront_ui.html` |
| Sync | `sync.py`, `machine_data.py`, `spend_app/cloud/` |

"Wealthfront" is an old internal name for the desktop design. It has nothing to do with the company of that name.

## Schedule

| Job | How often |
| --- | --- |
| Read local files | Every 15 seconds. A source with no new data for 10 minutes is read once a minute, and after a day every 5 minutes |
| Look for running sessions | Every 4 seconds |
| Codex limits (local files) | Every 15 seconds |
| Z.AI, OpenCode Go, Muse and Grok Build limits | Every 30 seconds in use, otherwise every 5 minutes |
| OpenRouter and DeepSeek balances | Every 60 seconds in use, otherwise every 5 minutes |
| Claude Code limits (local files, Traycer) | Every 90 seconds in use, otherwise every 5 minutes |
| Antigravity limits | Every 5 minutes |
| OpenAI and Anthropic organization usage | Every 15 minutes, looking back 7 days |

- Limit checks slow down after errors and when a provider answers `429`.
- Sources are read one after another. A failure in one does not stop the others.
- On Windows, the app asks the system whether a Codex or Claude Code folder changed. If nothing did, it reads that folder once a minute. This is only a hint. The regular pass still runs, so a missed signal does not lose data.
- The first pass after start and **Refresh now** read every source.

## API

The page and the mini monitor use this API. It is not a stable public interface.

| Path | What it returns |
| --- | --- |
| `GET /healthz` | Whether the service runs |
| `GET /api/spend/hud` | Limits, forecasts and running sessions |
| `GET /api/spend/hud/usage` | Usage in the open limit windows |
| `GET /api/spend/usage` | A usage report for `today`, `week`, `month` or `all` |
| `GET /api/spend/workloads` | Owner-scoped planner inputs, efficiency comparisons, activity cells, completed weeks or subscription calendar |
| `GET /api/spend/summary` | Totals for a time range |
| `GET /api/spend/entity` | Details for one tool or model |
| `GET /api/spend/changes` | `today`, `week` or `month` so far against the same elapsed time before it: totals, rankings, usage and price split, late uploads |
| `GET /api/spend/freshness`, `/health`, `/coverage` | How fresh and complete the data is |
| `GET /api/spend/limits` | Saved limit readings. `POST /api/spend/quotas/refresh` asks for new ones |
| `GET /api/subscriptions/value` | Plan prices compared with usage |
| `GET /api/attention` | Problems the user should know about |
| `/api/connections*`, `/api/auth*`, `/api/sync*`, `/api/machines*` | Sources, sign-in, sync and computers |

Except for `/healthz` and `/api/hub/info`, requests need the installation's key. Reads return saved data. They never wait for a provider. The service sends no web pages.

On a computer connected to a hub, the window shows the last answer from the hub for up to 5 minutes while it fetches a new one. A slow hub does not block the window.

## Workload reports

The desktop uses the existing native bridge and local API. The server reads one SQLite snapshot and an immutable pricing snapshot. `workload_history.py` groups canonical priced and unpriced events in revision-aware slices. Shared identities still use whole-range reconciliation. The cache has a separate size budget. Token heatmaps group ordinary usage in SQLite and fall back to Python counters on integer overflow. Reports that need API value stream ordinary priced rows into counters. Each request selects its own context tier before integer token counts are combined by rate card, UTC hour and tier. The regular pricing engine then values each group. Mid-hour rate changes, invalid counters and inexact arithmetic fall back to per-request processing. The planner retains ingestion times and the earliest poll of each meter observation for chronological validation even when it skips API valuation. A pending weekly read is shared only within the same week, computer and account view. `workload_reports.py` and `workload_limits.py` produce the [five reports](workloads.md). Their inputs are bounded by date and scope. The map sends opaque filter values. The server does not receive preset names or workload classifications.

The hub uses the same read and the cloud handler resolves the requesting account first. A machine credential cannot read the combined report. When the selected hub is unavailable, only the local computer can supply history. Account-wide capacity and plan data stay unavailable. Existing push records and database schema versions are unchanged.

The desktop calls the pure `scenario` and `estimate` functions in `workload_forecast.py`. The request fields are `provider`, `model`, `effort`, `kind`, `agents` and `minutes`. Optional fields are `context` (auto, fresh or continuing), `layout` (independent or coordinated) and `workerPct` (integer 1–100, default 100). The count includes the coordinator. A future codeQomposer caller can provide `kind=swarm` through the same contract. There is no launcher, background inference or dependency on that project. `workload_desktop.py` isolates manual session labels, presets and confirmed runs by connection in the existing atomic desktop preferences. The report endpoint has no write path. Explicit roles follow the existing local agent metadata path. The owner report can carry a hashed session key and an explicit role category after the original six sample fields. Older reports without these fields stay usable. Local label corrections override tool categories on the desktop. Hints require agreement among distinct user-labeled sessions and cannot train a forecast.

The planner can append aggregate phase, concurrency, token mix and first-hour statistics after the session hash and role. `workload_live.py` reads activity in a half-open UTC interval using the existing workload slices. The desktop supplies `since` in epoch microseconds from its scoped pending run. `monitor=1` skips the 28-day model history. The service returns bounded per-tool and model counters, with no session identifiers in the progress report. The desktop checks connection identity and view epoch and fits the results to its local plan. Pending numeric trajectories are removed on finish or discard. The three in-memory update checkpoints are scoped to the connection, view and run.

`workload_learning.py` fits bounded, deterministic numerical models from past usage. It includes median regression, gradient-boosted stumps, a weighted median, nearest neighbors, nonnegative token mix regression and a past-error-weighted ensemble. It has no external dependencies or persistent model files. `workload_replay.py` evaluates ordered, anonymous histories by series, with independent launch and progress scores, range widths, and hypothetical headroom tests. Supply only observations available at each checkpoint. Simulated limits cannot certify real exhaustion behavior.

## Database

Usage records, never prompts or keys. [Privacy](privacy.md#what-it-saves) lists what is stored for people who do not read code.

| Table | Contents |
| --- | --- |
| `usage_events` | One row per priced model call: source, tool, model, UTC time, IDs, project name, tokens, reported and calculated cost |
| `unpriced_usage_events` | The same for calls without a price or with missing token counts |
| `provider_cost_buckets` | Billing data from OpenAI and Anthropic organizations |
| `sessions` | Session ID, tool, model, project name, start and end |
| `usage_keys` | Known IDs, so a call is not counted twice |
| `usage_cache_revisions` | A revision per hour, raised when usage in that hour changes |
| `usage_changes` | Changes still to be sent to a hub |
| `quotas`, `quota_pace_samples` | Limit readings |
| `balance_samples` | Prepaid balances |
| `agent_runs` | Running sessions, with a fixed label or a name the person typed |
| `ingest_runs` | Result of each read, with secrets removed from errors |
| `subscriptions`, `subscription_daily_costs` | Plans and their cost per day |
| `pricing_gaps`, `coverage_gap_events` | What is missing a price or token counts |

A hub also keeps one `late_uploads.v1:<computer>` record per computer in `app_meta`: for each usage day (UTC) of the last 70 days, how many new requests and tokens arrived more than 24 hours after use, and when. It is written in the same transaction as the push. A row sent again, corrected or replaced by the same usage from another tool is not counted again. Usage from before the computer joined is not counted, because that is its history. The record only explains a change. No total is read from it.

Backups use SQLite's online backup. See [backup and restore](troubleshooting.md#backup-and-restore).

## Rules a change must keep

### Reading

- Open other tools' databases with `mode=ro` and `PRAGMA query_only=ON`. Never write to their files.
- Requests with a key go only to addresses in `integration_policy.py`, with `trust_env=False`.
- Remove secrets from errors before saving them.
- Report each source as `exact`, `derived`, `partial` or `unavailable`. Do not add provider checks to the totals code.
- Reading the same file twice must not change a total. Codex files are read from where the last read stopped, but only after checking that the earlier part has not changed. If it has, the whole file is read again.

### Counting activity

- `usageRowsChanged` counts local usage rows added, corrected or deleted in a pass. Only this decides whether a source is active.
- `repricedEvents` counts old rows that got a price. Repricing must not make a source look active.
- `eventsWritten` is an older field that includes both.

### Database

- A migration keeps existing usage. An older app must refuse to write to a newer database.
- Common source names in `usage_keys` are stored as one-byte codes. The list of codes only grows. Never reuse or reorder one.
- While a database is being created, its lock file holds a temporary identity. A restart continues only if that identity and the tables match.
- Before a damaged database is replaced, the app writes a `.restoring` file with the old and new identities. If it is interrupted, it either keeps the finished replacement or puts the original back. If a backup it needs is missing, it stops and leaves everything in place.
- Reopening a known database never creates an empty one.

### Reports

- Reports are cached per time slice, and each slice depends on the hour revisions, the price list, the computer and the time zone. A correction that moves a call must raise the revision of both hours.
- Use `upsert_usage_event` or `upsert_unpriced_event` for corrections. External `INSERT OR REPLACE` with recursive triggers disabled is unsupported. Moving a call this way can leave the old hour cached and count the call twice.
- Recent usage is cached by hour. Older usage is grouped into six hours, days and then weeks. A range that starts inside a group is split at that hour.
- A priced row wins over an unpriced copy with the same ID.
- If one amount is unknown, the average in dollars is unavailable. Token counts continue.

### Sync

- Changes are sent from a journal, so sending them twice is safe.
- Only the allowed fields leave the computer. Running sessions always carry a fixed label.

For Cloud mode, see [running a multi-user server](cloud-deployment.md). For the Windows start-up scripts, see [Contributing](../CONTRIBUTING.md#development-setup).
