# myBurnRate 0.6.47

The Windows app can now release its browser processes while it sits in the tray. Your usage keeps updating in the background.

## Get the update

| Installation | Next step |
| --- | --- |
| Installed Windows app on 0.6.41 or newer | Open **Settings → General → Check for updates → Install & restart**. |
| New Windows 10 or 11 installation | [Download the x64 installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.47/myBurnRate_0.6.47_x64-setup.exe). |
| Installed Windows app on 0.6.40 or older | Download the installer once and run it over your copy. Your history stays. |
| Python 3.12 on Windows or Linux | [Download the wheel](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.47/burnrate-0.6.47-py3-none-any.whl) and install it in your existing environment. |

Portable copies are updated by hand. If you have 0.6.45, update directly to 0.6.47. The 0.6.46 desktop build was never published.

If you run your own hub, update it before the computers that send to it.

## What is new

- The Windows installer and portable app now use WebView2 directly through a Rust library. The dashboard still has Settings, account pairing, Quick Peek and the tray menu. Installed copies keep the in-app updater.
- When the full window opens first, the compact tab loads the first time you ask for it. With both windows hidden in the tray for 30 seconds, the app can release WebView2. Reopening the dashboard then reloads it.
- The local Windows service loads the dashboard as needed. Collection does less work on unchanged files and saves usage in batches.

The update keeps your history, preferences and paired computers. It uses the same database format as 0.6.45.

## Known limits

- Leaving the compact tab visible keeps WebView2 running. Minimizing to the taskbar also keeps the window loaded.
- The Python package keeps its existing window renderer.
- The installer is not code-signed, so Windows may warn you. If Smart App Control is on, Windows blocks it. [More about Windows warnings](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.47/docs/install.md#windows-warnings)
- A total can only cover usage the app could read. Some usage is not counted, such as the request with which Claude Code shortens a long thread. [What is not counted](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.47/docs/providers.md#usage-that-is-not-counted)
- Usage targets are saved on the computer where you set them, and only that computer notifies you. Projects are matched by name.
- Linux gets a basic window without limits, forecasts or the new cards.
- Tools inside WSL are not read by the Windows app.

## Verify the files

The installer and wheel include update signatures. Use the [verification guide](https://github.com/ExtraHighEffort-Labs/myBurnRate/blob/v0.6.47/docs/install.md#verify-a-download) and [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.47/SHA256SUMS) before a manual installation.
