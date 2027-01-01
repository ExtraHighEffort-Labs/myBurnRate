# Desktop app guide

This guide is for the Windows window. Linux gets a [basic window](install.md#linux) with tokens and API value only.

- [Overview](#overview): when does my tool run out, and what can I use then?
- [Spend](#spend): what did my usage cost at API prices?
- [Plans](#plans): what do I pay for, and do I use it?
- [Pace forecasts and notifications](#pace-forecasts--desktop-notifications)
- [Mini monitor](#mini-monitor)
- [Settings and Diagnostics](#settings-and-diagnostics)
- [Install and update](#install-and-update)
- [Command-line options](#command-line-options)
- [Build the app](#build-the-portable-app-and-installer)

## The window

The app has three views: **Overview**, **Spend** and **Plans**. A wider window shows two or three of them side by side. **Focus one view** goes back to one.

The title bar holds the refresh button, the computer choice, search, the theme, the mini monitor button, **Focus one view**, the share button and the **…** menu. Press Ctrl+K to search tools, projects, models and actions.

The refresh button also shows how fresh the numbers are, for example **Live** or **Cached**. [What each word means](troubleshooting.md#troubleshooting)

Closing the window keeps the app in the tray. **Quit** closes the window and the tray icon. The background service keeps recording and sending notifications. [How to stop it](troubleshooting.md#stop-the-background-service)

## Workload reports

In the [local workload preview](workloads.md), open **Plan a workload** in Overview, **Efficiency**, **Heatmap** or **Weekly report** in Spend, and **Renewals & resets** in Plans. **Share** previews the last completed week. Choose the picture's contents before you copy it. You can also find each report with Ctrl+K.

## Overview

The headline is about one tool. Without a choice from you, it is the tool in use that runs out first. **Make primary** on a tool's card keeps that tool there. **Choose automatically** undoes it.

| On screen | Meaning |
| --- | --- |
| **Codex runs out around 3:30 PM** | At the current pace a limit reaches 100% within 4 hours. |
| **Codex is out until 4:34 PM** | A limit is used up. It refills at that time. |
| **Codex lasts at least 4 hours** | No gap in the next 4 hours. The line below names the next one. |
| **Codex is clear for 7 days** | No gap in the next 7 days, as far as the forecast reaches. |
| **Codex has 54% left** | There is no forecast yet. You see the last reading. |

A **gap** is the time between running out and the refill.

**The row under the headline** names a tool that has room for the whole gap. **Preview** marks the gap as covered on screen. You switch tools yourself. When no tool has room for the whole gap, the row says **No backup covers this entire gap**.

**Pace** answers "what if I work slower or faster?", from 0.5× to 2.0×. Turn the dial, use **−** and **+**, or press the arrow keys. It changes only what you see. It appears once a tool has a measured pace.

**Availability** shows your tools on one time line for 4 hours, 36 hours or 7 days. Blue means the tool has room. Grey means it is out. Point at a line to read a moment. The button beside the ranges shows every tool.

**Other tools** lists what the rest have left now, in 1 hour and in 4 hours. Drag to change the order, or press Alt+Up and Alt+Down. **Not on** means the app has not asked for that limit, because it needs [your OK](providers.md#limits-read-with-a-saved-sign-in) first.

Select any tool for its limits, reset times and models.

A tool without enough readings has no forecast. The app never calls it clear and never suggests it as a backup.

## Spend

**Spend** shows what your recorded usage would cost at public API prices. It is an estimate, not a bill.

- Choose **Today**, **7 days**, **Month** or **All**, and **$** or **Tokens**. **Today** starts at midnight. **Month** is the calendar month.
- Point at a bar to read it. Select it to see the runs behind it.
- **Models**, **Projects**, **Tools** and **Details** break the amount down. Projects are named after the folder a session ran in.
- **Run history** has **Save CSV**.
- The strip below the chart, such as **$42.00 more than the 7 days before**, opens **What changed**.

A **+** after an amount, such as `$12.50+`, means some usage has no known price. The real value is higher. Select **May be incomplete** to see which models. [Why a price is missing](troubleshooting.md#a-price-shows-)

**What's included?** opens a card for the period, computers and tool you have selected. It opens on how many things there are to check, then lists each one with a button where the app can help. The button itself says **May be incomplete** when part of the usage has no price or your other computers could not be read, and **Why unpriced?** when nothing has a price.

- **Prices:** events without a price, and their models.
- **Token counts:** events whose tool did not record all of its tokens, and how many of them have no value. Refreshing pricing cannot restore them.
- **Computers:** the ones that are offline, and when each was last seen. Usage since then may be missing.
- **Tools on this computer:** the ones the app failed to read, or has not read for a while. This is checked once, when you open the card.
- **Sync:** events on this computer that your sync server does not have yet. It counts as a gap only when sync is not working.

Fixing one does not clear the others. The card covers recorded usage only, so it never calls a total complete: it cannot show usage that was never read. Some things are not available:

- Sources and waiting events are known only for the computer you are on, not for your other computers.
- The longer list of ranges, such as **Last 30 days**, does not count incomplete events separately.
- An older sync server does not separate a missing price from incomplete token counts. The card then says **without a value**.
- Figures from your sync server use its prices. **Refresh pricing** on this computer may not change them.

**What if you used another model?** estimates the API value of each request at the selected model's current rates. Requests already on that model keep their original value. For each switch, Spend keeps uncached input, cache reads, cache writes and output separate and checks the request's prompt length before adding up costs. Reasoning counts once, as part of output.

The list shows each model's rate for a million input and output tokens, plus the result of any comparison you have already made for this view. Any amount from a comparison is marked **Simulated**, with the original beside it. Choose **Reset** to go back.

Choose **Adjust** to switch one model or a share of its usage. A 50% preview applies half of each request's price difference. The chart shows each interval's change. Models with incomplete prices or token counts keep their original values. If your sync server cannot price individual requests, Spend keeps the original figures on screen. A different model may use more or fewer tokens in practice.

### What changed

This compares the period so far with the same length of time before it:

| Period | Compared with |
| --- | --- |
| **Today** | The same hours yesterday |
| **7 days** | The 7 days before |
| **Month** | The same part of last month. If last month was shorter, all of it, and the card says so |

The card lists the projects, tools and models that changed most. Usage without a project has its own row. The rows add up to the change in usage with a known price. **Not known** means that one of the two periods has no price at all. **Usage** is what more or less work did, and **Price changes** is what a provider's new price did. [How the two are told apart](pricing.md#usage-and-price-changes)

The card also names tools with their first recorded usage in this period, computers you added in it, and usage a computer sent more than a day late. That usage counts on the day it was used and is already part of the numbers.

What you do not get:

- **All** and the longer list of ranges have nothing to compare with.
- There is no percentage when your records do not reach back far enough, when the earlier period had no API value, or when some usage has no known price.
- Late usage is only marked when a sync server received it, after the server was updated to a version that keeps track. It is not shown while one tool is selected.
- A computer that has not synced lately is named, because its newer usage is still missing.
- If your sync server is older or cannot be reached, only this computer is compared, and the line says so instead of an amount.

### Monthly usage target

Open a project from **Projects** and choose **Set a monthly target** to pick an API value for one month. The card then shows this month's usage, how much of the target it is, and an estimate for the end of the month. A target is not a spending limit. It never stops a tool.

- It counts this calendar month in this computer's timezone, all tools and all connected computers, whatever period the card shows.
- You get one notification when the project passes the early warning (80% unless you change it) and one when it passes 100%. If it passes both at once, you get one. The next month starts again, and so does a target you change.
- The estimate continues the month's average pace. There is none in the first 3 days.
- The target is saved on the computer where you set it, and only that computer notifies you. Your sync server never gets the amount or the warning levels, but the app may ask it for that project's usage by name.

The card says **at least** and lists the reason under **What may be missing** when some usage may be missing: usage without a price or a project, your organization's API usage, a tool that could not be read, a sync that is behind, or another computer that is not connected. It says the estimate stays within the target only when it knows of nothing missing. It cannot see a tool that another computer failed to read.

Projects are matched by name. Two folders with the same name count as one project. Traycer records usage by chat, not by folder, so it does not count toward the target of the folder you worked in. You can set up to 40 targets. Usage without a project cannot have one. A target whose project is not in the list for the period you chose is shown below the list.

## Plans

**Plans** compares API value with what your plans cost over the same days. It has its own period and always covers all your computers.

`3.2× plan cost` means your usage would have cost 3.2 times as much at API prices. It is not money saved.

Two plans that use the same source share one row, because the records do not say which plan paid.

**Simulate** shows what pausing plans would save and which gaps would lose their backup. It never changes or cancels a plan. A plan is suggested as unused only after at least 14 days without recorded usage.

**Try another price** is in each plan's card. Enter a monthly price, or press a common one, to see how many times that price your usage is worth. Below it are the API value, your plan's cost and the other plan's cost for the same days, and the highest fee that costs no more than API prices. This is arithmetic only: it saves nothing and changes no plan.

- myBurnRate does not know the other plan's limits, so it cannot say whether that plan would cover your work. It shows what is left of your current limits now, not how much of them you used earlier.
- Plans that share a source are compared together, with one price for all of them.
- The card gives no conclusion, and says why, when some usage has no known price, plans share a source, the price covers only part of the period, the period is shorter than 14 days, only one computer is included, the report is a saved copy, or an older sync server does not send the plan's dates. With partly priced usage, the highest fee is "at least" the amount shown.

**No price saved** lists tools with API value but no plan price, when all your computers are included. Pay-as-you-go providers, and tools you cannot choose in **Settings → Plans**, are not listed.

Change plans and prices in **Settings → Plans**. **History** corrects an earlier price.

## Pace forecasts & desktop notifications

### How a forecast is made

1. The app reads how much of a limit is used and when it resets. It keeps at most one reading a minute, for 48 hours.
2. It measures how fast the number rose in the last 60 minutes. If it did not rise, it uses the last 24 hours. If that is flat too, it sees no run-out.
3. It divides what is left by that speed. Example: 60% used, rising 10% an hour, leaves 4 hours.
4. It compares that moment with the reset. If the limit resets first, there is no gap.

A tool can have several limits, such as 5-hour and weekly. The one that runs out first decides. A limit for one model family stops only that family. The headline then adds, for example, **Fable out**.

After each refill, the forecast assumes a full allowance and the same pace. It looks 7 days ahead.

When the readings are too old, the app uses the tokens recorded in your local files instead, if it knows enough to do so.

### What makes a forecast wrong

- **Your pace changes.** A heavy hour makes the run-out look closer. A break moves it away.
- **There are few readings.** Two readings at least a minute apart are the minimum. The forecast is weakest just after a reset or after the computer was off.
- **The last reading is old.** The tool's card shows when it was taken.
- **You use the same plan somewhere else.** The limit reading includes that use. The token fallback does not, unless that computer syncs with this one.
- **The provider changes a limit or resets it early.** The app sees it at the next reading.

Treat the time as an estimate and save your work before it.

### Words you may see

| Word | Meaning |
| --- | --- |
| **No pace forecast yet** | Not enough readings of a limit with a reset time. |
| **Needs a few readings** | The same, on a tool's card. |
| **At 1.0× pace** | The forecast uses your measured speed, without the Pace dial. |
| **Out now**, **Back …** | The limit is used up. It refills at that time. |
| **Clear until …** | There is room until that time. |
| **covered** | You previewed a backup for the gap. |

OpenRouter and DeepSeek balances have no reset. After a day of readings, their card estimates how long the balance lasts from the last 14 days of spending.

### Notifications

Windows notifications come from the background service, so they work with the window closed. Turn each kind on or off in **Settings → General**, and use **Send a test**.

| Kind | When |
| --- | --- |
| **A plan passes its alert level** | 90% of a limit is used. |
| **A plan will run out before it resets** | The forecast shows a gap and at least half the limit is used. |
| **A limit stops updating for over an hour** | The app cannot read it. |
| **Sync between computers keeps failing** | It has failed for 15 minutes. |
| **A tool stops being recorded** | Its files can no longer be read. |
| **A project passes its usage target** | This month's usage passed a warning level of [its target](#monthly-usage-target). Checked every 5 minutes. |

Each one is a title and one short line under the name and logo of myBurnRate. It appears once per limit period, problem or monthly target level. Between 22:00 and 07:00 only a run-out less than 2 hours away is sent. The others wait until 07:00. A target passed during the last night of a month is not sent, because its month is over by then. `BURNRATE_DESKTOP_NOTIFICATIONS=0` turns them all off. [How to set it](configuration.md#environment-variables)

## Mini monitor

Choose **Shrink to the mini monitor** in the title bar, or **Show tab** in the tray menu. The window becomes a small pill that stays on top of other windows. It shows one tool and what it has left.

Point at the pill for more tools, today's spend and **Refresh now**. **Pill limit** picks which limit it shows. **Auto** follows the most urgent one. Drag the pill to move it. In **Settings → General** you can make it see-through when you are not using it.

## Settings and Diagnostics

**Settings** has four tabs.

- **Sources:** the tools and balances the app reads. [Connecting sources](providers.md#connecting-sources) **What works with each tool** lists usage, API value, limits and balance for every tool, and the ones that are not supported. It is grouped by what each tool gives. Select a tool for the details, or search by name or by a related name, such as "GLM". Setup has the same list under **Other tools it can read**. It is a fixed list and does not say what is on your computer.
- **Computers:** use more than one computer. [Self-hosting](self-hosting.md)
- **Plans:** your plans and prices.
- **General:** theme, window, tray, mini monitor, notifications, a show/hide hotkey, updates and diagnostics.

**Sources & diagnostics** in the **…** menu shows what was read and when. **What was counted?** lists the last 7 days. **Needs review** filters it to missing prices and failed reads. **Run health check & repair** looks for problems and fixes the ones it can fix safely. **Export support bundle (.zip)** collects details for a bug report. [Read it before you share it](troubleshooting.md#get-help)

## Install and update

[Install the app](install.md) covers every platform, older versions and uninstalling.

`myBurnRate_<version>_x64-setup.exe` installs for your user only, without an administrator prompt. The program goes to `%LOCALAPPDATA%\Programs\BURNRATE`. Your data stays in `%LOCALAPPDATA%\BURNRATE`. For a silent installation, add `/S`.

An installed copy looks for a new version about a minute after it starts and then once a day. **Settings → General → Check for updates** looks now. **Install & restart** installs it. Nothing is installed until you choose that.

Before it runs a download, the app checks all of this:

- The file comes from the project's GitHub releases over HTTPS.
- Its size and SHA-256 match the release information. The limit is 300 MiB.
- Its signature matches the key built into the app.
- Its version is newer than yours.
- If your copy is code-signed, the new file is signed by the same publisher.

A file that fails a check is deleted. From 0.6.41, the app looks in `ExtraHighEffort-Labs/myBurnRate` first and uses `ExtraHighEffort/myBurnRate` when nothing is there. `BURNRATE_NO_UPDATE_CHECK=1` turns update checks off. [What an update check sends](privacy.md#update-checks-native-app)

A managed Python copy, if **Settings → General** shows one, updates with the same buttons. It backs up the database first and goes back to the old version if the update fails.

## Command-line options

These work with the [Python package](install.md#linux), also on Windows:

```powershell
burnrate desktop                 # open the window
burnrate desktop --demo          # open it with sample data; does not read your tools
burnrate desktop --check-only    # check that this computer can show the window
burnrate desktop --port 17331    # use this local port
```

The installed app has no `burnrate` command. `BURNRATE.exe` takes the same options, for example `BURNRATE.exe --demo`.

## Build the portable app and installer

Build on Windows with Python 3.12, the Rust x64 MSVC toolchain and Visual Studio C++ build tools. The build uses the versions pinned in `native/desktop/Cargo.lock`. The installer and portable app use the Rust WebView2 renderer and a Win32 tray. The Python package keeps its existing desktop backend.

```powershell
python -m pip install pyinstaller==6.22.3
python packaging/build_native.py                      # app folder and zip, plus the installer if NSIS is found
python packaging/build_native.py --require-installer  # stop if NSIS is missing
```

The files go to `packaging/build/`:

- `native/BURNRATE/BURNRATE.exe`. Keep the `_internal` folder beside it.
- `BURNRATE-native.zip`, the portable copy.
- `myBurnRate_<version>_x64-setup.exe`, made with [NSIS](https://nsis.sourceforge.io/). Set `BURNRATE_MAKENSIS` if `makensis` is not on your PATH.

The build stops when a bundled package has no license text. Add the official text to `packaging/licenses/` and name it in `packaging/third_party_licenses.py`.

Test the result with `BURNRATE.exe --demo --smoke-test` or `python scripts/smoke-native.py`. To sign it, see [Signing a local native build](code-signing.md#signing-a-local-native-build).
