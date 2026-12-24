# Supported tools and accounts

myBurnRate reads files your AI tools already keep on your computer. It opens them read-only and never changes your records. Reading a database can leave [two small helper files](privacy.md#what-it-reads) beside it. The app never reads, uses or refreshes Claude's sign-in.

`~` means your user folder, `%USERPROFILE%` on Windows. This page is about the Windows app. The [Linux window](install.md#linux) reads the same files and shows less.

## Connecting sources

The app looks for supported tools in their usual folders when it first starts. Most people have nothing to set up, apart from [one question about limits](#limits-read-with-a-saved-sign-in). To change something, open **Settings → Sources**.

- **Tools on this PC** lists what was found. **Check again** looks once more.
- **Usage & balance sources** lists every source. Choose **Configure** or **Choose folder**, pick the folder and choose **Check and use this folder**.
- **Stop tracking**, under **Configure**, turns a source off. Recorded history stays.

A folder you choose yourself gives usage only. The app then shows no limits and no running sessions for that source, so numbers from two accounts are not mixed.

The app does not accept a whole drive, your user folder, a network folder, a web address or a path with wildcards. It cannot read tools inside WSL from Windows. [What to do about WSL](troubleshooting.md#tools-inside-wsl-are-missing)

If you set `CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `GROK_HOME` or `XDG_DATA_HOME` for your Windows user, the app uses those folders.

### Limits read with a saved sign-in

Some tools do not keep their limits in a file. For these the app can use a sign-in or command that is already on your computer. A new installation asks first. All five stay off until you say yes in setup, turn on the switch in **Settings → Sources** or set the variable to `1`. An installation updated from 0.6.42 or earlier keeps the ones that were on. The same switch, or `0`, turns one off.

| Switch | What it uses | Contacts | Variable |
| --- | --- | --- | --- |
| **Read Z.AI credits with your Coding Plan key** | The key saved by OpenCode or ZCode, `Z_AI_API_KEY`, or the key in `~/.config/glm-acp-agent` | `api.z.ai` | `BURNRATE_ENABLE_ZAI_QUOTA` |
| **Read OpenCode Go usage with OpenCode's sign-in** | OpenCode's saved sign-in | `opencode.ai` | `BURNRATE_ENABLE_OPENCODE_GO_QUOTA` |
| **Read Muse quota with Muse Code's sign-in** | Muse Code's saved sign-in | `api.meta.ai` | `BURNRATE_ENABLE_MUSE_QUOTA` |
| **Read Antigravity limits with the agy command** | The `agy` command, which uses its own sign-in. The app never sees it. | `agy` contacts Google | `BURNRATE_ENABLE_AGY_QUOTA` |
| **Read limits and running agents with the Traycer command** | The Traycer command, which uses its own sign-in. The app never sees it. | Traycer contacts its own services | `BURNRATE_ENABLE_TRAYCER_CLI` |

These requests ask only for limits. They do not run a model. Turning ZCode or OpenCode off as a source does not turn off the Z.AI switch.

### Connecting documented provider APIs

These four are off until you add a key. Open **Settings → Sources**, choose **Configure** beside the account, paste the key and choose **Test & connect**. **Disconnect** removes it.

| Account | Key it needs | What you get |
| --- | --- | --- |
| **OpenRouter balance** | A **management** key. A normal API key does not work. | [Prepaid balance](https://openrouter.ai/docs/api/api-reference/credits/get-remaining-credits) |
| **DeepSeek balance** | An API key | [Prepaid balance](https://api-docs.deepseek.com/api/get-user-balance) in US dollars. An account that reports only CNY shows no balance. |
| **OpenAI Admin** | An organization [Admin API key](https://developers.openai.com/api/reference/administration/overview) | Usage and charges for the whole organization |
| **Anthropic Admin** | An organization [Admin API key](https://platform.claude.com/docs/en/manage-claude/usage-cost-api) | Usage and charges for the whole organization |

Keys are kept in the password store of your system, such as Windows Credential Manager. They are not in the app's database.

## Supported sources matrix

**Experimental** means the tool does not document these files or this connection. An update of that tool can break it. The other sources keep working.

<!-- What works with each tool. Made by python -m spend_app.provider_directory --write -->

| Tool | API value comes from | Limit or balance | What it needs |
| --- | --- | --- | --- |
| **Claude Code** | Anthropic's API prices | 5-hour and weekly. Claude Ultra has only the weekly one. | Nothing |
| **Codex** | OpenAI's API prices | 5-hour and weekly. Some plans have only the weekly one. | Nothing |
| **OpenCode** | API prices of the model you used | No limits of its own. The Z.AI Coding Plan and OpenCode Go you can use in it have theirs. | Nothing |
| **Z.AI Coding Plan** | Z.AI's API prices | 5-hour and weekly. Both count credits. | For limits, turn on “Read Z.AI credits with your Coding Plan key” in Settings → Sources. |
| **ZCode** | Z.AI's API prices | 5-hour and weekly. The same ones as Z.AI Coding Plan. | For limits, turn on “Read Z.AI credits with your Coding Plan key” in Settings → Sources. |
| **OpenCode Go** (experimental) | OpenCode Go's own prices | 5-hour, weekly and monthly | For limits, turn on “Read OpenCode Go usage with OpenCode's sign-in” in Settings → Sources. |
| **Grok Build** (experimental) | The charge it records, or xAI's API prices | Weekly. Read from its own log, so use it once for a new reading. | Nothing |
| **Antigravity** (experimental) | API prices of the model you used | 5-hour and weekly. Gemini models have their own, and Claude and GPT models share theirs. | The app open. For limits, that or “Read Antigravity limits with the agy command” in Settings → Sources. |
| **Muse Code** (experimental) | Meta's API prices | 5-hour and weekly. Meta reports them only for a few hours after you use Muse. | For limits, turn on “Read Muse quota with Muse Code's sign-in” in Settings → Sources. |
| **GitHub Copilot CLI** (experimental) | The charge it records, or GitHub's published prices | No limits | Nothing |
| **Qoder** (experimental) | API prices of the model. Credits without tokens count at Qoder's list price. | No limits | Nothing |
| **MiniMax Agent** (experimental) | API prices of the model you used | No limits | Nothing |
| **Traycer** (experimental) | A charge the provider reported, or API prices of the model | No limits of its own. It can add those of Claude Code and Grok Build. | To add them, turn on “Read limits and running agents with the Traycer command” in Settings → Sources. |
| **OpenRouter** | The charge it reports through Traycer, or OpenRouter's prices | Prepaid balance, with a management key | A management key, for the balance. A normal API key does not work. |
| **DeepSeek** | DeepSeek's API prices | Prepaid balance in US dollars, with an API key | An API key, for the balance. An account that reports only CNY shows no balance. |
| **OpenAI Admin** | The charges OpenAI reports | No limits | An organization Admin API key. A ChatGPT sign-in does not work. |
| **Anthropic Admin** | The charges Anthropic reports | No limits | An organization Admin API key. A Claude sign-in does not work. |

On Linux you get usage and API value only. macOS is not supported. The Windows app does not read tools inside WSL.

**Not supported:**

- **Cursor:** Older versions read it. This one does not.
- **xAI API:** Only Grok Build is read, not direct use of the API.
- **Requesty:** Its usage and balance are not read.

<!-- End of what works with each tool -->

### Where each source is read

**How often usage is read:** every 15 seconds while a tool is in use, once a minute if you used it in the last day, and every 5 minutes otherwise. The refresh button reads everything at once.

**How to turn a source off:** **Settings → Sources → Configure → Stop tracking**. Sources marked "switch" also have a switch in the [table above](#limits-read-with-a-saved-sign-in).

| Source | Usage comes from | Limits or balance | Contacts |
| --- | --- | --- | --- |
| **Codex** | `~/.codex/sessions` and `archived_sessions`, from the app, the CLI, the VS Code extension and OpenAI's SDKs | Read from the same files every 15 seconds | Nothing |
| **Claude Code** | `~/.claude/projects` | The last limits saved by Claude Code or Claude Desktop, or the Traycer command (switch). Every 90 seconds in use, otherwise every 5 minutes | Nothing. Traycer contacts its own service |
| **OpenCode** | `~/.local/share/opencode` | Z.AI Coding Plan credits (switch). Every 30 seconds in use, otherwise every 5 minutes | `api.z.ai` |
| **ZCode** | `~/.zcode/cli/db/db.sqlite` | The same Z.AI card as OpenCode | `api.z.ai` |
| **OpenCode Go** (experimental) | OpenCode's files | 5-hour, weekly and monthly (switch). Every 30 seconds in use, otherwise every 5 minutes | `opencode.ai` |
| **Muse Code** (experimental) | `~/.local/share/muse` | 5-hour and weekly (switch). Every 30 seconds in use, otherwise every 5 minutes. Meta reports them only for a few hours after you use Muse | `api.meta.ai` |
| **Grok Build** (experimental) | `~/.grok` | Weekly, from the tool's own log, or the Traycer command (switch) when that is older than 15 minutes. Checked every 30 seconds in use, otherwise every 5 minutes | Nothing. Traycer contacts its own service |
| **Antigravity** (experimental) | The open Antigravity app on this computer, and conversations started in T3 Code under `~/.t3` | The `agy` command (switch), every 5 minutes, or the open Antigravity app when `agy` gives nothing | `127.0.0.1`. `agy` contacts Google |
| **GitHub Copilot CLI** (experimental) | `~/.copilot/session-state` | None | Nothing |
| **Qoder** (experimental) | `~/.qoder/projects` | None | Nothing |
| **MiniMax Agent** (experimental) | `~/.minimax/v2/sqlite` | None | Nothing |
| **Traycer** (experimental) | `~/.traycer`. Runs you started from Traycer | Adds limits for Claude Code and Grok Build (switch) | Traycer contacts its own services |
| **OpenRouter** | Runs in OpenCode and Traycer | Prepaid balance with your key. Every minute in use, otherwise every 5 minutes | `openrouter.ai` |
| **DeepSeek** | Runs in OpenCode | Prepaid balance with your key. Every minute in use, otherwise every 5 minutes | `api.deepseek.com` |
| **OpenAI Admin** | Your organization's reports, every 15 minutes | None | `api.openai.com` |
| **Anthropic Admin** | Your organization's reports, every 15 minutes | None | `api.anthropic.com` |

When a service refuses or fails, the app waits longer before it asks again, up to an hour. The app also contacts GitHub for prices and updates. [Everything the app contacts](privacy.md)

Older versions read Cursor. The first start of a newer version saves `backups/pre-cursor-removal-*.db` in the data folder and then removes the Cursor rows.

### Which limits a plan has

The app shows the limits it finds. A missing 5-hour limit is often correct.

- **Codex:** Plus and Business Standard have a 5-hour and a weekly limit. Pro and Business Premium have only the weekly one. [OpenAI's plan page](https://learn.chatgpt.com/docs/pricing)
- **Claude:** Ultra has no 5-hour limit.

### Apps that run Codex under their own name

Each Codex session says which app started it. The app counts OpenAI's own clients and T3 Code. Runs started from Traycer come only from Traycer's records in `~/.traycer`, so they count once. If those records are not on this computer, the runs are not counted at all. Any other app is left out until it is added, because it may also be counted somewhere else. **Settings → Sources** shows under **Last read** how many sessions were left out and why. If your app is missing, [tell us its name](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues/new?template=new_tool.yml).

### How old a Claude reading can be

Claude Code saves its limits only now and then, and the app does not ask Anthropic itself. It uses a saved reading for up to 7 days and shows when it was taken. If you used Claude Code in the last 5 minutes and the reading is more than a day old, Overview says the tool is on an old reading.

## More than one account

Give each account its own folder. The app finds folders with these names and offers them under the tool in **Settings → Sources**. Choose **Add**. Each one gets its own card.

| Tool | Folder name | How the tool uses it | Other places |
| --- | --- | --- | --- |
| Claude Code | `~/.claude-work` | `CLAUDE_CONFIG_DIR` | `BURNRATE_CLAUDE_ACCOUNT_DIRS` |
| Codex | `~/.codex-work` | `CODEX_HOME` | `BURNRATE_CODEX_PROFILE_DIRS` |
| OpenCode | `~/.opencode-work` | `XDG_DATA_HOME` | `BURNRATE_OPENCODE_PROFILE_DIRS` |

"work" is an example. Set the variable only for the window or shortcut that starts the second account. For folders elsewhere, list them in the variable in the last column, with `;` between them on Windows.

Two folders with the same account count as one. The app does not show email addresses.

If two Claude accounts share one `projects` folder, the app tells them apart by the `session-env` folder in each account's own folder. Without it, those runs go to the main account.

## Check what was counted

**Sources & diagnostics → What was counted?** shows the last 7 days on this computer, per source. **Needs review** filters it to missing prices, incomplete records and failed reads.

With the [Python package](install.md#linux) you can compare the app's records with a tool's files. This only reads.

```powershell
burnrate coverage --days 7
burnrate coverage --compare-source codex --location "~/.codex"
burnrate coverage --compare-source claude --location "~/.claude/projects"
burnrate coverage --compare-source copilot --location "~/.copilot/session-state"
burnrate coverage --compare-source qoder --location "~/.qoder/projects"
```

It says `limited` when there were too many files to check them all. A run without a match is something to look at. It is not always missing usage.

### Runs seen by two tools

- A run started from Traycer is not counted again when it is already in the other tool's own files.
- OpenRouter runs that OpenCode sent through Traycer are counted from Traycer only.
- OpenCode and ZCode share one Z.AI plan, so they share one limit card.
- Reasoning tokens are added only when the tool lists them separately from output.
- Reports from OpenAI Admin and Anthropic Admin stay apart from your own runs. They can cover the same usage, so do not add them together.

### Usage that is not counted

Some requests are missing from the numbers. The app does not guess them.

- **Claude Code:** the request that shortens a long thread. Claude Code does not save its usage. Codex and OpenCode do, so theirs is counted.
- **Codex:** runs started by an app the project does not know yet, and runs started from Traycer when Traycer's records are not on this computer. [Which ones are counted](#apps-that-run-codex-under-their-own-name)
- **ZCode:** everything from before ZCode began to keep its usage table, and calls through a provider other than Z.AI.
- **Muse Code and Qoder:** the request that shortens a long thread, and Muse Code's small helper requests. Their records do not name a model.

## Optional Claude status-line snapshot

This needs the Python package. Claude Code can pass its current limits to a [status-line command](https://code.claude.com/docs/en/statusline). The app can read them from there, so they are newer than the saved ones.

1. Set `BURNRATE_ENABLE_CLAUDE_STATUSLINE=1` for the app and for Claude Code. [How to set it](configuration.md#environment-variables)
2. Use this as Claude Code's status-line command, with your own paths. The app's data folder is `%LOCALAPPDATA%\BURNRATE`, but write the full path here:

```text
<python> -m spend_app.claude_statusline --database "C:\path\to\BURNRATE\spend.db"
```

The command never opens the database. It saves only the limits, in the `snapshots` folder beside it. A snapshot is used for 15 minutes.

myBurnRate is not connected with any of these companies.
