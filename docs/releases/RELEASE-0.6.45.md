# myBurnRate 0.6.45

Before starting a long run, see how much of your remaining allowance it might use. The desktop preview uses your own history and runs forecasts locally.

## Get the update

| Installation | Next step |
| --- | --- |
| Installed Windows app on 0.6.41 or newer | Open **Settings → General → Check for updates → Install & restart**. |
| New Windows 10 or 11 installation | [Download the x64 installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.45/myBurnRate_0.6.45_x64-setup.exe). |
| Installed Windows app on 0.6.40 or older | Download the installer once and run it over your copy. Your history stays. |
| Python 3.12 on Windows or Linux | [Download the wheel](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.45/burnrate-0.6.45-py3-none-any.whl) and install it in your existing environment. |

Portable copies are updated by hand.

If you run your own hub, update it before the computers that send to it.

## What is new

- **Plan a workload** on Overview estimates how much allowance a task might use based on recent activity. Choose a model, reasoning effort, agent count and duration. Track a run and confirm the outcome to improve future estimates on this computer.
- Compare agent usage, find peak hours, review a week and check upcoming plan renewals and allowance resets.
- OpenRouter price updates now wait for stable readings and drop outdated cache discounts.

[How workload estimates work](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.45/docs/workloads.md)

## Known limits

- Forecasts depend on recorded activity and fresh provider readings. Tracking requires the all-computers view. Presets and confirmed outcomes stay on this computer.
- The installer is not code-signed, so Windows may warn you. If Smart App Control is on, Windows blocks it. [More about Windows warnings](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.45/docs/install.md#windows-warnings)
- A total can only cover usage the app could read. Some usage is not counted, such as the request with which Claude Code shortens a long thread. [What is not counted](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.45/docs/providers.md#usage-that-is-not-counted)
- Usage targets are saved on the computer where you set them, and only that computer notifies you. Projects are matched by name.
- Linux gets a basic window without limits, forecasts or the new cards.
- Tools inside WSL are not read by the Windows app.

## Verify the files

The installer and wheel include update signatures. Use the [verification guide](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.45/docs/install.md#verify-a-download) and [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.45/SHA256SUMS) before a manual installation.
