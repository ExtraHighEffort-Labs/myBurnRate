# myBurnRate 0.6.42

This maintenance release keeps older update links working while removing retired account details from the updater and installation scripts. You can keep your settings, connected tools and usage history.

## Get the update

| Installation | Next step |
| --- | --- |
| Installed Windows app or managed desktop on 0.6.40 or 0.6.41 | Open **Settings → General → Check for updates → Install & restart**. |
| New Windows 10 or 11 installation | [Download the x64 installer](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/myBurnRate_0.6.42_x64-setup.exe). |
| Python 3.12 on Windows, macOS or Linux | [Download the wheel](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/burnrate-0.6.42-py3-none-any.whl) and install it in your existing environment. |

Portable copies require manual updates. If an older client reports an unexpected redirect, update manually once using the same installation type.

## What changed

- The desktop updater and Windows installation script recognize a historical repository address without contacting it. Both continue to check the filename, size, checksum and update signature.
- The Hub deployment helper validates the existing image owner before replacing a pinned image. No configuration change is needed.

## Verify the files

The installer and wheel include update signatures. Windows may show an unknown publisher because Authenticode signing is separate. Use the [verification guide](https://github.com/ExtraHighEffort/myBurnRate/blob/v0.6.42/docs/install.md#verify-a-download) and [SHA256SUMS](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/SHA256SUMS) before a manual installation.

[Installation](https://github.com/ExtraHighEffort/myBurnRate/blob/v0.6.42/docs/install.md) · [Troubleshooting](https://github.com/ExtraHighEffort/myBurnRate/blob/v0.6.42/docs/troubleshooting.md) · [Changelog](https://github.com/ExtraHighEffort/myBurnRate/blob/v0.6.42/CHANGELOG.md)
