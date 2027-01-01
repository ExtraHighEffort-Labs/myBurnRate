# myBurnRate 0.7.1

**What would the same work cost on another model?** Open **Spend → What if you used another model?** and choose a model. The list shows input and output prices per million tokens, along with comparisons you’ve already run for this view.

To try moving half your work, choose **Adjust**, select the original model and set the share to **50%**. Spend applies half of each request’s price difference. Look for **Simulated** beside the original amount. **Reset** returns to your recorded usage. No requests are replayed and nothing changes on your provider account.

The estimate uses the same token counts and the selected model’s current rates. A different model may use more or fewer tokens. Requests without enough pricing or token information keep their original values.

## Other changes

- Your comparisons stay visible across automatic refreshes while usage is unchanged. Spend retries unavailable prices on the next refresh.
- The chart now labels its interval and peak. Filters sit above the chart and reports follow the breakdown.
- In Settings, use Home, End or a letter to navigate a list. Tab takes you to the next control.
- The download includes seven dated OpenRouter price updates from the existing public feed.

## Before you update

The update keeps your usage history, plans, settings and paired computers. Versions 0.6.37 through 0.7.1 use the same database version. [Back up your data](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/troubleshooting.md#backup-and-restore) before updating. Stop the background service before copying or restoring the data folder. Your system keychain holds saved keys separately.

If you run your own server, back it up and **update it before the computers that send to it**. Follow the instructions for a [Docker hub](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/self-hosting.md#update-the-hub), a [hub without Docker](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/self-hosting.md#update-a-hub-without-docker) or a [multi-user server](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/cloud-deployment.md).

## Get the update

| Installation | Next step |
| --- | --- |
| Installed Windows app on 0.6.41 or newer, including the managed Python runtime | Open **Settings → General → Check for updates**, then choose **Install & restart**. |
| Windows 10 or 11 x64, new installation or 0.6.40 and older | [Download the installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.1/myBurnRate_0.7.1_x64-setup.exe). You can run it over an existing installation. The [PowerShell installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/install.md#windows-powershell) always installs the latest release. |
| Python 3.12 on Windows or Linux | [Download the wheel](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.1/burnrate-0.7.1-py3-none-any.whl). Close the app, stop its background service and [upgrade with pip or uv](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/install.md#update-an-existing-installation) in your existing environment. |
| Portable copy or Windows source checkout | [Update by hand](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/install.md#update-an-existing-installation). Rebuild and replace the whole portable folder, or update your checkout and rerun the installer script. |

## Known limits

- Grok Build and Traycer support is experimental. If both record the same request, myBurnRate can still count it twice after Grok rotates its logs.
- If you restore a hub from a backup older than the retained sync history, it can still show events that were deleted later. Compare totals before relying on a restored hub. Limits and running sessions may take another sync to refresh.
- A corrected limit with the same timestamp or a change to the split between two matching bills can leave a cached value out of date. Restarting the background service clears its in-memory reports.
- The Windows app cannot read tools running inside WSL. The Linux window shows tokens and API value only. [Usage limitations](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/providers.md#usage-that-is-not-counted)
- The installer has no Windows publisher signature yet. Windows may warn you and Smart App Control can block installation. [More about Windows warnings](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/install.md#windows-warnings)

## Verify the files

The app checks update signatures for the installer and the wheel. Before installing by hand, [verify where the file was built and compare its checksum](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.7.1/docs/install.md#verify-a-download) against [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.1/SHA256SUMS).
