# myBurnRate 0.7.0

If you have months of usage, **Overview** and the **mini monitor** can now refresh faster. You may also notice shorter waits when you edit a workload estimate, reopen a report or sync a backlog of corrections.

## What changed

- **Overview** and the **mini monitor** read less history to show your limits and forecast when you might run out. If a refresh fails after you switch computers, the mini monitor remembers which computer you chose. It also clears yesterday's spend when the day changes.
- **Spend** can reuse prices for unchanged requests in the current hour. When you reopen **Run history**, **What changed** or a workload report, the app can reuse earlier calculations for your personal usage. Heatmaps format repeated labels once.
- In **Plan a workload**, changing the duration can give you a new estimate without repeating the analysis of past runs. You still need enough recent readings for a forecast. **Plans** skips looking up past resets when no plan needs them.
- **Settings → Sources** matches profiles and checks for recent activity with fewer lookups. Looking for active Codex sessions takes less time when you have many completed runs.
- Importing large **Grok Build** logs needs less memory. When a new chat arrives, myBurnRate can reuse results from unchanged chats in older **Traycer** histories. A scan can now find corrections even when the Traycer chat's sequence number stays the same.
- **Sync** stops rereading limits and running sessions for every batch once the hub accepts them. The app can add local limit readings to a saved hub report faster. Self-hosted multi-user servers can share calculations across reports for the same person within one refresh.
- **Today** and **Week** no longer scan old provider bills to refresh request usage. Billed totals are still calculated separately. If you restore a backup, the app checks the database before it reuses a saved calculation.
- A computer with a large sync backlog spends less time rechecking records it has already processed. The first maintenance pass can take longer. Later passes still verify an older entry against its replacement before removing it.
- The offline price list includes 18 dated OpenRouter entries already available through the live price feed. These rates give estimated API values. Earlier rates remain available for older requests.
- **In the background**, the Windows app checks transparency less often when both windows are hidden. Alert checks skip looking for an alternative tool when the notification would stay silent. The app also waits until Spend is visible to prepare previews for other date ranges. If you switch ranges immediately, you may have to wait for the first result.

## Where we measured a difference

We tested each change separately against 0.6.49 on Windows with synthetic data. Times are medians.

| Operation | 0.6.49 | With that change |
| --- | ---: | ---: |
| Live dashboard summary per refresh after the first load, with 1 million events over 400 days | 241 ms | 2.2 ms |
| Sync 12,000 corrections in 13 batches with 100,000 limit readings, excluding network time | 2.42 s | 0.59 s |
| Peak Python memory allocated to read 100,000 Grok Build log records containing 2,500 usage entries | 151 MiB | 1.6 MiB |

The dashboard timing covers the summary calculation only. The memory figure covers just the log reader. A single batch took about the same time to sync in both versions. If you have a short history or a slow connection, you may see little difference. Some first loads can take longer.

## Before you update

The update keeps your usage history, plans, settings and paired computers. Versions 0.6.37 through 0.7.0 use the same database version. [Back up your data](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/troubleshooting.md#backup-and-restore) before updating. Stop the background service before copying or restoring the data folder. Your system keychain holds saved keys separately.

If you run your own server, back it up and **update it before the computers that send to it**. Follow the instructions for a [Docker hub](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/self-hosting.md#update-the-hub), a [hub without Docker](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/self-hosting.md#update-a-hub-without-docker) or a [multi-user server](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/cloud-deployment.md).

## Get the update

| Installation | Next step |
| --- | --- |
| Installed Windows app on 0.6.41 or newer, including the managed Python runtime | Open **Settings → General → Check for updates**, then choose **Install & restart**. |
| Windows 10 or 11 x64, new installation or 0.6.40 and older | [Download the installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.0/myBurnRate_0.7.0_x64-setup.exe). You can run it over an existing installation. The [PowerShell installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/install.md#windows-powershell) always installs the latest release. |
| Python 3.12 on Windows or Linux | [Download the wheel](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.0/burnrate-0.7.0-py3-none-any.whl). Close the app, stop its background service and [upgrade with pip or uv](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/install.md#update-an-existing-installation) in your existing environment. |
| Portable copy or Windows source checkout | [Update by hand](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/install.md#update-an-existing-installation). Rebuild and replace the whole portable folder, or update your checkout and rerun the installer script. |

## Known limits

- Grok Build and Traycer support is experimental. If both record the same request, myBurnRate can still count it twice after Grok rotates its logs.
- If you restore a hub from a backup older than the retained sync history, it can still show events that were deleted later. Compare totals before relying on a restored hub. Limits and running sessions may take another sync to refresh.
- A corrected limit with the same timestamp or a change to the split between two matching bills can leave a cached value out of date. Restarting the background service clears its in-memory reports.
- The Windows app cannot read tools running inside WSL. The Linux window shows tokens and API value only. [Usage limitations](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/providers.md#usage-that-is-not-counted)
- The installer has no Windows publisher signature yet. Windows may warn you and Smart App Control can block installation. [More about Windows warnings](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/install.md#windows-warnings)

## Verify the files

The app checks update signatures for the installer and the wheel. Before installing by hand, [verify where the file was built and compare its checksum](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.0/docs/install.md#verify-a-download) against [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.0/SHA256SUMS).
