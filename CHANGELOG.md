# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This project is licensed under Apache-2.0.

## [Unreleased]

## [0.7.1] - 2027-01-01

### Changed

- **Spend** puts the model comparisons in one list. See input and output rates and your previous results for this view. Use **Adjust** to compare part of one model’s workload. Simulated amounts sit beside their originals.
- Spend keeps comparisons through a refresh when usage is unchanged. The chart labels the time interval and peak. The filters have their own row and the reports are below the breakdown.
- In Settings lists, press a letter to jump to an option, Home or End to reach the first or last option, and Tab to leave the list.
- Included the dated OpenRouter prices already published in the price feed for seven models.

## [0.7.0] - 2026-12-30

### Changed

- **Overview** and the **mini monitor** read less history to refresh limits and forecasts. The Windows app checks transparency less often when both windows are hidden. The app waits until **Spend** is visible to prepare previews for other date ranges.
- **Spend** reuses calculations for unchanged requests in the current hour. Personal **Run history**, **What changed** and workload reports can reuse earlier results. Heatmaps spend less time formatting repeated labels.
- **Plan a workload** reuses past observations when you edit an estimate. **Plans** skips reading reset history when no plan needs it. Background alert checks look for an alternative tool only when a notification needs a suggestion.
- **Settings → Sources** does fewer checks for matching profiles and recent activity. Checking for active Codex sessions takes less work on computers with many completed runs.
- Large syncs skip repeated reads of limits and running sessions once the hub has accepted them. Computers showing a saved hub report can add local limits faster. Multi-user servers reuse common calculations within each report refresh.
- **Today** and **Week** skip old billing records when refreshing usage. Background maintenance rechecks less of an unchanged sync journal. A first pass through a large journal can take longer.
- The offline price list includes 18 dated OpenRouter entries from the live feed. Earlier prices remain available.
- **Grok Build** reads large logs in smaller pieces to reduce peak memory use. Imports of older **Traycer** chats can reuse unchanged entries as new chats arrive.

### Fixed

- Usage reports now check the database and its change tracking before reusing historical calculations after a restore.
- The mini monitor keeps track of the selected computer if a refresh fails and stops showing yesterday's spend as today's after midnight.
- A scan of older Traycer chats now picks up corrections even when the chat's sequence number stays the same. If a Grok Build log changes while myBurnRate reads it, the next scan can pick up the change.

## [0.6.49] - 2026-12-28

### Fixed

- Spend keeps the original value of requests already on the selected model. When switching models, the preview prices each request using its prompt length, cache reads, cache writes and output. Each chart interval now shows its own change.
- If a sync server cannot price individual requests, Spend keeps the original figures visible and explains why the comparison is unavailable.

## [0.6.48] - 2026-12-28

### Added

- Plans now shows period fees, provider matches and the cost of ended plans. Settings adds editable presets, overlap review and bulk actions with a cost preview. You can exclude mistaken entries from all totals and restore them later. These controls affect only the tracker.
- A change of name or price can start on a chosen date. Corrections to existing terms show the cost before and after the change.

### Fixed

- Recognizable Custom plans and provider aliases now match their recorded usage, including Antigravity, Muse Code and GitHub Copilot. Reports count shared usage once across profiles and computers and include earlier prices in the selected period.
- Repeating setup no longer creates an extra copy of the same plan. Plan history transfers preserve exclusions and keep separately named personal and work entries distinct.

## [0.6.47] - 2026-12-28

### Fixed

- The release workflow now gathers the signed Windows installer alongside the Python packages. This is the first desktop download with the changes listed under 0.6.46. The 0.6.46 build stopped before the desktop files were published.

## [0.6.46] - 2026-12-28

### Changed

- The Windows installer and portable app use a native WebView2 renderer and Win32 tray. The compact tab loads when needed. After both windows stay hidden in the tray for 30 seconds, the app can release WebView2 while collection continues.
- The Windows background service loads dashboard routes on demand. The collector skips more unchanged files and batches database writes and reconciliation without changing the database format.

## [0.6.45] - 2026-12-27

### Added

- **Plan a workload** on Overview estimates how much allowance a task might use based on recent activity. Choose a model, reasoning effort, agent count and duration. Track a run and confirm the outcome to improve future estimates on this computer.
- Compare agent usage, find peak hours, review a week and check upcoming plan renewals and allowance resets.

### Changed

- OpenRouter price updates now wait for stable readings and drop outdated cache discounts.

## [0.6.44] - 2026-12-24

### Added

- **What's included?** on Spend lists what a total may be missing: models without a price, incomplete token counts, computers that are offline, tools that could not be read and usage waiting to sync. Each has its own button where the app can help. It covers recorded usage only, so it never calls a total complete.
- **What changed** compares today, the last 7 days or this month so far with the same length of time before it. It shows which projects, tools and models moved, and keeps a provider's price change apart from more or less usage. There is no percentage when the earlier period is missing or only partly priced.
- **Late usage is marked.** When a computer sends usage more than a day late, **What changed** says so. It still counts on the day it was used. Your sync server needs this version, and it starts with usage received after the update.
- **Monthly usage targets.** Open a project in Spend and choose an API value for one month. You see how much is used and an estimate for the end of the month, and get one notification at the early warning and one at 100%. A target is not a spending limit. It is saved on the computer where you set it.
- **Try another price** in a plan's card shows what a different monthly fee would mean for the same usage, and the highest fee that costs no more than API prices. It saves nothing. It does not know the other plan's limits, and it gives no conclusion when something is missing.
- **No price saved** in Plans lists tools with API value but no plan price.
- **What works with each tool** in **Settings → Sources** and in setup lists usage, API value, limits, balance and what each tool needs. Search it by name or by a related name, such as GLM. Cursor, the xAI API and Requesty are listed as not supported. The tables in the README and on the providers page come from the same list.

### Fixed

- **Tools without limits no longer promise them.** The details of a source said that every tool gives usage and limits. GitHub Copilot CLI, Qoder, MiniMax Agent and Traycer give usage only.

## [0.6.43] - 2026-12-23

### Added

- **A calmer first start.** Setup lists only the tools it found, reads each limit, and stays until you choose Done. If it finds none, you can check again, choose a folder or open sample data.
- **Sample data** opens from setup. The installer also adds **myBurnRate (sample data)** to the Start menu. An update inside the app does not add it.
- **Switches** in **Settings → Sources** for the `agy` and Traycer commands. Up to 0.6.42 the app started them when they were installed, and Settings had no switch for them.
- **A clear message when Microsoft Edge WebView2 is missing**, with a link to get it and a button for the basic window. An empty window opened before.
- The Windows app includes the licences of everything it contains, in `THIRD_PARTY_LICENSES.txt`.

### Fixed

- **Uninstalling and installing again works on slow computers.** The uninstaller could leave files behind that Windows still held, and the next installation was refused.
- **The first window fits small screens.** On a screen 768 pixels high, the tabs at the bottom were hidden under the taskbar.
- **The Linux guide works on Ubuntu 26.04,** which no longer offers Python 3.12. It shows how to install with uv.
- **Codex in VS Code is counted.** The extension reports its own name, and myBurnRate skipped it, so none of that work was in your numbers. Codex's app server, MCP server and Python SDK were skipped too. The first start after this update reads your Codex files once more to add it.
- **The request that shortens a long Codex thread is counted.** Codex sends one when a thread gets too long. Its tokens are in the session file but not in the thread's running total, which was all myBurnRate read. OpenCode 2 does the same, and that request is counted too. Claude Code does not save the usage of its own request of this kind, so that one is still missing. [What is not counted](docs/providers.md#usage-that-is-not-counted)
- **Codex sessions that are left out are shown.** Sessions started by Traycer, or by an app myBurnRate does not know, are not read from Codex's files. **Settings → Sources** now says how many there are and why.
- **A source you turn off stays off.** It came back on when the background service was restarted from the app or by an update.
- **With several computers,** one where a plan check is off no longer hides the limit that another one reads. The server needs this version too.
- **Check for updates is honest when it is off.** With update checks turned off it said that you were up to date.
- **Uninstalling with "Also delete my data" removes your saved keys and sign-ins.** It left them in Windows Credential Manager.
- **Session names are no longer stored.** Codex, Claude Code, ZCode and Antigravity can name a session after your first prompt, and myBurnRate saved that name in its database on your computer. It now saves the tool's name, or a name you typed yourself in Grok Build or Traycer. The first check after this update clears the saved names. The five newest automatic backups can still hold them until newer ones replace them.
- **Errors say what happened and what to do.** A setup check that fails gives its reason and a way to try again. If the background service cannot start, you get Restart and Open logs folder. If a damaged database had to be replaced, the app says so once.
- **Nothing is shown before it is measured.** `$0.00`, "Live" and "1.0x" no longer appear while there is no usage.
- **A download that is cut off** says that the connection was lost. It was reported as a file that failed its check.
- **Notifications** carry the name, icon and logo of myBurnRate, and are a title and one short line. Windows showed them as Windows PowerShell.
- **The background service uses far less of your processor and disk on busy days.** It remembered its place in only 12 large Claude Code sessions, and every sub-agent writes a session of its own. With more than 12 active, it read the others from the start every 15 seconds. It now continues up to 64 where it stopped, lists only the folders that changed, and repeats its start-up checks less often.
- **The background service uses about half the memory on a busy day.** To show today's total, the sidebar kept up to 24,000 of the day's replies in memory. It now adds up the hourly totals that the other pages already use, so it refreshes faster too. With 400,000 made-up replies, 25,000 of them today, the service went from 196 to 90 MB.
- **A Claude Code reply that was still being written is not lost.** If the app read a long session's file at the exact moment a line was half written, that reply could stay missing. The app now reads the file again.
- **Opening Qoder without sending anything** no longer brings up "Qoder isn't being recorded".
- **Done in setup** keeps the computer name you chose when you signed in. It put the Windows name back.
- **Changing your plan** ends the old plan's 5-hour limit at once. A Claude limit stayed for up to five hours after a move to Ultra, and Codex reported a limit it no longer had as stuck.
- **The app opens** even when another window is called BURNRATE or myBurnRate, such as an open folder.
- **Codex's 5-hour limit** is read on plans that have one, such as ChatGPT Plus. Only the weekly limit was read, so Codex could be suggested as the backup while its 5-hour window was full. Plans with only a weekly limit look the same as before.
- **Claude Ultra accounts without a 5-hour limit** get a full forecast. The missing window was treated as one that could not be read, so Claude's forecast stayed unknown.
- **Plan names** come from the plan you recorded or from what the tool reports. Cards said "Claude Max", "ChatGPT Pro" and "SuperGrok Heavy" for everyone. If neither is known, no plan is named.
- **Plan prices** suggested during setup match today's: Claude Ultra (was Max 20x) and Max, ChatGPT Pro 100, 200 and 500, Google AI Ultra 5x and 20x, Grok and Z.AI. A plan sold at several prices asks for yours. Plans you already saved do not change.
- **Models with several prompt-length prices** are valued at the tier each request reaches. Qwen3 Coder Flash, Qwen3.7 Flash and four Gemini models on OpenRouter charged long prompts at the short-prompt price or stayed unpriced. ([#23](https://github.com/ExtraHighEffort/myBurnRate/issues/23))
- **Models that bill only their input** (ScaleDown Summarize and Extract) have a price. Their free output shows as `$0`, not as missing.
- **Codex Auto-review** was valued about 12 times too high from July 30, 2026, when OpenAI moved it from GPT-5.4 to GPT-5.6 Luna.
- **Older history has a value.** Cards of GPT-5 to GPT-5.4, Gemini, Grok, GLM and DeepSeek models started months after the models did, so earlier usage showed `—`.
- **Fast mode is in the value.** Claude Code's Fast mode and US-only requests, and Fast, Ultrafast and Flex in Codex 0.144.0 and later, use the price the provider publishes for them. They were valued at the Standard price, which was 2 to 6 times too low for the fast ones. They have their own line, such as **GPT-6.2 Sol Fast**. Codex does not write down [every speed](docs/pricing.md#what-the-value-leaves-out). Your totals can go up after this update, because the app reads your Claude Code and Codex files once more.
- **DeepSeek on Chinese public holidays** has no busy hours, as DeepSeek's page says since September 2026. Weekday holidays from September 25 to October 7 were valued at twice the right price in those hours. The holidays of 2027 are in, starting with January 1.
- **Gemini 3.8 Flash in old Cursor backups** costs $3.75 for output from October 14, 2026. It was valued at $3.50, which was too low.
- **Dated price changes:** Claude Sonnet 5.5 cache reads before October 7, the last day of the GPT-5.6 Sol promotion, GPT-6 Rosalind's launch price and Google's replacement of Gemini 2.5 Pro, 3.5 Flash and 3.7 Flash.
- **OpenCode** usage of Claude 4.x, Gemini and several OpenAI models finds its price. Models many hosts serve, such as Kimi K3, take OpenCode's own list price instead of OpenRouter's cheapest host.
- A model without a cache discount is charged the input price for cached input. It was counted as free.
- The sample data's Spend chart shows your own clock. Its hours were in UTC.

### Changed

- **A new installation asks before it uses another tool's sign-in or command.** The plan checks for Z.AI, OpenCode Go, Muse, `agy` and Traycer started seconds after the first start, before setup was finished. Setup now asks once, with one button for yes and one for no. Until you say yes, no sign-in is read for them, no command runs and nothing is sent. **If you update, nothing changes:** what was on stays on. Limits that Claude Code, Codex and Grok save on your computer appear without a question. On Linux, a new installation makes these checks only if you [set a variable](docs/configuration.md#limits-and-accounts).
- **The app is called myBurnRate everywhere you see it.** Windows, notifications and the tray still said BURNRATE. Folders, settings and the `burnrate` command keep their names, so nothing moves.
- **Hub owners: update the hub before your other computers.** An updated computer sends Fast usage under its own name, such as GPT-6.2 Sol Fast. An older hub has no price for it and shows `—` until you update the hub. No usage is lost.
- **Hub owners:** the maintainer's own server check is no longer built in. If you run a check before a hub restarts, set `BURNRATE_HUB_PREFLIGHT` to its path or pass `--preflight`. `scripts/deploy-prod.ps1 -DeployHub` now needs `-HubHost`.
- myBurnRate Cloud is offered only when its address is set or an account already exists. Self-hosted sync has not changed.
- The live feed waits a day before it applies a changed OpenRouter price, so a host that comes and goes no longer moves it. It also checks Isoquant and OpenCode Zen.
- **Quit** says what it does: it closes the window and the tray icon, and usage and alerts keep running in the background. [How to stop them](docs/troubleshooting.md#stop-the-background-service)
- [Pricing](docs/pricing.md#what-the-value-leaves-out) lists what the value leaves out, such as batch discounts, and [which prices rest on an assumption](docs/pricing.md#prices-that-rest-on-an-assumption).
- **Inception Mercury** has no price after December 28, 2026, the last day of its API. Usage until then keeps its value.
- Ultrafast for GPT-6.2 Astra and Sol goes from 3 to 6 times the Standard price on March 1, 2027, when OpenAI's promotion ends.

### Removed

- **macOS is no longer supported.** It had a basic window from the Python package. Version 0.6.42 was the last one tested on a Mac. Your data stays in `~/.local/share/BURNRATE` until you [remove it](docs/install.md#uninstall).

## [0.6.42] - 2026-12-22

### Changed

- The Windows installer and desktop updater recognize older release links without storing the retired account name. Downloads still use the supported repositories and the same pinned update key.
- The Hub deployment helper checks the registry namespace before updating image references. Test accounts and paths use fictional data.

## [0.6.41] - 2026-12-22

### Changed

- Windows installers and managed Python desktops can update from ExtraHighEffort Labs. Until the new feed exists, the app checks the current release repository. Signature, checksum, size, publisher and version checks still apply.
- Live prices prefer the organization feed. Each source uses its own cache validator.
- Desktop release links open the repository that hosts the download.

## [0.6.40] - 2026-12-22

- **Claude Code** now recovers token counts when a copied session reports zeros but preserves a matching, detailed usage record. Each request counts once. BURNRATE rechecks available transcripts on the next scan.
- **Spend** explains when incomplete token counts prevent a subtotal from including every event.
- **Windows updates** and live prices use the new GitHub address. The updater also recognizes older release manifests and still verifies each download.

## [0.6.39] - 2026-12-21

- **Overview** is redesigned around one question: when does your main tool run out, and what covers the gap? A sentence answers it, a pace dial tests working slower or faster, and one tap previews a backup. The next tools share a 4-hour, 36-hour or 7-day clock, and every other tool sits in a grid below with what it has left. The **At risk** and **In use** filters are gone.
- **Spend** adds **What if one model did it all?**, which prices the same tokens at another model's list price, and lists of projects and single runs.
- **Plans** compares each plan with its usage over a period of its own, and **Simulate** tries pausing plans: what you would save and which backups you would lose.
- **Wider windows** show two or three views side by side.
- **Mini monitor** names one tool with its time left or return time, and its backup on hover.
- **Look and feel**: flat single-colour windows, tighter spacing, larger small text, the Inter and Manrope fonts and a calmer Glass mode. Tool cards, search (Ctrl+K) and the **…** menu open over the view you are in.
- **Live prices** keep rate cards current between releases. The app checks for new models and price changes every 15 minutes, applies them to recorded usage and shows the time of the last check in Diagnostics. `BURNRATE_NO_PRICE_FEED=1` turns this off.
- **Rate cards** cover Claude Opus 5.6 and Sonnet 5.6, 15 more OpenAI models, 13 OpenCode Go models, 10 Z.AI models and 196 more OpenRouter models. Long-context rates now apply to GPT-6 Cyber, GPT-6 Rosalind and GPT-6.2 Astra Law.
- **Plans & Value** uses current rate cards for past usage, as the other screens do, and counts a record once when it is stored as both priced and unpriced.
- **Plan advice** no longer calls a plan idle when only its 5-hour window is empty, or underused when the usage is in a second profile.
- **Floating HUD and share card** leave out organization admin usage, matching the desktop totals.
- **Log readers** keep going after a malformed record or file. Codex usage is no longer lost when its counter restarts or the computer's clock steps back.
- **Hub sync** no longer stops on one record with a very long name or an impossible count, and dashboard reads no longer cancel the wait between failed uploads.
- **Dismissed plan suggestions** stay dismissed.
- **Overview** shows the real age of its figures when the tracker stops, and keeps the selected range's total while you drag a card or return from a detail page. Removing the computer you are viewing returns to All computers.
- **Settings menus** stay open during a background refresh and close when you tab past them. The pill's limit list keeps its place while figures update.

## [0.6.38] - 2026-12-19

- Fixed a spike in cached tokens and API-equivalent value when a forked Codex conversation inherited usage from its parent. The desktop corrects affected entries when it rereads the original session logs.

## [0.6.37] - 2026-12-17

- **Cloud usage** now shares one download per minute across Overview, standard Spend ranges and the tray for the selected computer scope. Cloud updates totals in the background and recalculates affected history when records arrive late or change.
- **Time ranges** can appear immediately when you switch between prepared views. The desktop checks for a fresh reading and clears saved views when the account changes.
- **History sync** avoids repeated database scans during large imports. The desktop shows 1,000+ pending events while a large backlog clears.
- **Migrated computers** no longer renew their device keys on every Cloud sync. This fixes interruptions while loading usage.
- **OpenCode Go** includes pricing for DeepSeek V4.1 Flash Fast, including weekday peak hours.

## [0.6.36] - 2026-12-17

- **Time ranges** now save correctly in the Windows app. The same fix restores requests for Spend summaries and model or tool details.
- **Sign-in** renews automatically on active desktops before a session expires. Temporary network failures during renewal leave the existing session available for retry.
- **Trusted computers** can stay signed in while active when the server administrator enables this option. Password sessions on those computers expire after 90 days of inactivity. Other sessions keep their existing limits.

## [0.6.35] - 2026-12-15

### Fixed

- **Plan comparisons** in Plans and Manage Plans now use the same paid dates and token prices. Turning off a source keeps its recorded history, and a free plan no longer hides a paid plan's comparison.
- **Plan editing** keeps drafts when switching settings tabs. Quick Plan protects the price during a save, ignores late replies and avoids creating a duplicate record when you retry a lost confirmation in the same session. Suggested plans use the configured time zone for the start of the month.
- **Settings and alerts** preserve your latest selection when saves overlap, report failed changes and let you retry. This includes tool switches, plan alerts, Quick Peek and the floating pill.
- **Tool scans** recover after interrupted checks, ignore failures from earlier runs and pause progress requests while the panel is closed.
- **Usage and navigation** improve chart labels, provider dragging, cached readings and consistency between the desktop, weekly summaries and Spend.

## [0.6.34] - 2026-12-15

### Fixed

- **Provider reordering** keeps the list still while you drag. The card follows the pointer and a marker shows where it will land. Cancelling leaves the order unchanged, and refreshes preserve your saved order.
- **Usage and costs** now agree across Overview, Spend and weekly cards for Grok Build, Traycer and OpenCode. Charts distinguish missing prices and cache data from measured zeroes. Plan comparisons use the selected period and the cost accrued for each tool.
- **Offline readings** distinguish cached data from local activity and keep the selected computer's usage separate from account totals. Failed refreshes show when the last reading arrived.
- **Navigation and sharing** preserve the selected period and scroll position when returning to Spend. Sharing skips unavailable readings and keeps large totals legible.

## [0.6.33] - 2026-12-15

### Fixed

- **Spoke sync recovery after hub/Tailscale reconnects (`spend_app/sync_backoff.py`, `spend_app/sync.py`):** automatically clear an active `hub_unreachable` backoff as soon as any live hub read succeeds with HTTP `200 OK` (while strictly preserving `hub_rejected` circuits and `sync_failed` / `Retry-After` backoffs), so spokes recover on the next 15-second tick instead of staying stuck on a 4–15 minute retry timer; cap hub HTTP client TCP connect timeouts at 5 seconds without cutting read timeouts on connected responses.
- **Usage and HUD offline fallback alignment (`spend_app/api.py`, `spend_app/sync.py`):** bound stale hub cache fallback on `/api/spend/usage` and `/api/spend/summary` to `HUD_HUB_STALE_SECONDS` (5 minutes) to match `/api/spend/hud`, preventing the contradictory green `Live` badge alongside `"Could not refresh limits"` once a spoke has been offline for over 5 minutes.
- **Sync failure diagnostics and banner copy (`spend_app/setup_wizard.py`, `spend_app/ui/js/20_limits_cards.js`, `spend_app/wealthfront_ui.html`):** log safe non-secret spoke sync failure metadata (`code`, exception type, HTTP status) to `burnrate.sync`, and label non-transport `sync_failed` errors as `"Hub sync failed. Usage stays saved locally."` instead of `"Could not reach the hub"`.

## [0.6.32] - 2026-12-15

### Fixed

- **Multi-computer Claude quota freshness (`spend_app/codex_quota.py`, `spend_app/aggregate.py`, `spend_app/limits.py`, `spend_app/db.py`, `spend_app/sync.py`):** collapse synced quota origins to one per machine (`sync:<machine>`) across reads, limits, spoke export, and pruning so retired collectors (such as legacy `claude_desktop_history`) are superseded and pruned instead of disabling observation-time ranking; mask undated (`resets_at = NULL`) synced Claude rows older than 7 days on both hub and spoke so an idle or offline computer cannot hold an old reading over a live one.
- **Large Codex rollout SQLite write lock (`spend_app/adapters/event_identity.py`, `spend_app/adapters/codex_append.py`, `spend_app/sync.py`):** replace the O(N^2) interval overlap scan in `guard_counter_fragments()` with an indexed O(log N) overlap check, raise `codex_append._MAX_KEYS` from 16,384 to 131,072 so long active Codex sessions remain on incremental append reads, and open `_overlay_fresher_local_quotas()` read-only to prevent `database is locked` contention.

## [0.6.31] - 2026-12-14

### Added

- **GitHub Copilot CLI `mai-code-2` and `copilot-search-a` pricing (`pricing/copilot.yaml`):** added `copilot:mai-code-2` (`$0.50` input / `$0.025` cache read / `$2.50` output per MTok, matching Microsoft's published promotional rates and embedded `copilotUsage.totalNanoAiu`) and `copilot:copilot-search-a` (genuine `$0.00` internal Copilot Agent A search helper), display labels in `spend_app/aggregate.py`, and regression tests in `tests_spend/test_pricing.py`.
- **Isoquant `deepseek-v4.1-flash-1017-fast` pricing & reasoning tokens (`pricing/isoquant.yaml`, `spend_app/adapters/opencode_schema.py`):** added Isoquant's published rates (`$0.035` input / `$0.005` cache read / `$0.37` output per MTok, `effective_from: 2026-11-14T00:00:00Z`) and added `"isoquant"` to `SEPARATE_REASONING_PROVIDERS` so separately stored reasoning tokens are included in billed output.

## [0.6.30] - 2026-12-14

### Added

- **DeepSeek-V4.1-Flash-1214 pricing (`pricing/deepseek.yaml`, `pricing/openrouter.yaml`):** added official list rates (`$0.15` input / `$0.003` cache read / `$0.60` output per MTok, with DeepSeek's 2× peak-hour multiplier on direct/OpenCode aliases and OpenRouter's published card for `openrouter:deepseek/deepseek-v4.1-flash-1214`), display label in `spend_app/aggregate.py`, and regression coverage in `tests_spend/test_pricing.py`.

## [0.6.29] - 2026-12-12

### Fixed

- Plans now receives subscription prices with the usage totals. A failed Spend breakdown no longer hides those prices on updated hubs.
- Switching periods reuses recent quota and activity readings for up to 20 seconds while fetching the selected period. Saving a plan clears cached prices.

## [0.6.28] - 2026-12-12

### Changed

- Large active Codex logs can resume after the last complete record. The collector verifies the earlier bytes before processing new lines. A rewrite, truncation or ambiguous correction triggers a full replay.
- The collector checks older unpriced events in small batches after an upgrade or price change, preserving their order and original pricing dates.
- Quiet primary Codex and Claude folders with working Windows change notifications need fewer scans. Regular checks, manual refresh and sync continue.
- The hidden dashboard pauses its refresh timer and releases cached reports. The floating pill keeps only its most recent pending update. Windows uses WebView2’s low memory target when hidden and verifies suspension on older runtimes. Software rendering is the default unless you set `BURNRATE_WEBVIEW_GPU=1` or supply your own graphics switches.
- A later successful sync clears a stale connection error on the Cloud card. A failed sign-in still shows a warning. Error codes appear only once.

## [0.6.27] - 2026-12-12

### Changed

- Overview puts the period total and timeline above the quotas. Inspect intervals by value or tokens and narrow the list to providers at risk or in use. A wide window adds a second column and shortcuts to the top tools by measured tokens.
- Spend uses one searchable, sortable list of models at every size. Find usage without a price, switch between interval and cumulative totals and inspect both charts with the keyboard. Each main view remembers its scroll position.
- Opening a subtotal explains the pricing gap for the selected range. Refreshing pricing is a separate action. Diagnostics can filter local sources that need review over the last seven days.
- Change the comparison period from Plans. Find a provider or profile by name in a long source list. The search stays out of the way while editing.
- Compact windows keep the theme controls reachable. Charts, long names and screen reader tables stay inside the report. A failed computer or range change offers a retry without showing values from a different selection.
- Published rates and unpriced usage have distinct labels. A single-profile filter no longer includes other accounts. OpenCode Go usage stays separate from the OpenCode and ZCode plan comparison.

## [0.6.26] - Included in 0.6.27

### Changed

- Long-range reports process records in batches. A correction refreshes the affected time slices and leaves the rest available for reuse. Opening a model from Spend reuses matching account totals while preserving the selected computer and tool.
- Overview loads detailed analytics when needed for a filter, a custom range or an open tab. Quiet refreshes preserve keyboard focus, chart selection and scroll position. Diagnostics shares source counts across checks.
- The desktop, quota meters and weekly share card reuse settled counts. Recorded tokens without a known class contribute to quota totals. Usage at the start of a second stays in the correct day even when sources mix whole and fractional timestamps.
- Changes in supported local logs and databases can bring a quiet source forward to the next scheduled pass. Periodic collection continues independently. Optional summary preparation runs after sync.
- Schema 16 stores known source names in the identity table as one-byte codes. The upgrade preserves full digests and existing values and processes older keys in resumable batches. Older builds require the pre-upgrade backup for rollback.
- Local coverage counts a legacy staged copy only when no priced row has its ID. Repricing merges identical copies and protects conflicting observations. Unclassified tokens survive collection, sync and price updates until the source supplies a correction.
- Corrections and duplicate removals count as collection activity. Applying new prices to older records no longer marks an unrelated source active. Diagnostics breaks down Copilot and Qoder corrections and shows each source’s latest changed batch.
- Qoder combines matching list and billing records. Conflicts keep the billed amount unknown. The default Codex CLI backfill includes the same active and archived rollouts as scheduled collection.
- Large upgrade backups use a temporary verification cache. Removing the unused project index preserves all project names and releases pages for reuse.
- An interrupted first launch can resume a recognized partial schema. A collector waiting for a restore cannot create a blank database during the swap. Restarting after an interrupted restore preserves the original files until a replacement is verified.

## [0.6.25] - Included in 0.6.27

### Added

- Diagnostics shows local usage coverage for the last seven days, separating incomplete measurements from missing prices. The read-only `burnrate coverage` command previews pricing and supports selected Codex, Claude Code, Copilot and Qoder files.

### Changed

- Codex reads compressed JSONL rollouts in place and can reconcile them against plain copies. The GPT-6.3 Astra standard rate card starts on December 11, 2026.
- Copilot CLI and Qoder reconcile partial usage records by the identifiers the tool actually reports. Late identifiers and replayed files can refine an existing event without adding a second charge.
- Schema 15 retains reported and original Qoder credits and billing status separately from list value. Older rows with no billing evidence stay unknown.

## [0.6.24] - 2026-12-11

### Changed

- **Collection does far less work.** Each source now has its own cadence. Active sources run on every pass, sources used in the last 24 h every 60 s, and idle sources every 5 minutes; Refresh, "Check again" and saving a connection still run a source at once. Repeated no-op runs share one `ingest_runs` row. Quiet passes log at DEBUG, with one INFO summary every 15 minutes. Projected from a real 24 h: 63,360 → 10,791 source runs a day. An unchanged Claude scan uses a folder-listing cache and a path index, but every known transcript is still stat'ed each pass and every folder fully re-listed at least every 5 minutes: 917 ms → 82 ms on real history, with the same rows.
- **The database is smaller (schema 14).** `usage_keys` values are re-encoded in a compact lossless codec, in small steps after the upgrade. Then one verified backup and one VACUUM reclaim the space. The two per-session dedup families in `app_meta` are stored compressed, and identical writes are skipped. On a 748 MB real database: 546 MB afterwards (−27 %), with every value read back equal. Versions 0.6.23 and earlier refuse to open a schema-14 database.
- **A pass's status describes that pass.** A pass is `partial` only for a problem it met. Records a source can never read become a standing tally, shown in diagnostics and on the Settings source card. `claude_local` and `opencode_local` no longer report a permanent `partial`.
- **Read-only connections and the diagnostics `quick_check` wait up to 30 s** (were 15 s and 5 s), so they outlast the one-time reclaim pause.
- **Muse Spark 1.3 (from 2026-09-02) and Muse Wonder 1.0 (from 2026-10-12) are priced from their launch dates**, at the rates in Meta's official launch posts and pricing page. Usage already stored is repriced on the next collection pass. Muse Wonder Full has no published API price and stays unpriced.

### Added

- **Stall and folder-gone alerts.** A source whose files change while nothing is recorded, or whose data folder disappears, alerts once per episode through attention, a toast and Settings ("Not recording", "Folder gone"), under a new notification kind that is on by default.
- **Antigravity quota from the official CLI.** The Antigravity card, tab and HUD read the account quota (Gemini and Claude/GPT, weekly and five-hour) from `agy usage --json`, using the newest capable `agy` (1.5.28 or later) found on the machine. `agy` runs windowless, with auto-update off, from its own working folder, at most every 5 minutes. BURNRATE never reads, copies or passes an OAuth token file. When no capable `agy` is signed in, the card says how to fix it instead of showing empty bars.
- **Qoder credits on the Qoder card.** Qoder logs only credits for its proxied models, so the card shows credits per model where tokens would be zero.

### Fixed

- **Tools you did not use today no longer look broken.** A card that has no usage today says "Not used today" and lists the models from the last 7 days, instead of empty model and usage data. A measured zero and a missing reading are now told apart everywhere. MiniMax and Qoder no longer drop off the Today view.
- **Clean hand-off to a newer version.** When a newer version has upgraded the database, an older build logs one WARNING, stops its jobs, answers `503 APP-904` ("BURNRATE was updated — restart to continue."), refuses further writes and exits with status 75. Before, it produced hundreds of error tracebacks. The scheduled tasks, desktop shortcut and service launch pass `-I`, so a source checkout in the working folder is never imported instead of the installed app.
- **The first start after an upgrade no longer loops.** The window used to give up on its own tracker after 2 s while the tracker was still upgrading the database. It then killed the tracker and moved to the next port, forever. Now the window, the watchdog and the PowerShell runtime recognise their own service while it holds the database start-up lock, or while the stored schema is behind, and wait for it (up to 10 minutes). The wait carries a short settle period, tied to the same process, for the moment between the upgrade finishing and the service answering. While it waits, the window says "Updating your data — this happens once after an update." A late local-key read is now sent only to a listener verified as BURNRATE.
- **The standalone HUD no longer draws Antigravity placeholder bars.** When the quota cannot be read, `/api/spend/hud` drops Antigravity's unavailable windows and carries the card's plain note in a new optional `quotaNote` field. An updated computer reading an older hub drops them as well.
- **The Quick-Peek hotkey works again.** Since 0.6.16 it never registered, and every start logged "Hotkey UI work failed … unhashable type", because the registry that keeps the window-subclass callback alive was a `set` of unhashable ctypes callbacks. The registry is now keyed by `id()`. It still holds the callback until the subclass is removed.
- **On macOS and Linux, a timed-out `agy` no longer leaves its language server running.** `agy` now starts in its own process group, and that group is killed on timeout. On macOS, BURNRATE reads a process's full command line (`ps -ww`) when it checks its own service, so a narrow `COLUMNS` cannot hide the `--port` argument.
- **Stall alerts are cheaper and count only this computer's rows.** The evidence queries use the local-history indexes. The attention job's write-lock hold fell from about 1.5 s to 55 ms on a 470k-event database. Rows synced from another computer no longer hide a local stall.

## [0.6.23] - 2026-12-09

### Added

- **T3 Code Antigravity ACP ingestion (`spend_app/adapters/antigravity_local.py`):** discovers and reads `~/.t3/userdata/providers/antigravity/<account_hash>/antigravity-acp/conversations/*.db` read-only (`gen_metadata` protobuf blobs paired with `steps.metadata` timestamps, `trajectory_metadata_blob` workspace URIs, and read-only `statev2.sqlite` fallback). Uses non-colliding `antigravity-acp:` event identities so T3 ACP usage never collides with Antigravity IDE logs and still collects when the Antigravity desktop IDE is closed.
- **GitHub Copilot CLI adapter (`spend_app/adapters/copilot_local.py`):** ingests per-call `session.usage_record` events from `~/.copilot/session-state/<session_uuid>/events.jsonl` (ignoring `session.shutdown` summaries to prevent double-counting), preserving exact `totalNanoAiu` metered USD (`totalNanoAiu / 1e11`) with `tokenDetails` and rate-card fallback.
- **Qoder CLI / Desktop adapter (`spend_app/adapters/qoder_local.py`):** ingests `~/.qoder/projects/<encoded-cwd>/<session_uuid>.jsonl`, deduplicating repeated streaming entries by `(sessionId, request_id)` / `message.id`, mapping Qoder aliases (`qmodel_latest`, `mmodel_latest`, `xmodel`), and supporting both token-bearing rows and Qoder-proxied zero-token credit-bearing rows valued at Qoder's published credit-pack rate (`$20 / 1,500 credits`), while preserving `billable` vs `original_credits` list-value provenance.
- **MiniMax Agent adapter (`spend_app/adapters/minimax_local.py`):** reads `~/.minimax/v2/sqlite/runtime-state.sqlite` read-only (`local_runtime_token_usage` joined with `local_runtime_sessions`) for per-call MiniMax Agent token telemetry and project attribution.
- **New official model pricing cards and cross-harness aliases (`pricing/meta.yaml`, `pricing/openrouter.yaml`, `pricing/copilot.yaml`):** added `muse:muse-ember-1.1`, `openrouter:qwen/qwen4-35b-a3b`, `openrouter:minimax/minimax-m4` (with `minimax:` and `qoder:` aliases), and `copilot:mai-code-2-flash`, plus Qoder/MiniMax aliases for `qwen4-max`, `mimo-v2.6-pro`, and `minimax-m3.1-flash`.
- **UI & catalog integration:** added brand badges, light/dark color tokens, filters, diagnostics, onboarding, and freshness support for GitHub Copilot, Qoder, and MiniMax Agent (`spend_app/ui/`, rebuilt `spend_app/wealthfront_ui.html`).

### Fixed

- **OpenCode v2 (`session_v2` / `session_message`), `~/.opencode-go-2`, and OpenRouter reasoning tokens (`spend_app/adapters/opencode_schema.py`):** joins `session_v2` (including subagent `parent_id` chains) on databases with or without a legacy `session` table so every default OpenCode and `~/.opencode-go-2` session and subagent receives project attribution; adds `"openrouter"` to `SEPARATE_REASONING_PROVIDERS` so OpenRouter runs include separately stored reasoning tokens in billed output rather than undercounting reasoning spend.

## [0.6.22] - 2026-12-09

### Changed

- **Collection is faster, and no longer slows down in proportion to history.** Measured on a fixed batch of 5,000 new events with the repository's benchmark (`bench/run.py`): on a 100,000-event history 10.26 s → 4.19 s; on a 1,000,000-event history 581.6 s → 8.70 s. Most of the old 10× time was one missing index, which made the Traycer collector read the whole history on every pass (new index in `spend_app/db.py`). The per-batch sweeps `resolve_pricing_gaps` and `promote_priced_unpriced_events` now work from exact change logs instead of rescanning history: triggers fill `unpriced_pending` and `pricing_gap_dirty`, the sweeps handle only the listed rows, and they fall back to a full scan whenever the stored tracking token (name, rowid and definition of each tracking object plus the schema cookie) or the pricing digest changed. Every `initialize` and `upgrade_database` path creates the objects. Each pass prices with one immutable pricing snapshot. Promotion again tries every complete unpriced row of a priced model and lets the per-row first-price-card check decide, as 0.6.21 did. The Grok-over-Traycer history probe reads the Traycer partial index (about 150 ms → 8 ms at 1M events). Maintenance prunes no longer run in a session's first collection pass: they run from the second pass when the stored time of the last prune (`maintenance.last_prune.v1` in `app_meta`) is overdue, then every 300 s. The start-up integrity check (`PRAGMA quick_check`) still runs before every start, so start-up still grows with database size. Equivalence tests compare the new sweeps with full sweeps after every step of random write sequences, including the repair writers (`tests_spend/test_incremental_sweeps_equivalence.py`, `tests_spend/test_sweep_review_regressions.py`), and against a real 0.6.21 checkout where one is available.
- **The dashboard is faster.** On the 1M-event benchmark history the 95th percentile of a fixed 200-request dashboard mix fell from 2,063 ms to 963 ms. HUD usage p50 911 → 118 ms, navigation 595 → 41 ms, one-day summary 942 → 12 ms. `_enriched_usage` in `spend_app/aggregate.py` reads hourly slices under one SQLite read snapshot and shares them between requests through a bounded memo keyed by pricing digest and table activity; inside a caller's open write transaction it bypasses the memo.
- **Code removed without changing behaviour** in sync, the Cloud API, the native desktop shell, quotas and limits, plans and pricing, the page UI, the provider adapters and the database layer. Each change was checked with equivalence tests against the 0.6.21 code and the accounting parity replay (`bench/parity/`). Documentation was rewritten to about 60% of its former length.
- **CI:** five Windows test shards balanced by recorded test times (`.github/scripts/shard_weights.json`), browser tests share one headless Chrome per worker, and a new empty database is created from one prepared schema. The median time from opening a pull request to all ten required checks passing fell from 9:09 to about 5:20.
- **New benchmark and parity tools:** `bench/run.py` (collection and dashboard receipts with a CPU load guard and a hard time budget) and `bench/parity/compare.py` (replays fixed fixtures through two checkouts and compares counts, exact spend, cache pricing, attribution and spoke-to-hub sync).

### Fixed

- **Two BURNRATE processes recovering a damaged database at the same time could lose saved usage.** The recovery lock in `spend_app/db.py` covered one process only. When the desktop app and the tracker both found the database damaged, both restored it: the second quarantined the copy the first had already restored and written to, so those rows left the live database. Recovery, from the corruption check to publishing the restored file, and the creation of a new database are now serialised across processes by an operating-system lock on `<database>.init.lock` (`spend_app/db_lock.py`). The lock is released if its holder dies, and a process that waited checks the current file again before acting. Two processes creating a brand-new database at once no longer make the second refuse to start with "Existing database schema could not be identified". The lock file needs a writable data directory. It stays next to the database while the app may run: `burnrate wipe --data` keeps it and lists it as kept, the uninstaller removes it, and backup counts ignore it. Processes running an earlier version do not take the lock. Known gaps that remain, documented as expected-failure tests in `tests_spend/test_db_recovery_gaps.py`: a writer in another, already running process during a restore; a process killed in the middle of the file swap; and a restore blocked by a file another process holds open. Added `tests_spend/test_db_start_race.py`, which runs two real processes in both orders and fails without the lock.
- **A flaky benchmark test.** The benchmark's start-up-failure test could read its child process's pid file while it was still half written; the child now writes it under a temporary name and renames it.

## [0.6.21] - 2026-12-07

### Changed

- **CI: one run per pull request commit, and the Windows tests split across four runners.** `.github/workflows/ci.yml` and `native-desktop.yml` started on every push and on every pull request, so each pull request commit ran all ten required checks twice and a merge waited for both. They now start on pull requests, on pushes to `prod` and `release/**`, and by hand (`workflow_dispatch`). The Windows test job, about 27 minutes on one runner against about 2 on Linux and macOS, now runs as four `pytest-windows-shard` jobs side by side. `.github/scripts/shard_tests.py` puts every test file in exactly one shard, and a `pytest (windows-latest)` job reports their combined result, so the required check names are unchanged. `tests_spend/test_ci_shards.py` checks that no test file is left out, that the reporting job fails when a shard fails, is cancelled or is skipped, and that each workflow keeps a single trigger per pull request commit. Test job time limits drop from 45 to 20 minutes.
- **CI runs only when a pull request is ready to merge.** Every job in `ci.yml` and `native-desktop.yml` now skips on a draft pull request, marking it ready for review runs them all, and so does each push after that. The push triggers on `prod` and `release/**` added above are gone: `prod` takes a pull request only when its branch is up to date and every required check has passed, so a run after the merge repeated one that had just passed. Manual runs (`workflow_dispatch`) stay. Dependabot no longer rebases its pull requests by itself (`rebase-strategy: disabled` in `.github/dependabot.yml`), because each rebase started a full run. `tests_spend/test_ci_shards.py` checks the triggers and that every job carries the draft condition. `CONTRIBUTING.md` and step 4 of `docs/releasing.md` say how to work with it.

### Fixed

- **A hub refused most HUD usage reads.** A hub runs one heavy read at a time and answered `503` at once to any other that arrived meanwhile. A paired computer asks its hub for the HUD limits (`/api/spend/hud`) and the HUD usage (`/api/spend/hud/usage`) back to back on every refresh, so the second was refused while the first was still running, about 0.2 seconds on a production hub. That hub's log showed 53% of HUD usage reads refused in one day and 89 to 98% in the week before; after five minutes without a successful read a computer falls back to showing only its own usage. `BoundedReadExecutor` in `spend_app/bounded_reads.py` now lets up to eight reads wait up to three seconds for their turn (`BOUNDED_READ_QUEUE` and `BOUNDED_READ_WAIT_SECONDS` in `spend_app/api.py`). A read still waiting after that, or one that finds the waiting places full, gets the same `503` with `Retry-After: 1` as before, and a read that has started is never cut short. Both limits are fixed, so read work still cannot pile up without bound. The fix is on the hub: computers already installed need no update.
- **Claude Code workflow sub-agent usage not counted since 0.6.20.** The folder skip list added to `spend_app/adapters/claude_local.py` in 0.6.20 matched every folder named `workflows`, so the transcripts Claude Code writes under `<session>/subagents/workflows/<run>/agent-*.jsonl` were never read while each pass still reported success, understating Claude spend, tokens and burn rate for anyone running workflows. Removed `workflows` from the list (a run's `journal.jsonl` is not a transcript and is skipped by path instead), and `session_id_for_path` in `spend_app/claude_session_lanes.py` now attributes a workflow sub-agent to its parent session, so its usage lands on the same account lane. Usage missed since the upgrade is still on disk and is stored by the next pass. Added regression coverage in `tests_spend/test_claude_workflow_usage.py` and `tests_spend/test_claude_session_lanes.py`.
- **The CI lockfile check could not fail.** The required `supply chain (lock, npm)` step in `.github/workflows/ci.yml` runs several commands in one PowerShell step, and PowerShell reports only the last command's exit code, so a failing `uv lock --check` was discarded and a pull request that changed dependency ranges in `pyproject.toml` without regenerating `uv.lock` went green. The step now stops at the first failing command and exports with `--locked` instead of `--frozen`, which refuses a stale lock; the headers of the four `requirements-*.txt` exports and the commands in `CONTRIBUTING.md` name the new flag. The hash-locked install steps in `.github/workflows/release.yml` and `.github/workflows/native-desktop.yml` stop at the first failure too. Added a regression test in `tests_spend/test_ci_fail_fast.py`.
- **Anthropic and OpenAI organization usage and reported charges stored twice after one failed identity lookup.** A reporting pass on which the provider did not confirm the organization (Anthropic's `/v1/organizations/me` timing out or returning an error, or OpenAI omitting the `openai-organization` header) stored the same buckets a second time under unscoped ids, which doubled organization tokens, value and provider-reported charges for the 7-day window for good. `spend_app/adapters/report_pages.py` now files such a pass under the organization the same key was last confirmed for: the unchanged key earlier in the same run, or the same saved key after a restart, recognised by its credential reference and never by anything made from the key. When nothing vouches for the key, for example right after it is replaced, the pass is retried at the next cadence instead of being stored. An install that never saw an organization identity stores and reports as before. A one-time repair (`spend_app/organization_store.py`, run from `spend_app/db.py` after a verified backup to `backups/pre-organization-twin-repair-*.db`) removes already-doubled unscoped rows from `usage_events`, `unpriced_usage_events` and `provider_cost_buckets` on every database including a hub; the removal reaches a paired hub through the usage journal, and `spend_app/provider_cost_sync.py` lets a scoped charge replace the same computer's unscoped copy. Added regression coverage in `tests_spend/test_organization_accounting.py` and `tests_spend/test_organization_twin_repair.py`.
- **Deleting a revoked computer's data left it in the automatic backups, and corruption recovery could bring it back.** `delete_machine_data` in `spend_app/machine_data.py` (behind `burnrate machines delete-data` and `POST /api/machines/{id}/data/delete`, on a hub and in Cloud mode) now removes every database copy BURNRATE itself had put in `backups/` (daily `auto-verified-*`, pre-update and pre-repair copies) once the live delete has committed, then takes one fresh verified backup, so recovery restores a copy without the deleted rows and with the deletion marker. `--keep-backup` still keeps its explicit pre-delete copy; without it, copies kept by earlier deletes are removed too. `maybe_create_verified_backup` in `spend_app/db.py` discards a daily backup that was still being copied when a delete committed, the result and the CLI report any backup that could not be removed, and `docs/privacy.md` says what happens to backups. Added regression coverage in `tests_spend/test_audit_0620_deleted_data_backups.py`.
- **Three wrong figures computed in the desktop page.** Fixed in `spend_app/ui/js/10_hero_chart.js`, `20_limits_cards.js`, `50_settings_connections.js` and `90_h9_analytics.js` (rebuilt `spend_app/wealthfront_ui.html`), with regression tests in `tests_spend/test_page_math.py` that run the page's own functions under Node and the built page in headless Chrome.
  - **Headline for usage that has no price:** when every call in the selected period is on a model without a price card, the main total now reads `Unpriced` instead of counting to `$0.00` beside a real token count.
  - **Burn rate on the `15m` and `30m` ranges:** the hourly rate and the `of plan cost` multiple now use the range's real length. A one-hour floor meant for a range that has only just begun understated both by 4× on `15m` and 2× on `30m`; it now applies to calendar ranges only.
  - **Per-plan value chip:** the `N× · $X value` chip in the Plans card and in Settings now divides by the plan cost accrued over the selected span (the figure behind `of plan cost`, split between plans by monthly price) in every period. All time no longer compares everything ever used with a single month's fee, This month agrees with the headline figure, and a plan whose usage is all unpriced shows `—` instead of `0× · unused`.
- **A hub address typed into the app survives re-sign-in, and sign-out now reaches the hub (0.6.20 audit findings T7c-1, G7-extra-1 and T7c-2).** On builds without `BURNRATE_HUB_URL` or a built-in hub, a later sign-in that sends no address no longer deletes the stored one (`spend_app/wealthfront/account_bridge.py`), so listing or removing computers and changing the password keep working; an install that already lost its address recovers it from the origin that issued its credentials. Sign-out now ends the owner session and removes this computer on the hub or Cloud account that issued them, using the address captured before local state is cleared, instead of returning `NET-001` without contacting it. A queued sign-out revocation is only ever sent to the origin recorded on it (`spend_app/connection_secrets.py`): sign-out records the issuing origin on every entry it queues, and an older entry with no recorded origin is dropped with a log line instead of being sent to whichever server is signed in to next. When the hub cannot be reached, the account card now says this computer is signed out but the hub was not told (`spend_app/ui/js/60_h5_cloud.js`, rebuilt `spend_app/wealthfront_ui.html`). Added regression coverage in `tests_spend/test_audit_0620_hub_address_sign_out.py` and `tests_spend/test_h5_desktop_account_ui.py`.
- **The in-place updater is now run by the test suite, and its pip check works under Windows PowerShell 5.1.** Added `tests_spend/test_wheel_update_worker.py` (Windows only), which runs the real `spend_app/wheel_update.ps1` against a throwaway runtime and synthetic wheels, without the network: one update that installs and relaunches, and one release that fails its startup check and must put the previous runtime back. Running it showed that the worker's check for an installed pip always failed, because PowerShell 5.1 dropped the double quotes from its inline Python. Every update therefore re-ran `ensurepip` and left a traceback in the update diagnostics; the check now uses single quotes.
- **Computers catch a hub up by themselves after it is restored from a backup.** A hub rolled back to an older database is behind the position each computer remembers, so every sync was refused, yet recorded as a success, until the computer was signed out and in again. `sync_once` in `spend_app/sync.py` now goes back to the hub's position and sends again what the hub lost: only the later changes when the computer's journal still holds that position (`prune_usage_changes` in `spend_app/db.py` keeps the last 20,000 acknowledged checkpoints for this), otherwise the whole usage history on a new branch, as signing in again does. Provider-reported charges are sent again too. Limit readings and the live-run list stay in each request until the hub applies one, so they arrive in the cycle that recovers and are no longer dropped after a lost reply. A cycle the hub refuses is recorded as a failed sync (`maybe_run_configured_spoke_sync` in `spend_app/setup_wizard.py`; `burnrate sync --once` exits with 2), and Diagnostics describes that problem instead of advising a hub update (`spend_app/freshness.py`). Nothing sent to or returned by a hub changed, so 0.6.20 hubs and computers keep syncing. Added `tests_spend/test_sync_hub_restore.py`.
- **One folder that could not be read stopped a whole source, and the Codex weekly meter stopped working past 5,000 session files (0.6.20 audit findings T1b-2 and T4a-2).** Fixed in `spend_app/connection_paths.py`, `spend_app/limits.py` and the Claude Code, Codex and Muse collectors, with regression tests in `tests_spend/test_audit_0620_folder_scans.py`.
  - **Unreadable folder:** a sub-folder that could not be listed (access denied, for example) failed the whole pass for that source, so nothing from the readable folders was collected either. `source_file_entries` now skips such a folder when its caller can report it. The Claude Code, Codex and Muse collectors keep everything else and record a partial pass with the issue `claude_folder_permission_denied` or `claude_folder_unavailable` (`codex_` and `muse_` for the other two), which names the kind of problem and never the folder. The check that runs before each pass of a connected source no longer fails on such a folder either, unless nothing at all could be read. A folder deleted in the middle of a scan is now skipped on macOS and Linux, as it already was on Windows, for every source. OpenCode, ZCode, Grok, Traycer and Antigravity still fail the pass on an unreadable folder, because their collectors have no way yet to report a skipped one.
  - **Codex weekly meter:** `_codex_limits` listed the whole Codex sessions folder against a cap of 5,000 files and folders, and showed the meter as unavailable for good once a history outgrew it. It now walks the dated folders newest first and reads as far as those 5,000 entries, so a larger history leaves only its oldest folders unlisted, and a history under the cap is read exactly as before. An empty or unreadable recent folder no longer hides a reading in an older one.
- **No test ran the Cloud account routes or the sign-in lockouts over HTTP (0.6.20 audit findings T10a-1 and T10a-2).** A mistake in who may sign a session out, rotate a token, delete a computer's synced data or change plans in Cloud mode, or in the wiring of the lockouts that stop repeated wrong passwords and codes, would not have turned CI red. Added `tests_spend/test_cloud_account_routes.py` for the session list and revoke, log out, session and machine token rotation, revoke-this-computer, data delete and plan routes in `spend_app/cloud/app.py`: each test checks who may call the route, that one account cannot reach another's, and what is stored afterwards. Added `tests_spend/test_cloud_signin_lockouts.py` for the lockouts in `spend_app/cloud/router.py` on sign-in, sign-up verification, pairing and password-reset confirmation, and for the password reset that disconnects every computer. It moves the throttles' clock by hand, so no test waits for a lockout to pass. Tests only: nothing in the product changed.
- **Selecting a tool changed more than the tool: Today became the last 24 hours, and Waste counted every other plan as unused (0.6.20 audit findings G8-extra-1, T3-1 and T8b-2).** With a tool selected on Today, the headline, its bars and Cache hit came from the `1d` summary, which is the last 24 hours, under the title Today, so in the morning one tool could show more than all tools together. A tool-filtered `1d` summary (`aggregate_summary` in `spend_app/aggregate.py`) now also carries that tool's figures since local midnight in a `today` block, and the headline reads those; `1d` itself still means the last 24 hours, and no request changed. A hub that is not updated yet sends no such block, and the page then titles those figures `Last 24 hours` instead of Today. "Where money leaks" and the summary's capacity cards are account figures and are now worked out from every tool's usage whichever tool is selected: Waste no longer adds another plan's daily cost with "$0.00 of reference usage this month", its cache item no longer shrinks to the selected tool, and a pay-as-you-go card keeps its month-to-date figure. On Today, 7 days, Month and All, Burn rate now follows the selected tool and Value vs plans shows `—` with `all tools`, as the More ranges already did; both used to keep the all-tools figures with no label. Page changes are in `spend_app/ui/js/10_hero_chart.js` and `90_h9_analytics.js` (rebuilt `spend_app/wealthfront_ui.html`); added `tests_spend/test_audit_0620_tool_filter.py`.
- **On Windows, signing out failed with `APP-903` once three undelivered sign-out revocations were waiting (0.6.20 audit finding T5b-1).** Revocations the hub has not confirmed yet were kept as one entry in the operating system's credential store, and Windows Credential Manager refuses an entry over 2,560 bytes, so the queue held 3 revocations instead of its designed 64. A full sign-out queues 2 before it contacts the hub, so once older ones were stuck (a hub that was retired or moved, or one that keeps refusing them) every sign-out on that PC failed with the keychain error and the user stayed signed in, and a token that rotation clean-up could not revoke was kept in memory only and lost on restart. `spend_app/connection_secrets.py` now gives each queued revocation a credential entry of its own (`burnrate-pending-revoke-00` to `-63`, 320 to 430 characters each against a limit of 1,280) and lists them in one small index entry (`burnrate-pending-revoke-index`). New entries are written first and the index last, so a crash or a refused write part-way leaves the queue holding what it held before. A queue stored by an earlier version is moved over with every entry intact the first time the queue is used; an earlier version installed again does not see the new entries and leaves them alone. A revocation that has waited 210 days is dropped, because no hub keeps a token valid for more than 180. `burnrate wipe --credentials` removes all of the new entries. The test vault in `tests_spend/conftest.py` now refuses entries over 2,560 bytes on every system, so the suite catches this kind of fault; regression tests are in `tests_spend/test_audit_0620_revoke_queue_storage.py`.
- **A Claude limit reading that was days old was stored and shown as if it had just been taken, and a hub showed whichever computer had polled last (0.6.20 audit finding T4a-1).** BURNRATE reads the plan percentage Claude Code last cached and accepts it for up to seven days, but it kept only the time of the latest poll. Nothing could tell a five-day-old number from a live one, and with two computers on one hub an idle computer's old number replaced the live one whenever it polled last. The time the source gives for a reading is now stored with it, in a new `observed_at` column of `quotas`, and survives every re-read (`spend_app/quotas.py`). `ensure_quota_observed_at` in `spend_app/db.py` adds the column once: a database from 0.6.20 upgrades in place, an interrupted upgrade runs again, and readings stored earlier have an unknown age until the next poll. The Claude card now always says how old its reading is (`last reading 3m ago`), says `reading age unknown` when it does not know, and shows an `Old reading` warning when the reading is more than 24 hours old while the tool is in use, which means usage recorded in the last five minutes; Diagnostics lists such a meter as held (`spend_app/freshness.py`). The warning waits a day because Claude Code often goes half an hour or more without refreshing its cached usage while it is in use, so a younger reading is its ordinary state. A hub, a paired computer choosing between its own reading and its hub's, and `/api/spend/limits` now show the reading taken last when every computer's reading for that limit has a known time, and a computer with no reading no longer hides it (`spend_app/reading_age.py`, `spend_app/aggregate.py`, `spend_app/sync.py`, `spend_app/limits.py`). While any of those readings has no known time, the row polled last is shown exactly as before, so a hub with a computer still on 0.6.20, or a computer paired to a hub that is not updated yet, behaves as it did until both are updated. A push carries the time in one optional field, `observed_at`, on Claude readings only. A hub that has not been updated ignores it, a value that is not a time is ignored without refusing the push, and a reading from a computer still on 0.6.20 shows `reading age unknown`. A hub keeps the age a computer measured on its own clock, so a computer whose clock runs ahead cannot keep an old reading on top; a time later than now is never shown as fresh; and a reading sent again after a hub restore keeps its original time. A Claude reading supplied by Traycer follows the same rule and is dropped when it is over a week old (`spend_app/limits.py`). The seven-day acceptance window and other providers' meters are unchanged. Page changes are in `spend_app/ui/js/20_limits_cards.js` and `spend_app/ui/css/70_d2_pulse_overrides.css` (rebuilt `spend_app/wealthfront_ui.html`); added `tests_spend/test_audit_0620_limit_reading_age.py`.
- **Fixing the price or name of an ended plan reopened it (0.6.20 audit finding T4b-1).** `End plan` keeps the last active day on the plan and leaves the last term's own date empty. The `Correct` form filled `Last active day` from the term, so for such a plan it opened empty and sent an empty date, which the server copied onto the plan: the plan was active again and accrued cost from its old last day onward, with the preview's end date as the only hint. The form (`spend_app/ui/js/50_settings_connections.js`, rebuilt `spend_app/wealthfront_ui.html`) now shows the plan's last active day and sends it back. On the server, `apply_mutation` in `spend_app/plan_service.py` now moves a plan's end only when a correction changes the date stored on the last term, so the empty date a 0.6.20 form still sends leaves the plan ended, and the preview says so. Emptying the date in the form still reopens the plan. For a plan ended with `End plan` that is the same request as a price fix, so the preview answer now also carries a `reopen` preview, and confirming with that preview's `preview_token` is what clears the end. No request field was added, so the new form works unchanged against a hub that is not updated yet. Two things change for callers: a script that reopened such a plan by sending an empty `end_date` must now confirm with the `reopen` token, and a 0.6.20 form on an updated hub reopens one in two saves (type the last active day and save, then empty it). Added `tests_spend/test_audit_0620_ended_plan.py`.

### Security

- **Cloud: a paired computer can no longer revoke or wipe other computers.** In `spend_app/cloud/app.py`, revoking another computer (`POST /api/machines`) and deleting a computer's synced data (`POST /api/machines/{id}/data/delete`) now need a session that signed in with the account password, the same rule that already guards password change, email change and account deletion. Sessions created by a pairing code get a 403 instead, and a paired computer can still disconnect itself. Deleting a revoked computer's synced data now also requires `confirm` set to that computer's id and accepts `keep_backup=true`, as the self-hosted hub route does. Documented both limits in `SECURITY.md` and added `tests_spend/test_cloud_paired_device_limits.py`.
- **Cloud sign-up, password reset and sign-in hardening.** A second sign-up request for an email that is still waiting for its verification code can no longer replace the pending password: the first password keeps the email until its code expires, the same password can ask for a fresh code, any other password gets `429 AUTH-102`, and wrong guesses at the code no longer free the email (`spend_app/cloud/auth_store.py`). Password reset is now limited per account whatever address asks, to 5 codes an hour and 10 a day and to 10 wrong codes an hour and 20 a day; the counts live in `auth.db`, so a new code or a restart does not clear them, and the matching per-email `429` responses in `spend_app/cloud/router.py` are the same for an address with no account. Sign-in checks the password before it takes the `auth.db` write lock, so password hashing no longer queues every other account write behind it, and each client address (one IPv6 /64) gets 30 sign-in attempts per 15 minutes. Added regression coverage in `tests_spend/test_cloud_auth_hardening.py`.

## [0.6.20] - 2026-12-06

- Collector file reads, Windows kernel-pool pressure and background RAM drop by more than 90 percent (new database indexes, streamed transcript parsing, bounded caches).
- Switching periods and analytics views is 18 to 84 times faster, locally and through the hub.
- Fixed the **More** time ranges (7 days, Month, All, 12h to 15m, 1mo, YTD): they now update the hero card, chart and metrics, and **Today** no longer stays highlighted.

## [0.6.19] - 2026-12-06

- Fixed the Claude Code secondary account (**Work**) quota stuck at 100% left when many empty profile folders crowded out live ones.
- Plans & Value prorates partial days with exact decimal math instead of floating point.
- Internal cleanup: about 2,300 fewer lines of code, and `docs/` consolidated into 12 files with a "Start here" guide in the README.

## [0.6.18] - 2026-12-05

- Lower desktop, collector, database and hub memory use: hidden windows suspend, polling pauses when hidden, caches are bounded.
- Fixed SQLite recovery and concurrent sync edge cases; leaner, more stable test suite.

## [0.6.17] - 2026-12-05

- Added official pricing for GLM 5.4 across Z.AI, ZCode, OpenCode, OpenCode Go and OpenRouter.
- Fixed the managed Python in-app updater on Windows PowerShell 5.1: harmless warnings no longer abort it, and failure logs and rollback are more reliable.
- Fixed the installed-app updater: executable unlocking, cleanup retries, signature checks, stale progress indicators.

## [0.6.16] - 2026-12-05

- First-run onboarding detects 8 local harnesses without reading credentials, offers **Connect all detected**, and confirms plans inline.
- One-click recovery buttons for rejected or unreachable hubs, service restarts, bad API keys and unpriced models, plus live pricing refresh.
- Opt-in global quick-peek hotkey, one-click Diagnostics repairs, and an offline, redacted support bundle export.
- Cloud `/readyz` readiness probe and graceful drain on shutdown.
- Sync backs off with jitter, honors `Retry-After`, and stops retrying rejected credentials until they are updated.
- Quota polling runs per provider in parallel, with failure backoff and bounded caching.
- Separate local read and write connections, WAL maintenance, verified daily backups and corrupt-database recovery.
- Desktop self-healing and local listener hardening: exclusive sockets, dynamic port discovery, tokens sent only to a verified process.
- UI and desktop window code split into modules; CI tests run in parallel.

## [0.6.15] - 2026-12-04

- Fixed bugs across local adapters (Traycer, OpenCode, Grok, Claude), quota and forecast edge cases (invalid values, clock steps, DST ranges, `$0` plans), hub sync and origin validation, and desktop UI races in Diagnostics, Settings and the floating tab.

## [0.6.14] - 2026-11-28

- Added **Glass window** (Settings → General, off by default): Windows Acrylic blur behind the main window. Needs Windows 11 22H2 or later.
- Overview shows one card per provider with its most urgent limit, plan, balance and one bar per limit; the shared time axis is gone.

## [0.6.13] - 2026-11-28

- Multi-user hosted Cloud mode: email and OTP sign-up, device pairing codes, password reset, account deletion, per-user database isolation, a Docker stack and a safe online backup command; Settings → Computers adds Cloud and hub account screens.
- Security: 15 privacy, credential and retention fixes (tighter database permissions, secret redaction on run titles, owner data deletion, fuller uninstall cleanup) plus a password length cap, per-device push rate limits, email header injection blocking and bounded caches.
- Faster Cloud reads; fixed stale sync errors after Cloud sign-in and Cloud Docker data permissions.

## [0.6.12] - 2026-11-27

- Fixed hub sync rejecting long diagnostic quota labels with a `422`.
- Fixed Claude Work profile usage landing in Unassigned; added Fable weekly tokens without double-counting.
- Fixed the Windows PowerShell installer failing when GitHub served the manifest as a binary stream.

## [0.6.11] - 2026-11-25

- Security: hub session and machine credentials are bound to their issuing context, and first-owner setup requires proof.
- Security: sync inputs are validated and bounded, and activity titles stay on the originating desktop.
- Security: the local API requires a private installation credential, and versioned hub releases are verified before deployment.
- Fixed zero coverage writes being reported on a cached ingest replay.

## [0.6.10] - 2026-11-25

- Closing BURNRATE from the taskbar shrinks it to the floating pill; a Settings → General switch hides the full window from the taskbar.
- Added a one-command production deploy script and a faster, parallel release pipeline.
- Much faster ingest and dashboard queries for large OpenCode databases, active Claude Code logs and Traycer.
- Fixed Windows auto-update errors with `uv`-managed Python, SQLite backup recovery and slow worker startup.

## [0.6.9] - 2026-11-25

- Desktop redesign: new fonts, accessible light and dark palettes, frameless topbar, hero spend card and a floating dock with Overview, Spend and Plans.
- Custom dropdowns replace native menus; smoother provider card drag-and-drop; the Compact/Comfy toggle is removed.

## [0.6.8] - 2026-11-24

- A Claude account's limits follow the account across folders, showing the newest valid reading instead of a stale one.
- Claude spend written by another tool's profile is attributed to the correct account lane.

## [0.6.7] - 2026-11-19

- Pin any provider limit to the corner pill from its hover card or Settings; the choice persists.
- Added Claude Fable weekly limits across all Claude accounts, in Limits, forecasts and the pill picker.
- Fixed scrollbars and clipped footer buttons in the pill's hover card.

## [0.6.6] - 2026-11-19

- Added 267 official and open-source model pricing cards (Claude, Gemini, OpenAI, xAI, DeepSeek, Z.AI, popular OpenRouter models).
- Fixed long model names overflowing expanded provider drawers; polished model display names.

## [0.6.5] - 2026-11-19

- Migration: multi-computer sync recovers when the hub is ahead of a spoke's saved sync position (as after an interrupted 0.6.3 to 0.6.4 upgrade) instead of looping.
- Fixed managed Python desktop **Install & restart** on Windows exiting silently.

## [0.6.4] - 2026-11-18

- Shrink to tab parks as a 40 px corner pill showing today's spend and your most urgent limit, with quick refresh and a hover overview.
- Main window: pinned daily-spend header with jump tabs, two-column provider grid, per-plan ROI bars; ended plans move to a collapsible history.
- Spring motion honoring reduced-motion settings; fixed audit findings across collectors, hub sync, profiles and plans.

## [0.6.3] - 2026-11-18

- Limits shows the saved Codex speed preference (Standard, Fast or Ultrafast).
- Managed Python desktop updates from Settings: check, then **Install & restart** with a verified wheel, a data backup and restore on failure.
- Priced more recorded usage: GPT-6.2 Astra and Sol, missing Gemini IDs, historical DeepSeek V4.1 Flash and Grok 4.7 rates.
- BURNRATE can reopen after an update when Explorer holds a stale taskbar entry.

## [0.6.2] - 2026-11-18

- Manage plans from the desktop: add plans, schedule price changes, record the last active day, confirm corrections in Settings → Plans.
- The Plans card lists active plans; disabled sources drop out of current readings but keep recorded usage.

## [0.6.1] - 2026-11-18

- Settings → Sources scrolls through the full provider list and scan status with the header and tabs in view.

## [0.6.0] - 2026-11-17

- Added a small always-on-top tab (Shrink to tab, or the tray's Show tab) showing each provider's most urgent window with percent left, a fuel bar and a status like "dry in ~1h"; hover for every window with reset time and pace. It is draggable, remembers its position and follows Auto-fade.
- The full window lists providers most urgent first with a refill timeline per window; it is larger (440 × 640) and Keep on top, Diagnostics, Share week and Settings moved to the footer. Removed the in-page Mini mode; added a rotated, redacted desktop log.
- Migration: the window opens at the new size unless you saved one; if you left the app in Mini mode it opens as the tab. A 0.6.0 desktop works with a 0.5.9 hub; no protocol change.

## [0.5.9] - 2026-11-17

- Hub account is one email and password (12+ characters): the first account registers without a token, then registration closes; change your password in the app; sign-ins, password changes and computer removals are audited. Pairing codes are removed; each computer registers once with its device id and machine tokens refresh themselves.
- The hub address is built into release builds and never shown. Sign-in and sync errors show plain-English messages with codes (for example AUTH-101); a new Hub account screen in Settings.
- The desktop app now includes the old web dashboard's features (analytics, cost by model, running sessions, Diagnostics, share card); the browser pages are gone, so `burnrate serve` and `demo` serve only the JSON API. Retired the Tauri HUD and the Scoop and winget manifests.
- Security: the hub refuses a public or wildcard address unless allowed, trusts forwarded headers only from listed proxies, and throttles sign-in per real client.
- Security: owner sessions and machine tokens live only in the OS keychain (old copies move there and credentials rotate); signing out revokes them on the hub, queued if it is unreachable; password and email changes share the sign-in lockout; legacy owner-session routes are removed.
- Migration: databases drop the obsolete pairing table on startup (unused codes discarded); already-paired computers keep syncing.
- Migration: quit and uninstall the old Tauri HUD and stop any older service first. Put the hub on your tailnet and create the account right after deploying, drop the removed setup-token and registration variables, and set trusted proxies behind Caddy. Older accounts whose name is not an email keep working; the app asks once to add one.

## [0.5.8] - 2026-11-16

- Several profiles per local tool (Claude Code, Codex, OpenCode, ZCode, Grok Build, Antigravity, Muse), each with its own usage card and limits; folders are auto-detected from sign-in files only. Settings groups sources by provider with Add profile, Dismiss, Rename and Remove.
- Security: the installer installs only through the verified path (URL, size, SHA-256, signature); desktop launch trusts a pinned certificate; login, registration and pairing require same-origin JSON requests; hubs must use HTTPS except on loopback.
- Security: first-owner setup token hardened; stored errors redacted; name-only pairing cannot revive a revoked machine; legacy machine tokens marked for rotation are refused after 14 days; smaller attack surface (API docs disabled, tighter content policy).
- Migration: connection settings move to a new version, old one kept for rollback; pairing codes issued before this release expired.

## [0.5.7] - 2026-11-14

- Fixed `burnrate hub update` falsely failing after a restart.
- Security: paired-computer session management requires a local sign-in; anonymous local requests get 401.
- Security: the static admin bearer defaults to bootstrap and rotation only; desktop launch checks resist tampering; machine registration no longer prints a token; hub pages redirect anonymous visitors; supervisor health is owner-only.

## [0.5.6] - 2026-11-14

- Separate usage rows for OpenCode custom providers such as Isoquant; rewrote the README, security policy and contributing guide.
- Security: authorization rebuilt around owner, machine and anonymous roles with hashed expiring tokens, one-use pairing invitations and an append-only audit log; hub authentication fails closed; first-account takeover fixed (setup token, rate limits, stronger password hashing).
- Security: DNS-rebinding Host checks; Actions and build tools pinned; hash-locked dependencies with CI audits; installer verifies a signature as well as its checksum; strict desktop content policy and token redaction.
- Migration: legacy machine records get a 180-day expiry and must rotate tokens; existing owners keep passwords; the history backfill runs once.

## [0.5.5] - 2026-11-14

- Added a one-line per-user Windows installer that validates the release URL, size and checksum.
- Redesigned the native window for density: split hero with timeline, summary strip, period control, computer selector, two-column provider grid; Manrope font.
- Fixed the computer-scope popover overflowing narrow windows, and the hub container image failing to build on release tags.

## [0.5.4] - 2026-11-13

- Added a native Windows usage window: value and tokens for today, 7 days, month or all time, per-tool limit drawers, chart and computer filter, Dark and System themes, keyboard navigation. Rows show what is left of a plan window or prepaid balance; closing keeps BURNRATE in the tray, which warns when a balance runs low.
- Sign in to a hub from Settings with address, account and computer name; no pairing code.
- Per-user installer with in-app updates that verify size, checksum and signature, only after you click.
- Added a CSRF and DNS-rebinding guard, bounded expensive hub reads, a rotating log and retention pruning.
- Fixed invalid or revoked machine tokens being accepted, duplicate source changes, plan editing from paired computers, quarterly plan accrual, timestamp and price-card edge cases, and Muse tokens counting twice.

## [0.5.3] - 2026-10-28

- Fixed Grok calls losing their model, and being repriced as unknown, when the Grok CLI trims its log.

## [0.5.2] - 2026-10-26

- Fixed installing an update from the HUD, which was refused on every click; a failed update stays offered and says why.
- The HUD card is nearly opaque; the service no longer launches PowerShell each pass to find Antigravity.

## [0.5.1] - 2026-10-26

- Fixed a terminal window flashing on Windows each time setup loaded.

## [0.5.0] - 2026-10-26

- Added a real installer bundling the service (no Python, git or PowerShell needed): per-user, starts at sign-in with a tray switch, and checks GitHub Releases for signed updates. A new variable moves the database, settings and logs together.
- macOS and Linux support: `.dmg` for Apple Silicon, an AppImage and a `.deb`. Releases build on GitHub Actions from version tags with provenance attestations, checksums and a signed update manifest.
- Added Scoop and winget manifests, a Docker image and Compose file for a hub, a demo mode, and a share button that copies the last seven days as an image.
- BURNRATE no longer reuses Claude's sign-in or calls Anthropic's plan-usage endpoint; Claude meters come from cached plan usage, Claude Desktop history or Traycer.
- A tool's own cost estimate no longer outranks the published card; rate cards can price peak hours.
- Fixed Grok Build usage counted twice, missing rate cards for GPT-6 Sol, Grok 4.7, Grok 4.7 Fast and DeepSeek Flash, a wrong Claude Sonnet 5.5 cache-hit price, and dropped DeepSeek reasoning tokens.
- Migration: every database, a hub included, removes stored Grok duplicates once at start-up after a backup.

## [0.4.0-beta.1] - 2026-10-26

- Starts the 0.4 line: same code as 0.3.0-beta.19, renumbered because the HUD-first desktop app, hub and spoke sync, native shell and rebuilt setup are a different application from the early 0.3 dashboard.

## [0.3.0-beta.19] - 2026-10-26

- Added an OpenCode Go quota lane per extra profile, a DeepSeek balance lane, per-account burn rates for extra Claude accounts and OpenCode profiles, and balance runway on OpenRouter and DeepSeek cards.
- Windows toast notifications for plan alerts, expected run-outs, stale meters and failing hub sync, with quiet hours (`BURNRATE_DESKTOP_NOTIFICATIONS=0` turns them off); copy diagnostics in setup with keys, e-mails and home folder removed.
- Setup rebuilt around the HUD in four steps (This computer, What we found, Plans & balances, Check); "Set up later" stops it reopening on launch.
- Much faster restarts (Claude's first pass from about 6 minutes to under 2 seconds); long first reads are saved in batches; collection runs in its own worker process.
- Hubs accept no new accounts unless `BURNRATE_ALLOW_REGISTRATION=1`; `burnrate hub update` updates a self-hosted hub over ssh.
- Fixed a rejected OpenRouter key explanation (credits need a management key) and default-location connections switching off activity and plan meters.
- Security: signing in to a hub never creates an account, registration needs 8+ characters, and setup changes need BURNRATE's own request header so another web page cannot repoint this computer at a different hub.
- Migration: the usage de-duplication map moves to a compact table in small background steps; reads fall back to the old rows until each lands.

## [0.3.0-beta.18] - 2026-10-24

- Fixed HUD staleness: collection no longer waits for a viewer, a stalled loop raises an alarm, and the HUD shows data age (12-second fetch timeout).
- Forecasts run-dry from measured token burn when quota pace is stale or missing.

## [0.3.0-beta.17] - 2026-10-22

- Fixed "today" counting from UTC midnight: the default timezone is now the computer's own.
- Interactive Codex CLI sessions are counted again; fixed the HUD flipping between this computer and the hub; fixed Z.AI quota readings freezing after a key change.
- HUD hover cards show tokens burned per quota window; the native HUD is transparent at rest and animates between full and mini.

## [0.3.0-beta.16] - 2026-10-22

- OpenCode Go is its own tool with a pricing card and 5-hour, weekly and monthly quota card; the Z.AI Coding Plan key is also read from OpenCode 2.
- The HUD is now the product: the full dashboard is off by default (`BURNRATE_ENABLE_DASHBOARD=1` restores it) and the app starts hidden. Collection stays active while the HUD is open; meters hold their last reading, dimmed; Grok collection is about 5x faster.
- Fixed a Grok crash when a session had both unified-log rows and a signal total.
- Removed Cursor support (its usage duplicates SuperGrok).
- Migration: each database removes its recorded Cursor rows once, after a verified backup; a saved Cursor plan groups with SuperGrok.

## [0.3.0-beta.15] - 2026-10-20

- HUD quota and activity polling starts without importing transcript history; historical collection runs only for a visible dashboard.
- Live-stream database and hub reads moved off the web server's event loop.

## [0.3.0-beta.14] - 2026-10-19

- Fixed a console window opening every 5 minutes; install uses a windowless launcher.
- Tracks every signed-in Claude Code account with its own quota lane in the dashboard and HUDs.

## [0.3.0-beta.13] - 2026-10-19

- Freshness alarm for failed or stale sources, held meters, hub sync failure and stalled collection; a watchdog restarts a stalled service (max 3 per hour).
- Dashboard, Sidecar HUD and setup wizard redesigned as one "Instrument" system with dark and light themes, segmented quota meters and provider logos.
- Faster passes: unchanged OpenCode, ZCode, Grok and Claude Code files are not re-read; `dashboard.log` rotates at 5 MB. Fixed the Traycer source failing every pass.

## [0.3.0-beta.9] - 2026-10-14

- Central account hosting on the hub: any computer logged into the account syncs usage, quotas and subscriptions. Setup simplified to two steps.

## [0.3.0-beta.8] - 2026-10-14

- Five-step setup wizard (computer identity, hub and spoke with pairing codes, harness scan, plan presets, HUD preferences).
- Multi-computer sync hub with per-computer filtering; native desktop shell with system tray and a frameless always-on-top Sidecar HUD.
- Run-dry pace on every capacity lane with once-per-window alerts and quiet hours.
- Added pricing for Claude Opus 5.5, Sonnet 5.5, Haiku 5.5 and GPT-6.1 Sol.
- Fixed Antigravity quota calls using an old token, and one 259-character path failing a whole local ingest.

## [0.3.0-beta.6] - 2026-09-20

- Added dated published-rate aliases for current Cursor, OpenCode, ZCode, xAI and OpenAI models, with explicit gaps where time-of-day pricing cannot be represented.

## [0.3.0-beta.5] - 2026-09-10

- Added an in-app Action Center for quota thresholds, source failures and missing pricing, with acknowledge, snooze and history.

## [0.3.0-beta.4] - 2026-09-09

- Added Plans & Value: prorated cost, recorded API-equivalent usage, reference multiples, shared-tool grouping and unassigned usage.

## [0.3.0-beta.3] - 2026-09-08

- Model-specific Codex quota pools stay separate from the weekly card; expired or unverified quota values are hidden.

## [0.3.0-beta.2] - 2026-09-08

- Added manual Antigravity cache and Cursor JSON export input, and an optional Claude status-line bridge (off by default).
- Missing automatic harness defaults count as not detected; missing configured locations and real access errors stay visible failures.
- Wider Codex, Claude, Grok and ZCode layout support, preserving old event IDs; fixed duplicate and identity handling across collectors; restored incremental Grok reads.

## [0.3.0-beta.1] - 2026-09-08

- Added an optional Connect harness wizard with bounded local discovery, and explicit provider API setup using Windows Credential Manager (no borrowing of native credentials).
- Subscription management redesigned as a list and step wizard. Measured history is preserved when a connection is disabled.

## [0.2.0-beta.3] - 2026-09-07

- Fixed summary crashes when a heatmap event has unavailable pricing; unknown values are excluded from dollar totals.

## [0.2.0-beta.2] - 2026-09-07

- Separated usage value, configured plan accrual and provider-reported charges; fixed heatmap units and keyboard interactions.
- Security: native credential usage requires explicit consent.
- Migration: UTC ordering is preserved through schema 11.

## [0.2.0-beta.1] - 2026-09-06

- Added effective-dated subscription management in the browser with historical correction previews, optional onboarding and persisted source diagnostics.
- Migration: the schema 10 upgrade is backup-gated.

## [0.1.2-beta.1] - 2026-09-06

- Fixed stuck refresh state and overlapping polling; Back and Home keep the current navigation and range.

## [0.1.1-beta.1] - 2026-09-06

- Fixed stale time-range snapshots; summaries render without waiting for diagnostics; added the GPT-6 Astra Standard rate card. No provider routing or schema change.

## [0.1.0-beta.1] - 2026-09-04

Initial public beta: a local-first Windows dashboard for AI coding-agent token usage, cache efficiency, subscription capacity and published-rate cost equivalents. Reads harness-local files and optional read-only provider APIs, stays off the inference path, needs no BURNRATE account. Licensed under Apache-2.0.

- `burnrate` command-line tool and a localhost dashboard; Codex, Claude Code, OpenCode and ZCode read locally, experimental adapters for Cursor, Anthropic, Antigravity, Traycer and Grok.
- Usage priced from effective-dated rate cards, keeping exact, derived, unpriced and unavailable distinct; plan amounts are user-entered and prorated, not billing.
- Windows start, stop, install and uninstall helpers; uninstall keeps the database unless asked to purge it.
- Security: the default listener is localhost only; credentials are never logged, returned by the API or copied into SQLite; Claude OAuth credential-file refresh is off unless opted in.
