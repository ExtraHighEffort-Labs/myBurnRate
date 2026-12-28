# Privacy

myBurnRate reads the usage records your AI coding tools already keep on your computer. It saves token counts, times, model names and project names in a database on the same computer. It does not send prompts, code or usage records anywhere, unless you connect the computer to a sync server you choose.

It does go online by default. It downloads model prices and looks for updates. It can also ask some providers how much of your plan is left. Five of those [plan checks](#plan-checks) use a sign-in or command another tool already has on your computer. A new installation leaves them off until you say yes. If you updated from 0.6.42 or earlier, the ones that were on stay on. The [full list](#what-leaves-your-computer) shows every address and how to stop each one.

There is no myBurnRate account, no analytics and no crash reporting to us.

## What it reads

The app only reads these files. It never changes another tool's records. `~` is your user folder.

| Tool | Where it looks | What it takes |
| --- | --- | --- |
| Codex | `~/.codex`: `sessions`, `archived_sessions`, `state_5.sqlite`, `thread_history_1.sqlite`, `config.toml` | Tokens, model, times, limits, speed, explicit child links and reported reasoning effort |
| Codex | `~/.codex/auth.json` | The account ID only, to tell accounts apart |
| Claude Code | `~/.claude/projects`, `~/.claude/transcripts`, `~/.claude/session-env` | Tokens, model, times, speed, whether a request stayed in the US, running sessions |
| Claude Code | `~/.claude.json` | Account ID, plan and the last limits Claude Code saved |
| Claude Desktop | `plan-usage-history.json` in Claude's app data folder | Saved limits |
| OpenCode | `~/.local/share/opencode`: `opencode.db`, `storage/message` | Tokens, model, times, cost |
| OpenCode | `~/.local/share/opencode`: `auth.json` and the credential table in `opencode.db` | Z.AI and OpenCode Go keys, for the plan checks below |
| ZCode | `~/.zcode/cli/db/db.sqlite`, `~/.zcode/projects` | Tokens, model, times |
| ZCode | `~/.zcode/v2/config.json` | The Z.AI Coding Plan key |
| glm-acp-agent | `~/.config/glm-acp-agent/credentials.json` | The Z.AI key |
| Grok Build | `~/.grok`: `logs/unified.jsonl`, `sessions`, `active_sessions.json` | Tokens, model, times, limits, running sessions |
| Muse Code | `~/.local/share/muse` | Tokens, model, times |
| Muse Code | `~/.config/muse/auth.json` | The saved sign-in token |
| Antigravity | `%APPDATA%\Antigravity\logs\main.log` and the app's own command line | The local address and temporary token of the running app |
| Antigravity | T3 Code's copies in `~/.t3/userdata`, and `~/BURNRATE-imports/antigravity` if you made it | Tokens, model, times |
| GitHub Copilot CLI | `~/.copilot/session-state` | Tokens, model, times |
| Qoder | `~/.qoder/projects` | Tokens, credits, model, times |
| MiniMax Agent | `~/.minimax/v2/sqlite/runtime-state.sqlite` | Tokens, model, times |
| Traycer | `~/.traycer`: app database, chat databases, saved Claude account files | Tokens, model, times, account ID, plan and limits |

- **Extra profiles.** The app also looks for folders such as `~/.codex-work`, `~/.claude-work` and `~/.opencode-work`. If a tool's own setting moves its folder, the app follows it. You can add or turn off folders in **Settings → Sources**.
- **Project names.** The app looks for a `.git` entry above a session's folder to find the project's name. It does not read your code.
- **Running tools.** It checks the list of running programs to see which tools are open.
- **Saved keys and sign-ins.** A new installation reads the ones of OpenCode, ZCode, glm-acp-agent and Muse Code only after you turn on their [plan check](#plan-checks).

**Your prompts pass through memory.** Session files mix token counts with the conversation. The app has to open those files to find the counts. It keeps the counts and drops the rest. Every database is opened read-only.

**Helper files beside a database.** SQLite, the format of these databases, can leave two small files beside a database the app has read. Their names end in `-shm` and `-wal`. They contain nothing from your conversations, and SQLite normally removes them the next time the tool uses the database.

## What it saves

Everything is in one folder:

- Windows: `%LOCALAPPDATA%\BURNRATE`
- Linux: `~/.local/share/BURNRATE`

| Saved | Details |
| --- | --- |
| `spend.db` | The database described below |
| `backups\` | Automatic copies of the database. The newest five are kept |
| `logs\` | Service logs of limited size. Known key formats, email addresses and your user name in home paths are removed |
| `.env` | Settings, and any keys you typed into it yourself |
| `.burnrate-auth\` | The key the window uses to talk to the local service |
| `price-feed.json` | The last downloaded price list |
| `native-window.json` | Window position, display choices, session label corrections, workload presets, the current run and up to 60 locally checked forecasts per connection |
| `updates\`, `snapshots\`, `run\`, `native-python\` | Update files, safety copies, process details and the app's own Python if you installed that way |

The app also creates two folders elsewhere. `%TEMP%\burnrate-wv2-sessions` holds the window's browser profile. `%APPDATA%\antigravity-cli` is the working folder the app gives Antigravity's `agy` command. It appears only if you have `agy`.

On Windows the app also saves its name and the path of its icon in the registry, so that notifications carry them. The key is `HKEY_CURRENT_USER\Software\Classes\AppUserModelId\ExtraHighEffort.myBurnRate`. The uninstaller and `burnrate wipe --data` remove it. If you used a portable copy, delete the key yourself.

The database holds:

- **Usage.** Tool, model, time, token counts, cost, a session ID and the project's name. The project's name is the repository or folder name, not its path.
- **Limits.** Percentages, amounts and reset times. Readings and prepaid balances are kept for 30 days. The last five of each are kept longer, and the balances of a provider you disconnected for 90 days.
- **Running sessions.** Model, state, start time and a name. The name is a fixed label such as "Claude Code". A name you typed yourself with `/rename` in Grok Build, or in Traycer, is kept. Names a tool made from your prompt are not. The row goes away soon after the session ends, and within 24 hours at the latest. Set `BURNRATE_HIDE_LOCAL_TITLES=1` to save the fixed label only.
- **Late uploads, on a sync server only.** For each computer and usage day of the last 70 days: how many requests and tokens arrived more than a day after they were used, the first and last time they were used, and when they arrived. It holds the computer's ID and no names. Deleting a computer's data deletes it too.
- **Your plans.** Names, prices and dates.
- **Workload evidence.** A newly read Codex session can retain an effort label and a hashed link to an explicitly reported parent. These local annotations stay off the sync wire. Workload type comes from your selection. The planner does not read conversations to classify work.
- **Usage targets.** The project's name, the amount and the warning levels you chose. The amount and the levels stay on this computer. If you use a sync server, the app may send it the project's name to read that project's usage.
- **File locations.** The full path of each session file it has read, so it can skip unchanged files, and the folders you chose.
- **Accounts.** A hash of each provider account ID or key, to tell accounts apart. If you sign in to a sync server, your email address and this computer's name.

Versions before 0.6.43 could save session names made from your prompts. The first check after you update clears them from the database. Older automatic backups can still hold them until five newer ones have replaced them. To remove them sooner, delete the files in `backups\`. The app makes a new backup each day.

Keys you add in the app are not in this folder. They go to Windows Credential Manager or the Linux Secret Service. Keys you put in `.env` are plain text in that file.

## What leaves your computer

To use a variable from these tables, add it to `.env` in the data folder. Then choose **Quit** in the tray menu, [stop the background service](troubleshooting.md#stop-the-background-service) and open the app again. Closing the window is not enough, because the service keeps its old settings. To stop a request before it ever happens, create that file before you open the app for the first time.

### On by default

| Address | When | What is sent | How to stop it |
| --- | --- | --- | --- |
| `raw.githubusercontent.com` | 45 seconds after start, then every 15 minutes | App version. No sign-in. See [live prices](#live-prices) | `BURNRATE_NO_PRICE_FEED=1` |
| `github.com`, `objects.githubusercontent.com`, `release-assets.githubusercontent.com` | About a minute after start, then daily | App version. No sign-in. See [update checks](#update-checks-native-app) | `BURNRATE_NO_UPDATE_CHECK=1` |
| Microsoft, through WebView2 | While the window is open | Diagnostic data and safety checks. See [the window](#the-window) | Partly, in Windows settings |

Every service you reach, here and below, sees your IP address.

### Plan checks

These five ask how much of a plan is left. Each uses a sign-in or command another tool already has on your computer.

| Address | When | What is sent | Variable |
| --- | --- | --- | --- |
| `api.z.ai` | Every 30 seconds in use, otherwise every 5 minutes, if a key is found | The Coding Plan key saved by OpenCode, ZCode or glm-acp-agent, or in `Z_AI_API_KEY` | `BURNRATE_ENABLE_ZAI_QUOTA` |
| `opencode.ai` | Same | The OpenCode Console or Go key saved by OpenCode, or in `OPENCODE_API_KEY`. A Console key is sent even if you have no Go plan | `BURNRATE_ENABLE_OPENCODE_GO_QUOTA` |
| `api.meta.ai` | Same | The sign-in saved by Muse Code | `BURNRATE_ENABLE_MUSE_QUOTA` |
| Google, through the `agy` command | About every 5 minutes, if `agy` is installed | `agy` uses its own sign-in, which the app never reads | `BURNRATE_ENABLE_AGY_QUOTA` |
| Traycer, through the `traycer` command | While a chat looks active, and when Claude or Grok limits are missing, if Traycer is installed | `traycer` uses its own sign-in, which the app never reads | `BURNRATE_ENABLE_TRAYCER_CLI` |

- **New installation:** all five are off. Setup asks once about the tools it found, and until you say yes the app reads no sign-in for them, starts no command and contacts nobody. A tool you install later stays off too. Turn it on in **Settings → Sources**.
- **Updated from 0.6.42 or earlier:** what was on stays on, and what you turned off stays off. Those versions turned all five on by themselves.
- **To change one on Windows,** use its switch in **Settings → Sources**. It works at once. Turning a tool off as a usage source does not turn off its plan check.
- **On Linux** the basic window has no switches and shows no limits. A new installation makes none of these checks unless you set a variable to `1`. After an update from 0.6.42 or earlier the background service goes on as before. Set the variables to `0`, or set `BURNRATE_USAGE_ONLY=1`, to stop all five.
- A plan check sends the key and asks for limits. It sends no usage, prompts or project names. It does not start a model request.
- `agy` and `traycer` are other companies' programs. The app gives them no prompts, but cannot control what else they send.
- Keys go only to the address in the table. The app does not follow redirects with them and ignores proxy settings for these requests.

The app also talks to `127.0.0.1`, which is your own computer. The window uses it to reach the service. The app uses it to ask a running Antigravity app about its sessions, and about its limits as part of the `agy` check.

### Only if you set it up

| Address | When | What is sent | How to stop it |
| --- | --- | --- | --- |
| `openrouter.ai` | Every 1 to 5 minutes after you add a key | Your OpenRouter management key | Disconnect it in **Settings → Sources** |
| `api.deepseek.com` | Same | Your DeepSeek key | Same |
| `api.openai.com` | One test, then every 15 minutes after you add an admin key | Your organization admin key | Same |
| `api.anthropic.com` | Same | Your organization admin key | Same |
| Your sync server | While you are signed in | [Your usage records](#sync) | Sign out in **Settings → Computers** |

If a key came from `.env`, remove it there, [stop the background service](troubleshooting.md#stop-the-background-service) and open the app again.

### Live prices

The app downloads `price-feed.json` from this project's GitHub repository. It asks `ExtraHighEffort-Labs/myBurnRate` first, then `ExtraHighEffort/myBurnRate` if the file is not found. The request holds the app's version and a cache tag. It does not say which models you use. With the feed off, the app uses the prices it came with.

### Update checks (native app)

Only a copy installed with the Windows installer checks by itself. Other copies, and sample data, check only when you press **Check for updates**.

The app asks GitHub for `native-latest.json`, first under `ExtraHighEffort-Labs/myBurnRate`, then under `ExtraHighEffort/myBurnRate` if the file is not found. Nothing is downloaded or run until you press **Install & restart**. The app then checks the file's name, size, SHA-256 and [signature](code-signing.md#what-a-signed-app-accepts-as-an-update).

`BURNRATE_NO_UPDATE_CHECK=1` stops the button as well.

### The window

On Windows, the window is drawn by Microsoft Edge WebView2, a part of Windows. The app loads its bundled page from memory and blocks internet content. The Windows installer and portable app use `https://myburnrate.invalid/` as an internal address. WebView2 gets the page directly from the app on your computer. WebView2 itself can send data to Microsoft:

- **Diagnostic data and crash reports.** You can turn off the optional part in Windows under **Settings → Privacy & security → Diagnostics & feedback**. Required data is still sent.
- **Microsoft Defender SmartScreen.** It is on in the app's window. It collects information and sends it to Microsoft, as described in the [Microsoft Privacy Statement](https://privacy.microsoft.com/privacystatement).

Microsoft lists the details in [Data and privacy in WebView2](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/data-privacy).

### Sync

Sync is off until you sign in to a server, for example [one you run yourself](self-hosting.md). There is no public myBurnRate server today. A signed-in computer sends:

- its name, operating system and a device ID. The name starts as the computer's own name, and you can change it
- usage: tool, model, project name, session ID, times, token counts and costs
- limits and reset times
- running sessions, always with a fixed label instead of a name
- organization costs, if you added an admin key
- the plans you entered, and your email and password when you sign in

It does not send session names, file paths, provider keys, prompts or code. The server's owner can see everything in the list.

Updating a server also replaces any session names that older computers sent. Its old backups are not changed.

## What it never reads or stores

- **Claude's sign-in.** The app does not open Claude's credentials file or keychain entry.
- **Browser cookies** and your clipboard.
- **Prompts, replies, reasoning, diffs, attachments, code and tool calls.** The app sees them in session files, as described above. It does not save, log or send them.
- **Provider keys in the database, logs or API answers.** Text that looks like a key is removed from error messages before they are saved.

If you find a case where this is not true, [report it as a security problem](../SECURITY.md#reporting-a-vulnerability).

## What other people on the PC can see

- **Another Windows account** cannot open the data folder. On Windows, only you, the system and administrators have access. On Linux, only you do. An administrator can read everything in it.
- **Someone using your account** can open the app and the data folder. So can any program you run.
- **Someone looking at your screen** can see project names, spending and limits in the window, the mini monitor and notifications.
- **Other computers** cannot reach the service. It listens on `127.0.0.1` only, and requests need the key in `.burnrate-auth`. Without the key, a program on your computer can learn only that myBurnRate is running and which version of its sync protocol it uses.

A session label you choose stays in local preferences as a short session hash and a category. Clear these labels under **Efficiency → Agent**. A recognized role on a newly read Codex record can also supply a category. The app uses the role field, never prompt text, to make that match. Similar-session hints are calculated in memory and need your confirmation.

A [tracked run](workloads.md#follow-a-run) uses a start-time filter on the existing owner report. On a paired computer that time goes to the configured hub. Your workload type, layout, selected context and preset name stay on this desktop. The pending run can include numeric token, event and cache histories from comparable starts and meter coefficients, without session identifiers. Finishing or discarding removes those temporary histories. Confirmed outcomes store aggregate measurements and forecasts. Live snapshots remain in memory until confirmation. Clear calibration history to remove saved outcomes. No new telemetry or third-party inference service is involved.

The [weekly report](workloads.md) shows projects and agent sessions privately. **Share** opens a preview with only aggregate numbers. Names and identifiers stay out of the picture. Dollar values require a separate choice. **Copy image** writes the preview to the system clipboard. The app never posts it.

**Copy diagnostics** puts a report on your clipboard and sends nothing. Read it before you paste it anywhere. Paths outside your user folder are not removed.

## How to wipe

Wiping myBurnRate does not touch the history kept by Codex, Claude Code or your other tools.

### Windows installer

1. If you sync, sign out in **Settings → Computers**, so the server forgets this computer's sign-in.
2. Uninstall from Windows Settings and tick **Also delete my myBurnRate data**. This removes the data folder and the keys you saved in the app. Without the tick, both stay.
3. If `%LOCALAPPDATA%\BURNRATE` is still there, it holds files the app did not make or could not remove. Look inside, then delete it.

The uninstaller of version 0.6.42 and older leaves saved keys behind. A newer one says so if it could not remove them. Open Credential Manager in Windows, choose **Windows Credentials** and remove the entries whose name contains `BURNRATE/connections`.

### Python package

1. Close the app and stop any `burnrate` process.
2. Run `burnrate wipe --credentials --data --yes`. It removes saved keys, the database, settings, logs, backups, update files, the window's browser profile and the registry key for notifications.
3. Delete what is left in the data folder, and `%APPDATA%\antigravity-cli` on Windows.

If you installed from source on Windows, `scripts/uninstall-burnrate.ps1 -PurgeData` does steps 1 and 2 and removes the whole data folder.

### One computer's data on your own server

Revoke the computer, then run this on the server. With Docker, put `docker compose exec hub` in front.

```sh
burnrate machines delete-data --id <id> --confirm <id>
```

It deletes that computer's usage, sessions, limits and price gaps. It also deletes the server's own backups that hold them, then makes one fresh backup. A short record that the computer was revoked stays.

- `--keep-backup` saves a copy from before the delete in `backups/before-machine-data-delete-*/`. It stays until five newer backups replace it.
- Files you put in `backups/` yourself, `backups/corrupt-*`, exports and Docker or cloud snapshots are not touched. Remove those yourself. The command lists any backup it could not remove.
- To remove the owner account, run `burnrate hub delete-owner <email> --yes` on the server.

### An account on a multi-user server

Delete the account in **Settings → Computers**. The server removes your records, sign-ins, connected computers and database at once. Usage saved on your own computers stays. The server's owner may still have [backups](cloud-deployment.md#3-continuous-backups--per-user-snapshots).
