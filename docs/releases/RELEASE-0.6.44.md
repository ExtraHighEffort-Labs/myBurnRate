# myBurnRate 0.6.44

This release explains your numbers. It shows what a total may be missing, what changed since the period before, how a project is doing against a monthly target, and what another plan price would mean for the same usage. Your settings, connected tools and history stay.

## Get the update

| Installation | Next step |
| --- | --- |
| Installed Windows app on 0.6.41 or newer | Open **Settings → General → Check for updates → Install & restart**. |
| New Windows 10 or 11 installation | [Download the x64 installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.44/myBurnRate_0.6.44_x64-setup.exe). |
| Installed Windows app on 0.6.40 or older | Download the installer once and run it over your copy. Your history stays. |
| Python 3.12 on Windows or Linux | [Download the wheel](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.44/burnrate-0.6.44-py3-none-any.whl) and install it in your existing environment. |

Portable copies are updated by hand.

**If you run your own hub,** update it before the computers that send to it. With an older hub, **What changed** covers only the computer you are using and says so. Late usage is marked only for usage the hub receives after its update.

## What is new

- **What's included?** on Spend lists what a total may be missing: models without a price, incomplete token counts, computers that are offline, tools that could not be read and usage waiting to sync. Each has its own button where the app can help. The button on Spend changes to **May be incomplete** or **Why unpriced?** when that applies. It replaces the **Subtotal** label.
- **What changed** compares today, the last 7 days or this month so far with the same length of time before it. It shows which projects, tools and models moved, and keeps a provider's price change apart from more or less usage.
- **Monthly usage targets.** Open a project in Spend and choose an API value for one month. You see how much is used and an estimate for the end of the month, and get one notification at the early warning and one at 100%. A target is not a spending limit.
- **Try another price** in a plan's card shows what a different monthly fee would mean for the same usage. It saves nothing, and it does not know the other plan's limits.
- **What works with each tool** in **Settings → Sources** and in setup lists usage, API value, limits, balance and what each tool needs.
- Source details no longer promise limits for GitHub Copilot CLI, Qoder, MiniMax Agent and Traycer, which give usage only.

The [changelog](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.44/CHANGELOG.md) has everything.

## Known limits

- The installer is not code-signed, so Windows may warn you. If Smart App Control is on, Windows blocks it. [More about Windows warnings](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.44/docs/install.md#windows-warnings)
- A total can only cover usage the app could read. Some usage is not counted, such as the request with which Claude Code shortens a long thread. [What is not counted](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.44/docs/providers.md#usage-that-is-not-counted)
- Usage targets are saved on the computer where you set them, and only that computer notifies you. Projects are matched by name.
- Linux gets a basic window without limits, forecasts or the new cards.
- Tools inside WSL are not read by the Windows app.

## Verify the files

The installer and wheel include update signatures. Use the [verification guide](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.44/docs/install.md#verify-a-download) and [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.44/SHA256SUMS) before a manual installation.
