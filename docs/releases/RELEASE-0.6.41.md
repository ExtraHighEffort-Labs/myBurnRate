# myBurnRate 0.6.41

**Keep receiving updates as myBurnRate prepares for ExtraHighEffort Labs.** This version supports both release locations. Your settings and usage history stay in place. The project still publishes from [ExtraHighEffort/myBurnRate](https://github.com/ExtraHighEffort/myBurnRate).

## Choose your update

| If you use… | What to do |
| --- | --- |
| Installed Windows app or managed desktop on 0.6.40 | Open **Settings → General → Check for updates → Install & restart**. |
| Windows 10 or 11, first install | [Download the x64 installer](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.41/myBurnRate_0.6.41_x64-setup.exe). |
| Python 3.12 on Windows, macOS or Linux | [Download the wheel](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.41/burnrate-0.6.41-py3-none-any.whl) and install it in your existing environment. |
| 0.6.39 or earlier with a redirect error | Update manually once using the same installation type. Portable copies still require manual updates. |

## What changed

- The Windows updater and managed desktop check Labs first. They use the existing release feed only if the first request returns HTTP 404.
- An unexpected redirect, a failed signature check or an older version stops the update.
- Live pricing keeps separate cache information for each location.

## Verify your download

The installer and wheel each have an update signature and GitHub build provenance. Windows may show an unknown publisher because this installer has no Windows Authenticode signature. Check [SHA256SUMS](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.41/SHA256SUMS) and use [GitHub CLI](https://cli.github.com/) to verify the file you downloaded.

```shell
gh attestation verify myBurnRate_0.6.41_x64-setup.exe --repo ExtraHighEffort/myBurnRate --source-ref refs/tags/v0.6.41
```

For the Python package, substitute `burnrate-0.6.41-py3-none-any.whl` for the installer filename.

[Desktop guide](https://github.com/ExtraHighEffort/myBurnRate/blob/v0.6.41/docs/native-app.md#install-and-update) · [Troubleshooting](https://github.com/ExtraHighEffort/myBurnRate/blob/v0.6.41/docs/troubleshooting.md) · [Full changelog](https://github.com/ExtraHighEffort/myBurnRate/blob/v0.6.41/CHANGELOG.md)
