# Install myBurnRate

On Windows, use the [installer](#windows). On Linux there is a [basic window](#linux). macOS is not supported. To update a copy you already have, go to [Update an existing installation](#update-an-existing-installation).

## Windows

You need Windows 10 or 11 on an x64 PC. You do not need administrator rights.

1. Download [myBurnRate_0.6.43_x64-setup.exe](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.43/myBurnRate_0.6.43_x64-setup.exe).
2. [Check the download](#verify-a-download). This is worth a minute, because the installer is not code-signed yet.
3. Run it. If Windows stops you, read [Windows warnings](#windows-warnings).
4. Open **myBurnRate** from the Start menu or the desktop.

### The first start

The window opens on **Get started** and looks for your AI tools. It reads the files they already keep on this PC.

- **Tools found.** The list shows each tool and whether its limit can be read. Choose **Done**. Usage appears in about a minute.
- **One question, if you use Z.AI, OpenCode, Muse Code, `agy` or Traycer.** Setup asks whether to show how much is left of those plans too. For that it uses a sign-in or command the tool already has, so nothing happens until you say yes. Choose **Turn on all**, choose **Keep them off**, or use the switch of a single tool. You can change it later in **Settings → Sources**. [What each one reads and contacts](privacy.md#plan-checks)
- **Nothing found.** Install one of the [supported tools](providers.md), use it once and choose **Check again**. If your tool keeps its files somewhere else, choose **Choose a folder**. To look around first, choose **See it with sample data**.

A forecast needs at least two readings of a limit, taken a minute or more apart. If a tool shows **No pace forecast yet**, keep working and look again later.

Still empty? See [Troubleshooting](troubleshooting.md#empty-hud-right-after-install).

### Where things are

| What | Folder |
| --- | --- |
| The program | `%LOCALAPPDATA%\Programs\BURNRATE`, unless you chose another folder |
| Your data, settings, logs and backups | `%LOCALAPPDATA%\BURNRATE` |

The folders, the command and the wheel use the older name `BURNRATE` or `burnrate`.

### The other files in a release

Most people need only the installer. Each [release](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/tag/v0.6.43) also has these files.

| File | What it is for |
| --- | --- |
| `burnrate-0.6.43-py3-none-any.whl` | The Python package, for [Linux](#linux) or the command line |
| `install-native.ps1` | The [PowerShell installer](#windows-powershell) |
| `SHA256SUMS` | The checksum of every file, to [check a download](#verify-a-download) |
| Files ending in `.sig` | Signatures the app checks before it updates itself |
| `native-latest.json` | Tells the app which version is the newest |
| `burnrate-0.6.43.tar.gz`, `icon.ico` | The source code and the app icon |

### Windows warnings

The installer has no Windows code signature yet. Windows shows an unknown publisher and may stop it. [Check the download](#verify-a-download) before you go past a warning.

**"Windows protected your PC"** comes from SmartScreen. Choose **More info**, then **Run anyway**. If your organization manages the PC, that button can be missing.

**Smart App Control** is a separate Windows 11 feature. When it is on, it blocks unsigned apps it does not recognize. [Microsoft says](https://support.microsoft.com/windows/smart-app-control-faq-285ea03d-fa88-4d56-882e-6698afdb7003) you cannot allow a single app. You can wait for a signed version, or turn it off for the whole PC. Turning it off lowers protection for every app, and on older versions of Windows 11 you must reset the PC to turn it on again.

An antivirus program can also stop an unsigned app. Check the download, then use that program's own steps to allow it. Please [tell us](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues) which program it was.

### WebView2

The window uses Microsoft Edge WebView2. Windows 11 includes it, and so do most Windows 10 PCs. If it is missing, the app says **myBurnRate needs Microsoft Edge WebView2** and offers two choices.

- **Get WebView2** opens [Microsoft's download page](https://developer.microsoft.com/en-us/microsoft-edge/webview2/). Install the Evergreen Runtime, then open myBurnRate again.
- **Open the basic window** works without it. That window shows tokens and API value, with no limits or forecasts.

### Windows PowerShell

`install-native.ps1` downloads and installs the **latest** version. Before it runs the installer, it checks the address, size, SHA-256 checksum and update signature. For a fixed version, use the installer above.

1. Download [install-native.ps1](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.43/install-native.ps1) and read it.
2. Check where it came from with [GitHub CLI](https://cli.github.com/).

   ```powershell
   gh attestation verify .\install-native.ps1 --repo ExtraHighEffort-Labs/myBurnRate --source-ref refs/tags/v0.6.43
   ```

3. Run it. This allows only this one script and leaves your PowerShell policy as it is.

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install-native.ps1
   ```

Add `-NoLaunch` if you do not want the app to open afterwards. To install a file you already downloaded without a window, run `.\myBurnRate_0.6.43_x64-setup.exe /S`.

### Portable copy

Releases do not include a portable zip. You can [build one](native-app.md#build-the-portable-app-and-installer) from the source code. It makes `BURNRATE-native.zip`.

- Unzip the whole folder. `BURNRATE.exe` does not start without the `_internal` folder beside it.
- It keeps its data in `%LOCALAPPDATA%\BURNRATE`, the same place as an installed copy. It does not keep data beside the program.
- It can tell you about a new version, but it cannot install one.

## Try it with sample data

Sample data is made up. This mode does not read your tools or record any usage.

- **Windows.** Open **myBurnRate (sample data)** from the Start menu. The installer adds it. An update from inside the app does not, so an older installation can lack it. You can also choose **See it with sample data** when no tool is found.
- **Python package.** Run `burnrate desktop --demo`.

## Linux

For now, Linux gets a basic window. It shows tokens and API value by tool and model. It has no limits, forecasts, backup suggestions, Plans or mini monitor. Those need Windows. A new installation does not ask any provider for your limits. One updated from 0.6.42 or earlier goes on asking until you turn it off. [How to change that](privacy.md#plan-checks)

> [!WARNING]
> Do not run `pip install burnrate`. On PyPI that name belongs to another project. myBurnRate is only on GitHub Releases.

You need a graphical desktop and Python 3.12 with Tk. If you don't have that Python, use [uv](https://docs.astral.sh/uv/getting-started/installation/), which brings its own. Ubuntu 26.04 no longer offers Python 3.12.

1. Download [burnrate-0.6.43-py3-none-any.whl](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.43/burnrate-0.6.43-py3-none-any.whl) and [check it](#verify-a-download).
2. Install the file from the download folder, in one of two ways.

   With uv:

   ```bash
   uv tool install --python 3.12 ./burnrate-0.6.43-py3-none-any.whl
   ```

   If the terminal does not find `burnrate` in the next step, run `uv tool update-shell` and open a new terminal.

   With your own Python 3.12: run `python3.12 -m tkinter` first. If no small test window opens, install Tk. On Ubuntu 24.04 that is `python3.12-tk`. Then create an environment.

   ```bash
   python3.12 -m venv ~/.venvs/myburnrate
   source ~/.venvs/myburnrate/bin/activate
   python -m pip install ./burnrate-0.6.43-py3-none-any.whl
   ```

3. Look at the sample data, then open your own.

   ```bash
   burnrate desktop --demo
   burnrate desktop
   ```

With your own Python, a new terminal needs `~/.venvs/myburnrate/bin/burnrate desktop`. Your data is in `~/.local/share/BURNRATE`, or in `$XDG_DATA_HOME/BURNRATE` if you set that variable.

The same file works in Python 3.12 on Windows. There it opens the full window and gives you the [`burnrate` command](configuration.md#command-line).

**If you use it on a Mac:** version 0.6.42 was the last one that supported macOS. Newer versions are not tested there. Your data is in `~/.local/share/BURNRATE`, and the [steps to remove the Python package](#uninstall) work on a Mac too.

## Verify a download

There are two checks. The first shows where the file was built. The second shows that the file arrived complete.

**1. Where it was built.** GitHub records which workflow built each release file. [GitHub CLI](https://cli.github.com/) checks that record. Run the line for your file in the download folder.

```powershell
gh attestation verify myBurnRate_0.6.43_x64-setup.exe --repo ExtraHighEffort-Labs/myBurnRate --source-ref refs/tags/v0.6.43
```

```bash
gh attestation verify burnrate-0.6.43-py3-none-any.whl --repo ExtraHighEffort-Labs/myBurnRate --source-ref refs/tags/v0.6.43
```

**2. The checksum.** Download [SHA256SUMS](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.6.43/SHA256SUMS) from the same release. Get the checksum of your file and compare the whole value with the line for that file name. Capital and small letters are the same here.

| System | Command |
| --- | --- |
| Windows PowerShell | `Get-FileHash .\myBurnRate_0.6.43_x64-setup.exe -Algorithm SHA256` |
| Linux | `sha256sum burnrate-0.6.43-py3-none-any.whl` |

A checksum alone does not show who made the file, because `SHA256SUMS` comes from the same page. The first check does.

Releases up to 0.6.42 were built before the project moved to its organization. For those, replace `--repo ExtraHighEffort-Labs/myBurnRate` with `--owner ExtraHighEffort --signer-repo ExtraHighEffort/myBurnRate`.

If a check fails, do not run the file. Download it again from the [release page](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/latest). If it fails again, [report it](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues).

The `.sig` files are for the app itself. [Code signing](code-signing.md) explains how they differ from a Windows signature.

## Update an existing installation

Your data stays when you update. A daily backup is kept in the `backups` folder of your data folder.

| How you installed it | How to update |
| --- | --- |
| Windows installer | **Settings → General → Check for updates**, then **Install & restart**. The app also looks by itself once a day. |
| Managed Python runtime (shown under **Settings → General**) | The same buttons. |
| Python package | Close the app and [stop its background service](troubleshooting.md#stop-the-background-service). Then activate the environment and run `python -m pip install --upgrade ./burnrate-0.6.43-py3-none-any.whl` in the folder with the new file. With uv, run the `uv tool install` line again with `--force`. |
| Portable copy | Quit the app and [stop its background service](troubleshooting.md#stop-the-background-service). Then build the new version and replace the whole folder. |
| Source checkout on Windows | Run `git pull`, then `.\install.ps1` again. |

You can also run a newer installer over an installed copy. It closes the app, replaces the program and keeps your data.

If an update fails, the version you have stays in place. [What the messages mean](troubleshooting.md#an-update-failed). The first start after an update can take several minutes when the database has to be upgraded.

### Go back to an older version

1. Quit myBurnRate and [back up your data](troubleshooting.md#backup-and-restore).
2. Download the older installer from the [releases page](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases) and run it. It replaces the program and keeps your data. For the Python package, install the older wheel with `python -m pip install`.

An older version cannot open a database that a newer version has upgraded. It then keeps saying that the app was updated and asks you to restart. Install the newer version again, or [restore a backup](troubleshooting.md#backup-and-restore) from before the update. Versions 0.6.37 to 0.6.43 use the same database version, so you can move between them.

The app will offer the newer version again. Set `BURNRATE_NO_UPDATE_CHECK=1` to stop that. [How to set it](configuration.md#environment-variables)

## Uninstall

**Windows installer.** Open Windows **Settings → Apps → Installed apps**, find myBurnRate and choose **Uninstall**. Your data stays unless you tick **Also delete my myBurnRate data**.

**Python package.** Close the app and [stop its background service](troubleshooting.md#stop-the-background-service). Activate the environment and run `python -m pip uninstall burnrate`, or delete the environment folder. With uv, run `uv tool uninstall burnrate`. Your data stays.

**Portable copy.** Quit the app, [stop its background service](troubleshooting.md#stop-the-background-service) and delete its folder. Your data stays.

**Source checkout on Windows.** Run `.\scripts\uninstall-burnrate.ps1`. It removes the scheduled tasks. Your data stays unless you add `-PurgeData`.

### Remove everything

This deletes your history for good. If you may want it later, [make a backup](troubleshooting.md#backup-and-restore) first.

**Windows installer**

1. If you sync, open **Settings → Computers** in myBurnRate and choose **Sign out**.
2. Uninstall the app and tick **Also delete my myBurnRate data**. This removes your history, your settings and the keys you saved in the app.

Version 0.6.42 and older leave saved keys behind. [How to remove them, and what else can remain](privacy.md#how-to-wipe)

**Python package**

Close the app and [stop its background service](troubleshooting.md#stop-the-background-service). Then run these in the environment. With uv, the second line is `uv tool uninstall burnrate`.

```bash
burnrate wipe --credentials --data --yes
python -m pip uninstall burnrate
```

Then delete the data folder. [How to wipe](privacy.md#how-to-wipe) lists what the command removes.

Usage you synced to another computer stays there. Remove it on that server.
