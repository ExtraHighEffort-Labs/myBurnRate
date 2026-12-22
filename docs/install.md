# Install myBurnRate

Choose the [Windows installer](#windows) or the [Python package](#macos-and-linux). If you already have myBurnRate, follow the [update instructions](#update-an-existing-installation) for your installation type.

## Windows

1. Download [myBurnRate 0.6.42 for Windows 10 or 11, x64](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/myBurnRate_0.6.42_x64-setup.exe).
2. [Verify the file](#verify-a-download). Windows may display an unknown publisher because this version has no Authenticode signature.
3. Run the installer and open **myBurnRate** from the Start menu. It installs for your account under `%LOCALAPPDATA%\Programs\BURNRATE`. Your database lives separately in `%LOCALAPPDATA%\BURNRATE`.
4. Go to [Connect your tools](#connect-your-tools).

### Windows PowerShell

For a scripted installation, download the release’s [PowerShell helper](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/install-native.ps1). Open PowerShell in the download folder. Inspect the script and verify its provenance with [GitHub CLI](https://cli.github.com/) before running it.

```powershell
gh attestation verify .\install-native.ps1 --repo ExtraHighEffort/myBurnRate --source-ref refs/tags/v0.6.42
```

After verification, run `.\install-native.ps1` if your local policy allows it. The helper installs the **latest** compatible Windows release. It checks the installer’s release URL, filename, size, SHA-256 digest and update signature. Use the versioned installer above to stay on a specific version.

## macOS and Linux

Use **CPython 3.12** with Tk support and a graphical desktop. The Windows installer is separate. If `python3.12 -m tkinter` cannot open a small test window, install Tk support for your Python distribution first.

Download the [0.6.42 wheel](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/burnrate-0.6.42-py3-none-any.whl), [verify it](#verify-a-download) and open a terminal in the download folder. These commands create a dedicated environment and launch a demo with sample data.

```bash
python3.12 -m venv ~/.venvs/myburnrate
source ~/.venvs/myburnrate/bin/activate
python -m pip install ./burnrate-0.6.42-py3-none-any.whl
burnrate desktop --demo
```

Close the demo and run `burnrate desktop` for your own data. In a new terminal, run `~/.venvs/myburnrate/bin/burnrate desktop`. The same wheel works in a Windows Python 3.12 environment. See [CLI and configuration](configuration.md) for advanced use.

## Verify a download

Get the file and [SHA256SUMS](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/SHA256SUMS) from the same [release](https://github.com/ExtraHighEffort/myBurnRate/releases/tag/v0.6.42). Run the command for your file from the download folder. GitHub CLI verifies its build provenance against the release tag.

```powershell
gh attestation verify myBurnRate_0.6.42_x64-setup.exe --repo ExtraHighEffort/myBurnRate --source-ref refs/tags/v0.6.42
```

```bash
gh attestation verify burnrate-0.6.42-py3-none-any.whl --repo ExtraHighEffort/myBurnRate --source-ref refs/tags/v0.6.42
```

To check the bytes, compare the entire SHA-256 value with the line for that exact filename in `SHA256SUMS`.

| Platform | Command |
| --- | --- |
| Windows PowerShell | `Get-FileHash .\myBurnRate_0.6.42_x64-setup.exe -Algorithm SHA256` |
| macOS | `shasum -a 256 burnrate-0.6.42-py3-none-any.whl` |
| Linux | `sha256sum burnrate-0.6.42-py3-none-any.whl` |

Stop if a check fails. Download a fresh copy from the release page or [report a problem](https://github.com/ExtraHighEffort/myBurnRate/issues). Learn how [Windows signing and update signatures](code-signing.md) differ.

## Connect your tools

1. Open **Settings → Sources → Auto-detect**.
2. Review the file locations and capabilities. Select the tools you want and choose **Connect**.
3. Check **Overview** for limits and **Spend** for usage. If a tool is missing, use the [source guide](providers.md#connecting-sources). If the first scan returns nothing, see [troubleshooting](troubleshooting.md#empty-hud-right-after-install).

## Update an existing installation

| Installation | How to update |
| --- | --- |
| Installed Windows app or managed Python desktop | Open **Settings → General → Check for updates → Install & restart**. |
| Python virtual environment | Activate the original environment and run `python -m pip install --upgrade ./burnrate-0.6.42-py3-none-any.whl` from the folder containing the verified wheel. |
| Portable copy | Update manually. Close the application first and [back up your data](troubleshooting.md#backup-and-restore). |

Versions 0.6.40 and 0.6.41 can download 0.6.42 from the existing release repository. If an earlier version rejects a redirect, use the [release downloads](https://github.com/ExtraHighEffort/myBurnRate/releases/latest) once, keeping the same installation type. The [desktop guide](native-app.md#install-and-update) explains which addresses and signatures the updater accepts.

## Uninstall

- **Windows installer** — Remove myBurnRate through **Settings → Apps → Installed apps**. Leave the data removal option unchecked to preserve your history.
- **Python package** — Activate the environment where you installed it and run `python -m pip uninstall burnrate`.

### Optional permanent data removal

Uninstalling the app and deleting your records are separate decisions. If you also want to erase your data, [make a backup](troubleshooting.md#backup-and-restore) and follow [How to wipe](privacy.md#how-to-wipe) while the command-line tools are still available. Review any hub copies and backups separately.
