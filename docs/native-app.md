# Native Desktop App

The desktop window is a compact, frameless interface on Edge WebView2 with offline-bundled **Inter**, **Manrope** and **JetBrains Mono** fonts; no CDN or font network calls. If WebView2 is missing on Windows, myBurnRate says so when it opens and offers Microsoft's download page or the basic Tk/ttk window.

## Opening & CLI flags

Launch **myBurnRate** from the Start Menu or Desktop shortcut, or from a Python 3.12 install. The installer also adds **myBurnRate (sample data)** to the Start Menu: it opens the app with made-up data and reads nothing from your computer.

```powershell
burnrate desktop                  # Normal window (starts the local service if needed)
burnrate desktop --demo           # Synthetic 30-day dataset; no collection or network
burnrate desktop --check-only     # Verify native widget support
burnrate desktop --port 17331     # Specific local port (default BURNRATE_PORT or 17331)
```

If a security product blocks an unsigned frozen binary on a source install, run `pythonw -m spend_app desktop` instead of adding antivirus exclusions.

Closing the window keeps the service collecting and minimizes to the tray. After an upgrade, restart any older background service so the desktop connects to the matching backend. (`BURNRATE_USAGE_ONLY=1` disables quota polling, live-agent polling, forecasts and notifications.)

## First-run setup

A guided setup opens on first launch (**Set up later** skips it; reopen from Settings):

1. **This computer:** name it and choose **Just this computer** (no account), **Join my hub** (self-hosted hub or Cloud account) or **Make this the hub**.
2. **What we found:** detected tools, whether usage and plan meters are live, and switches for the default-on quota endpoints (Z.AI, OpenCode Go, Muse Code). Extra Claude accounts and OpenCode profiles get their own rows.
3. **Plans & balances:** confirm suggested plan prices; connect optional OpenRouter or DeepSeek keys in **Settings → Sources**.
4. **Check:** preview HUD cards, set notifications (**Send a test**), **Copy diagnostics**, finish. Collection runs in the background meanwhile.

## Everyday use

The window shows one view at a time. From about 690 px wide it shows two side by side, and from about 1,110 px all three. **Focus one view** in the **…** menu goes back to one.

### Overview

**Overview** answers one question: when does your main tool run out, and what covers the gap? The headline says it in a sentence, with the time left and the length of the gap.

- **Pace** shows what happens if you work slower or faster, from 0.5× to 2×. Turn the dial, use **−** and **+**, or the arrow keys. This only changes what is on screen.
- The row under the headline names a tool that stays available for the whole gap. **Preview** marks the gap as covered. You still switch tools yourself. When no single tool covers it, the row says so.
- **Availability** puts the main tool and the next two on one clock, for 4 hours, 36 hours or 7 days. Blue means the tool has room, grey means it is empty and the orange dot marks the run-out. Point at a line, or use the arrow keys on the ruler, to read every tool at that moment. Escape returns to now. The button beside the ranges shows every tool on the clock.
- **Other tools** lists what each remaining tool has left. Drag them with a mouse, or press Alt+Up or Alt+Down, to change their order. **Settings → General** resets it.
- Select any tool for its limits, reset times, model breakdown and token or credit readings. **Make primary** keeps that tool in the headline. Without a choice, the headline follows the tool that needs attention first.
- A tool without enough readings has no forecast. BURNRATE never calls it clear and never suggests it as a backup.

### Spend

**Spend** shows the API-equivalent value of recorded usage for the selected computer and period, as an amount or as tokens. Point at a bar, or use the arrow keys, Home and End, to read one interval. Select a bar for the runs behind it.

- **What if one model did it all?** prices the same tokens at another model's list price. **Customize** replays only some models, or only part of their usage. It covers usage with a known price and token split, and another model may need more or fewer tokens for the same work.
- **Models**, **Projects** and **Tools** list where the amount went. Select a row for its tokens, cache share and runs. **Details** holds the longer analysis: live sessions, token mix, potential savings, the activity heatmap and charts you can move through with the arrow keys.
- Projects are named after the folder a session ran in. An older hub cannot send run history, so the list then covers only this computer and says so.
- A **Subtotal** leaves out usage without a price. Select it for the affected models and any known counts. **Refresh pricing** is a separate action and applies to saved history. BURNRATE shows billed credits only when the source supplies them.
- Long model lists have a search field and sorting. Unknown figures sort last. **Unpriced** finds models without a price.

The **Today** headline starts at local midnight. The detailed **Last 24 hours** breakdown is a rolling window. Older hubs may supply only the rolling window for a selected tool. The headline labels that case. Published API rates are marked with ≈ and kept separate from missing rates and subscription charges.

### Plans

**Plans** compares the API-equivalent value of all tools with plan cost over the same days. It always covers every computer and has its own period, so a one-day Spend view never judges a monthly fee. A + marks a lower bound. Plans that share a source appear as one row, because the logs cannot tell them apart.

**Simulate** tries pausing plans. It shows what you would save and which gaps would lose their backup. It never changes or cancels a plan.

### Menu, search and Diagnostics

The **…** menu holds search, **Refresh now**, the computer scope, **Sources & diagnostics**, **Run-out reminders**, **Plan prices**, **Copy weekly card**, the theme, **Keep on top** and **Settings**. Ctrl+K searches tools, models, projects and actions. In a long **Sources** list, press Ctrl+F to search provider and profile names.

**Diagnostics** shows freshness, recovery actions and the support bundle. Expand **What was counted?** for seven days of local collection evidence. **Needs review** filters to missing rates, incomplete events and partial or failed reads. A quiet source or a historical parse note alone does not indicate missing calls.

## Floating corner pill (mini monitor)

The mini monitor button in the title bar (or **Show tab** in the tray) collapses the app to a `40 px` always-on-top capsule with no taskbar button. It names one tool with its time left, return time, share left or balance, plus today's spend. A count appears when other tools are out or about to run out. Hover or focus unfurls a card with the run-out, its backup, other tools at risk, today's spend, **Refresh** and **Open BURNRATE**. The names of backups come from the main window's real forecast, never from a pace or a pause you are trying out. Drag it to any screen edge. It can fade when idle, and the app remembers which surface you left open.

## Pace forecasts & desktop notifications

Windows with a known reset and fresh samples get a forecast (`hours remaining = (100 − percent used) / percent per hour`). Samples record at most once a minute for 48 hours; velocity uses the last 60 minutes (24 hours if flat, or measured token burn when quota polling is stale); idle minutes never raise false alerts. **Comfortable** = runs dry after reset; **tight** (amber) = within 12 hours of reset; **will run dry** (red, e.g. `dry in ~38h (6h before reset)`) = earlier. Windows without resets (OpenRouter/DeepSeek balances, Desktop-only Claude history) are excluded.

Native Windows notifications (`spend_app/notify.py`) fire even with the window closed, once per window or outage, when:

- a window crosses its alert threshold (default **90%**, optional **97%**);
- a window is projected to run dry before reset (once ≥50% used);
- a meter is held or stale for over 1 hour (excluding closed Antigravity / idle Muse);
- hub sync has failed for over 15 minutes.

Quiet hours default to **22:00–07:00** in `SPEND_TIMEZONE` (bypassed if run-dry is under 2 hours away). Toggle kinds in Settings/Setup, or `BURNRATE_DESKTOP_NOTIFICATIONS=0` for none.

## Install and update

Start with [installation and verification](install.md) for Windows, macOS and Linux. The desktop uses **BURNRATE** in its window and data folder. The project and downloads use **myBurnRate**.

`myBurnRate_<version>_x64-setup.exe` installs per user (no admin prompt) into `%LOCALAPPDATA%\Programs\BURNRATE` with Start Menu and Desktop shortcuts; data stays in `%LOCALAPPDATA%\BURNRATE`. `/S` installs silently. Uninstalling keeps your data unless you opt in interactively.

Installed copies (`BURNRATE.installed` beside `BURNRATE.exe`) check about a minute after launch and daily. You can also use **Settings → General → Check for updates**.

Version 0.6.41 first requests `releases/latest/download/native-latest.json` from `ExtraHighEffort-Labs/myBurnRate`. If that first request returns HTTP 404, it requests the feed from `ExtraHighEffort/myBurnRate`. A malformed response, a failed signature check or an unexpected redirect stops the update. The Windows installation script uses the same two release locations.

**Install & restart** downloads to `%LOCALAPPDATA%\BURNRATE\updates` and runs silently (`/S /UPDATE`) only after every check passes.

- an exact versioned download URL from either pinned repository, with HTTPS redirects restricted to their release paths and GitHub release-asset hosts,
- size ≤ 300 MiB matching the feed's `size` and `sha256`;
- Ed25519 minisign signature from the pinned app key over the exact installer filename;
- version strictly newer than the running build;
- if the running executable is Authenticode-signed, a valid signature from the same publisher.

Managed Python installs (`%LOCALAPPDATA%\BURNRATE\native-python`) use the same flow for signed release wheels, backing up the database and runtime first and rolling back on failure. A file that fails verification is deleted at once. `BURNRATE_NO_UPDATE_CHECK=1` disables all checks (see [privacy.md](privacy.md#update-checks-native-app)).

## Build the portable app and installer

```powershell
python -m pip install pyinstaller==6.22.3
python packaging/build_native.py                      # portable zip (+ installer if makensis is on PATH)
python packaging/build_native.py --require-installer  # fail if NSIS is missing
```

Outputs land in `packaging/build/`: `native/BURNRATE/BURNRATE.exe` (keep `_internal` beside it), `BURNRATE-native.zip`, and `myBurnRate_<version>_x64-setup.exe` (via [NSIS](https://nsis.sourceforge.io/) or `BURNRATE_MAKENSIS`). The build also writes `THIRD_PARTY_LICENSES.txt` for everything in the bundle. It stops if a package has no license text; add the official text to `packaging/licenses/` and name it in `packaging/third_party_licenses.py`. Signing: [code-signing.md](code-signing.md#signing-a-local-native-build). Verify a frozen build with `BURNRATE.exe --demo --smoke-test` or `python scripts/smoke-native.py`.
