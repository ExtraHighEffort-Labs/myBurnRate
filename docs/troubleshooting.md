# Troubleshooting

Find what you see on screen, then follow the steps. If nothing here fits, go to [Diagnosing stale or missing data](#diagnosing-stale-or-missing-data).

The word beside the refresh button in the title bar is a quick check. Select it to read everything again.

| It says | Meaning |
| --- | --- |
| **Live** | The numbers are current. |
| **Partial** | At least one limit has no current reading. |
| **No data yet** | No usage has been recorded. |
| **Cached** | Sync has a problem. You see the last numbers from your sync server. |
| **Local copy** | Your sync server cannot be reached. You see only this computer. |
| **Offline** or **Unavailable** | The numbers could not be loaded. |
| **Sample data** | This window shows made-up numbers. |

## Common situations

### Empty HUD right after install

**You see "No supported AI tool found on this PC".**

1. Use your AI tool once on this PC and let it finish an answer. Opening it is not enough.
2. Choose **Check again**.
3. If the tool keeps its files in another folder, choose **Choose a folder**. [Where each tool keeps its files](providers.md#supported-sources-matrix)
4. If the tool runs inside WSL, read [Tools inside WSL](#tools-inside-wsl-are-missing).

**The tools were found, but there are no numbers.** The first read takes about a minute, or longer with a lot of history. After that, a tool you are using is read every 15 seconds. A tool that was quiet for a day is read every 5 minutes. **Refresh** reads all of them at once.

**A tool has numbers but no forecast.** See [How a forecast is made](native-app.md#pace-forecasts--desktop-notifications). It needs at least two readings of a limit that has a reset time.

### A tool is missing

1. Open **Settings → Sources** and choose **Check again** under **Tools on this PC**.
2. Read the badge beside the tool.

| Badge | What to do |
| --- | --- |
| **Not found** or **Not installed** | Use the tool once on this PC. If its files are elsewhere, choose **Choose folder**. |
| **No usage yet** | The folder exists, but no finished answer is in it. Use the tool once. |
| **Folder gone** | The folder was moved or deleted. Choose **Configure** and pick the new one. |
| **Failed** | The files could not be read. The row says why. Check that your account may read the folder. |
| **Off** | It is not turned on, or you stopped tracking it. Choose **Configure** under **Usage & balance sources**, then **Check and use this folder**. |

A folder on a network drive or a `\\server\share` path is refused. Choose the tool's own folder, not a whole drive or your home folder.

A second account or profile is offered as a detected profile under its tool. Choose **Add**. [More about profiles](providers.md#more-than-one-account)

### A limit is unknown, old or missing

Limits come from the tool or its provider. If neither gives a current number, myBurnRate shows the last one with its age, or `—`. It does not guess.

| Tool | What gives a fresh reading |
| --- | --- |
| Claude Code | Use Claude Code. The app reads the limit that Claude Code or Claude Desktop last saved, and never your Claude sign-in. Claude Code can go 30 minutes or more without saving a new one. |
| Codex | Use Codex once. Its limit is in the session it saves. |
| Grok Build | Use Grok Build once. A reading counts for 15 minutes. |
| Z.AI | Check the Coding Plan key in OpenCode or ZCode. |
| OpenCode Go | Sign in to OpenCode with the Console account that has Go. |
| Muse Code | Sign in to Muse Code and use it. Meta reports the limits only for a few hours after you use it. |
| Antigravity | Install or update the `agy` command and sign in to it. An `agy` without `usage --json` is too old. |

Then look at the tool's switch in **Settings → Sources**. It must be on for Z.AI, OpenCode Go, Muse Code and Antigravity.

- **"Not on"**, **"Not turned on"**, **"Turned off"** or **"Waiting for your OK"** is not a fault. This limit needs a sign-in or command of another tool, and nobody has said yes yet or someone said no. Turn on the switch if you want it. On macOS and Linux, set [the variable](configuration.md#limits-and-accounts) to `1`.
- **"Could not refresh limits. Showing the last known readings."** The app tries again by itself. Check your internet connection if it stays.
- **"X is on an old reading."** The source has not given a new number for a while. The next use of the tool usually fixes it.
- **A folder you chose yourself** gives usage only. A limit is read only from the tool's default folder or from an added profile.
- **A limit your plan does not have** is not shown. Codex Pro and Business Premium have a weekly limit only. Claude Ultra has no 5-hour limit.

### A price shows `—`

**Unpriced** or `—` means the app has no price for that model, or the tool did not record enough about the tokens. It is never shown as zero.

1. Select **Subtotal** beside the amount in **Spend**. It names the models.
2. Choose **Refresh pricing**. The price list is updated a few times a day, and usage that waited for a price is then valued too.
3. Still missing? [Report the model name](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues). [What the value leaves out](pricing.md#what-the-value-leaves-out)

A `+` after an amount means part of the usage has no price, so the real value is higher.

### The background service will not start

A small background service reads your tools. The window only shows what it finds.

1. Choose **Restart service** in the red message.
2. On the first start, or the first start after an update, wait. A large history can need several minutes. The window says **Updating your data** while it works.
3. Restart the PC. This also ends an older copy of the service.
4. Choose **Open logs folder**. On Windows it is `%LOCALAPPDATA%\BURNRATE\logs`. `desktop.log` is from the window. `dashboard.log` is from the service.
5. [Get help](#get-help) and attach a support bundle.

If it says **myBurnRate was updated — restart to continue**, choose **Quit now** and open the app again. If the message returns, an older copy of the app is being opened. [Going back to an older version](install.md#go-back-to-an-older-version) explains this.

### The usage database was damaged

The app checks its database when it starts. If the file is damaged, it repairs this by itself and tells you once.

- **"myBurnRate restored the backup from …"** Your history is back up to that date, and newer usage is read again from your tools' files. Check your plans and prices in **Settings → Plans**.
- **"There was no usable backup, so myBurnRate started a new one."** Your tools' files are read again, so history they still keep comes back. Enter your plans and prices again.

The damaged file is kept in `backups\corrupt-<date>` in your data folder. **Show the file** opens that folder. Delete that folder when you no longer need it.

If a restore was interrupted, for example by a power cut, start the same version again. Do not delete the `.restoring` or `.init.lock` files or anything in `backups`. The app uses them to finish the restore. If it cannot, keep the whole folder as it is and [get help](#get-help).

### myBurnRate needs Microsoft Edge WebView2

A Windows component is missing or too old. Choose **Get WebView2**, install it and open myBurnRate again. **Open the basic window** works without it, but shows no limits or forecasts. [More about WebView2](install.md#webview2)

### Windows blocked the installer

The installer is not code-signed yet. [Windows warnings](install.md#windows-warnings) explains SmartScreen and Smart App Control.

### An update failed

Nothing is installed unless every check passes. The version you have keeps working.

| Message | What to do |
| --- | --- |
| **Could not reach GitHub** or **GitHub did not answer in time** | Check your connection and try again. |
| **GitHub answered with HTTP status …** | Try again later. |
| **The download was redirected somewhere unexpected** | Your version is too old to follow a new download address. Download the [latest installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/latest) once and run it. |
| **not the expected size**, **checksum does not match** or **not signed by the same publisher** | The file was deleted and not run. Try once more. If it happens again, [report it](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues). |
| **Update checks are turned off on this computer** | `BURNRATE_NO_UPDATE_CHECK=1` is set. [Remove it](configuration.md#set-a-variable), or update by hand. |
| **This copy updates through pip or git** | See [how to update your kind of installation](install.md#update-an-existing-installation). |
| **Could not replace myBurnRate files because another process is using them** | Quit myBurnRate, [stop its background service](#stop-the-background-service) and try again. |

Running a newer installer yourself always works as a second way.

### Port `17331` already in use

The service listens on `127.0.0.1:17331`. If another program has that port, the app uses a free one between 17332 and 17350. You do not have to do anything.

You see **Another program is using port …** only if no port is free, or if you set the port yourself with `BURNRATE_PORT` or `--port`. A port you set is never changed for you. Close the other program or choose another port.

To see which program has the port, run this in PowerShell.

```powershell
Get-Process -Id (Get-NetTCPConnection -LocalPort 17331 -State Listen).OwningProcess
```

To see whether it is myBurnRate, run `Invoke-RestMethod http://127.0.0.1:17331/healthz`. A `status` of `ok` means the service is running. The address has no web page, so a browser shows an error there.

### Tools inside WSL are missing

The Windows app reads the folders of your Windows account. It does not look inside WSL, and it refuses `\\wsl$` and `\\wsl.localhost` paths.

- To see the usage by itself, install the [Python package](install.md#macos-and-linux) inside WSL. You get the basic window if your WSL can show graphical apps.
- To see it together with your Windows usage, treat WSL as a second computer. Both then sync to [a server you run](self-hosting.md).

### OpenRouter, DeepSeek, OpenAI or Anthropic data is missing

- **OpenRouter balance** needs a *management* key. A normal API key is rejected.
- **OpenRouter usage** comes from Traycer or OpenCode. The balance key does not add usage.
- **DeepSeek balance** needs an API key and is shown only in US dollars. An account that reports only CNY shows no balance.
- **OpenAI and Anthropic organization data** needs an organization *admin* key, which an owner creates. A ChatGPT or Claude subscription does not have one.
- **"X rejected its API key"** means the key was changed or deleted. Choose **Update API key**.
- **Cursor** is no longer read. **Direct xAI API** and **Requesty** usage is not supported.

### Sync shows Local copy or keeps failing

Your usage is safe on this computer and is sent when sync works again.

- **"This computer was signed out of sync."** Choose **Sign in again**.
- **"Could not reach …"** Check that the server and your VPN are running, then choose **Retry sync now**.
- **Your sync server needs an update.** Update the server first. [Self-hosting](self-hosting.md)

### No notifications appear

1. Open **Settings → General → Windows notifications** and choose **Send a test**.
2. If nothing appears, open Windows **Settings → System → Notifications**. Check that notifications are on and that Do not disturb is off. The app is listed there as **myBurnRate**. The Python package, and versions before 0.6.43, are listed as **Windows PowerShell**.
3. Between 22:00 and 07:00 only a run-out within 2 hours is announced.

### Python version or pricing YAML load failure

This is about the Python package and source copies.

- **Python.** Version 3.12 is required. On Windows, create a new environment with `py -3.12 -m venv .venv` and install again. On macOS and Linux use `python3.12 -m venv`, or [uv](install.md#macos-and-linux) if your system has no Python 3.12.
- **Pricing YAML.** A price file that is missing or not valid stops the load, so that no price is invented. Install again, or check the folder in `SPEND_PRICING_PATH`.

## Diagnosing stale or missing data

### In the app

Open the **…** menu and choose **Sources & diagnostics**.

- **Freshness** lists what is late, failed or old, with the reason and a button when there is a fix.
- **Reading your tools** shows when each tool was last read and how many events came in during the last 24 hours.
- **Limit checks** shows the last check of each limit and why it failed.
- **What was counted?** shows seven days of usage on this computer. **Needs review** keeps only the sources with missing prices, incomplete usage or failed reads.
- **Run health check & repair** checks the database, price list, service and backups.
- **Export support bundle (.zip)** saves a file you can attach to a report. **Copy diagnostics**, in **Settings → General**, copies a short text version. Both leave out keys, email addresses, server addresses and your home path. Nothing is sent. Read them before you share them.

### Run `burnrate doctor`

This needs the Python package. The Windows installer does not add a `burnrate` command.

```powershell
burnrate doctor
```

It only reads. It does not contact a provider or print secrets. Remove local paths from its output before you post it.

| Check | Pass means |
| --- | --- |
| Python | The version is 3.12 |
| Imports | The required packages load |
| tzdata | Time zone data loads |
| Database | `spend.db` exists and passes its integrity check |
| Pricing | The price files load |
| Desktop assets | The window's files are there |
| Bind | The service uses `127.0.0.1`, which only this computer can reach |

### The logs

They are in `%LOCALAPPDATA%\BURNRATE\logs` on Windows and `~/.local/share/BURNRATE/logs` on macOS and Linux.

| File | From |
| --- | --- |
| `desktop.log` | The window |
| `dashboard.log` | The background service |
| `collector.log` | The part that reads your tools |
| `watchdog.log` | The scheduled check that `install.ps1` adds to a source copy |

## Status legend

**Diagnostics** uses these words for each source.

| Status | Meaning | What to do |
| --- | --- | --- |
| `success` | The last read worked | Nothing |
| `partial` | Some usage has no price or is incomplete | Look under **Unpriced models** |
| `skipped` | The source did not run, for example because the tool is not installed or no key is set | Nothing, unless you want that source |
| `unavailable` | There was no reading you can trust | Use the tool once, then refresh |
| `failed` | The read stopped with an error | Read the reason. Check the folder, the network or the key |

## Stop the background service

Closing the window, or choosing **Quit**, leaves the background service running so it can keep recording. Stop it before you copy or restore the database by hand.

**Windows.** Choose **Quit** in the tray menu. Then open Task Manager, select **Details** and end every `BURNRATE.exe`. This PowerShell line does the same for every kind of installation.

```powershell
Stop-Process -Id (Get-Content "$env:LOCALAPPDATA\BURNRATE\run\burnrate.pid")
```

If you used `install.ps1` from a source copy, run `.\scripts\stop-burnrate.ps1` instead. Otherwise its scheduled task starts the service again.

**macOS and Linux.** Close the window, then run this.

```bash
kill "$(cat ~/.local/share/BURNRATE/run/burnrate.pid)"
```

The service starts again when you open myBurnRate.

## Backup and restore

The app makes a checked backup about once a day while it runs. It keeps the newest five in `%LOCALAPPDATA%\BURNRATE\backups`, or `~/.local/share/BURNRATE/backups` on macOS and Linux. Their names start with `auto-verified-`.

**Make your own backup**

1. [Stop the background service](#stop-the-background-service).
2. Copy the whole `BURNRATE` data folder somewhere else. If you copy only the database, take `spend.db` together with `spend.db-wal` and `spend.db-shm` if they exist.

A key you typed into the app is in the Windows Credential Manager or your system's keychain. It is not in the backup.

**Restore a backup**

1. [Stop the background service](#stop-the-background-service).
2. Move `spend.db`, `spend.db-wal` and `spend.db-shm` out of the data folder. Keep them until you are done. An old `-wal` file beside a restored database can damage it.
3. Copy the backup into the data folder and name it `spend.db`.
4. Open myBurnRate. It reads your tools' files again and adds what is missing.

For a server you run, see [Back up the running hub](self-hosting.md#back-up-the-running-hub).

## Advanced backfill (CLI-only)

You do not need this for normal use. The app reads your existing history by itself. `burnrate backfill <source>` reads one source again from the command line.

The sources are `codex-local`, `claude-local`, `traycer-local`, `opencode-local`, `openai-admin` and `anthropic-admin`. The exit code tells you how it went. A failed source prints its reason: exit `2`. A partial one prints a reason: exit `0`. A source without a key is skipped: exit `0`.

## Get help

[Open an issue](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues) and say what you saw, your myBurnRate version and your Windows version. A support bundle helps.

Do not post `.env` files, API keys, prompts or raw files from your tools. Report a security problem [privately](https://github.com/ExtraHighEffort-Labs/myBurnRate/security/advisories/new).
