# Configuration and command line

You can use the app without anything on this page. Most settings are in **Settings**.

## Environment variables

### Set a variable

1. Open `%LOCALAPPDATA%\BURNRATE\.env` in Notepad. If the file is not there, start the app once.
2. Add a line such as `BURNRATE_NO_UPDATE_CHECK=1` and save.
3. Choose **Quit** in the tray menu, [stop the background service](troubleshooting.md#stop-the-background-service) and open the app again.

On macOS and Linux the file is `~/.local/share/BURNRATE/.env`. A variable set in your system wins over the file, except that a source turned off in either place stays off. Do not share this file if you put keys in it.

When you run from the source code, a `.env` in the repository folder is read too. Tokens, server addresses, the data folder and the database path are ignored there. Never commit that file.

### Desktop app

| Variable | What it does |
| --- | --- |
| `BURNRATE_NO_UPDATE_CHECK` | `1` stops all update checks, also the button. |
| `BURNRATE_NO_PRICE_FEED` | `1` uses only the prices that came with the app. |
| `BURNRATE_DESKTOP_NOTIFICATIONS` | `0` turns off all notifications. |
| `BURNRATE_USAGE_ONLY` | `1` records usage only. There are no limits, running sessions, forecasts or notifications. |
| `BURNRATE_HIDE_LOCAL_TITLES` | `1` stores no session names. Without it, only names you typed yourself in Grok Build or Traycer are kept. |
| `BURNRATE_PORT` | The local port. The default is `17331`. When that is taken, the app uses one from `17332` to `17350`. |
| `SPEND_TIMEZONE` | The time zone for "today" and quiet hours, for example `Europe/Berlin`. The default is your system's. |
| `SPEND_DATABASE_PATH` | Another place for the database. The default is `%LOCALAPPDATA%\BURNRATE\spend.db`. |
| `SPEND_PRICING_PATH` | A folder with your own [price files](pricing.md#price-files). It turns [live prices](pricing.md#live-prices) off. |
| `BURNRATE_DATA_ROOT` | Another data folder. Set it in your system, because the `.env` file is inside that folder. |
| `BURNRATE_BACKUP_RETENTION_COUNT` | How many database backups are kept. The default is 5. |
| `BURNRATE_WEBVIEW_GPU` | `1` lets the window use the graphics card. The default draws in software to save memory. |
| `BURNRATE_WEBVIEW_LOW_MEMORY` | `0` turns off the memory saving of the window. |
| `BURNRATE_TK_FALLBACK` | `1` opens the basic window on Windows instead of the normal one. |

### Limits and accounts

The first five are the plan checks. `1` turns one on and `0` turns it off. Without a value, a new installation leaves it off and the app asks you. An installation updated from 0.6.42 or earlier leaves it on. [What each one reads](providers.md#limits-read-with-a-saved-sign-in)

| Variable | What it does |
| --- | --- |
| `BURNRATE_ENABLE_ZAI_QUOTA` | Z.AI Coding Plan credits. |
| `BURNRATE_ENABLE_OPENCODE_GO_QUOTA` | OpenCode Go limits. |
| `BURNRATE_ENABLE_MUSE_QUOTA` | Muse Code limits. |
| `BURNRATE_ENABLE_AGY_QUOTA` | Antigravity limits from the `agy` command. |
| `BURNRATE_ENABLE_TRAYCER_CLI` | Claude and Grok limits and running agents from the Traycer command. |
| `BURNRATE_PLAN_CHECKS` | What a plan check without a value of its own does: `ask` waits for your yes, `on` runs it. The app writes this line itself on its first start. You do not have to set it. |
| `BURNRATE_ENABLE_CLAUDE_STATUSLINE` | `1` uses the [Claude status-line snapshot](providers.md#optional-claude-status-line-snapshot). Off by default. |
| `BURNRATE_CLAUDE_ACCOUNT_DIRS`, `BURNRATE_CODEX_PROFILE_DIRS`, `BURNRATE_OPENCODE_PROFILE_DIRS` | Folders of [more accounts](providers.md#more-than-one-account), with `;` between them on Windows. |
| `BURNRATE_CLAUDE_HARNESS_DIRS` | More folders where Traycer keeps Claude accounts. |
| `OPENROUTER_MANAGEMENT_KEY`, `DEEPSEEK_BALANCE_KEY`, `OPENAI_ADMIN_KEY`, `ANTHROPIC_ADMIN_KEY` | API keys. Adding them in **Settings → Sources** is safer, because the app then keeps them in your system's password store. |

### Sync server

These are for a server you run yourself. [Self-hosting](self-hosting.md) explains when you need them.

| Variable | What it does |
| --- | --- |
| `BURNRATE_CENTRAL_SERVER` | `1` runs this installation as the sync server. |
| `BURNRATE_SETUP_TOKEN` | One-time token for creating the first owner. |
| `BURNRATE_ACCESS_TOKEN` | Recovery credential for registration and key changes. It gives full access only with `BURNRATE_ALLOW_ADMIN_BEARER=1`. |
| `BURNRATE_HUB_ALLOW_PUBLIC` | `1` allows an address outside this computer, a private network or Tailscale. |
| `BURNRATE_TRUSTED_PROXIES` | Addresses of proxies whose `X-Forwarded-For` and `X-Forwarded-Proto` headers are trusted. The default is `127.0.0.1,::1`. `none` trusts no proxy. Wildcards are refused. |
| `BURNRATE_ALLOWED_HOSTS`, `BURNRATE_ALLOWED_ORIGINS` | Exact host names and origins allowed behind a proxy. |
| `BURNRATE_HUB_SSH`, `BURNRATE_HUB_PATH`, `BURNRATE_HUB_SERVICE`, `BURNRATE_HUB_BRANCH` | Defaults for `burnrate hub update`. |
| `BURNRATE_HUB_PREFLIGHT` | Full path of your own check on the server. `burnrate hub update` runs it with `sudo` and stops before the restart if it fails or is missing. |

On the computers that connect to it:

| Variable | What it does |
| --- | --- |
| `BURNRATE_HUB_URL` | The server's address. It wins over the address you typed in the app. |
| `BURNRATE_SYNC_TOKEN` | The token for `burnrate sync`, instead of `--token-file`. |

### Signed copies

| Variable | What it does |
| --- | --- |
| `BURNRATE_REQUIRE_SIGNED_NATIVE` | `1` starts the desktop app only when it is code-signed. |
| `BURNRATE_NATIVE_THUMBPRINTS` | The SHA-1 thumbprints of the certificates you accept. |

## Command line

The `burnrate` command comes with the [Python package](install.md#macos-and-linux), which also works on Windows. The Windows installer does not add it. Add `--help` to any command to see its options.

```powershell
burnrate --version
burnrate desktop                       # open the window
burnrate desktop --demo                # open it with sample data
burnrate doctor                        # check the installation; changes nothing
burnrate serve                         # run only the background service
burnrate init                          # create the database
burnrate coverage --days 7             # show what was recorded; changes nothing
burnrate demo                          # sample data on http://127.0.0.1:17377
burnrate wipe --credentials --data --yes   # erase keys, database, logs and window data
```

`burnrate wipe` cannot be undone. [What it removes](privacy.md#how-to-wipe)

Plans, with example values:

```powershell
burnrate subscription list
burnrate subscription add --tool-key codex --name "Codex" --amount-usd 20 --cadence monthly --start-date 2026-09-01
burnrate subscription apply --json '<payload>'
```

More than one computer:

```powershell
burnrate sync --token-file <path>      # send usage to your server, again and again
burnrate sync --token-file <path> --once
burnrate machines list
burnrate machines revoke --id <machine_id>
burnrate machines delete-data --id <id> --confirm <id>   # add --keep-backup to keep a copy
```

On your own server:

```powershell
burnrate hub update --ssh <host> --tag vX.Y.Z --dry-run   # leave out --dry-run to do it
burnrate hub create-owner <email>
burnrate hub reset-password <email>
burnrate hub delete-owner <email> --yes
```

For maintainers: `burnrate pricing-audit`, `burnrate pricing-refresh` and `burnrate backfill <source>`. [Before you use backfill](troubleshooting.md#advanced-backfill-cli-only)

## Hub address resolution & remote access

The app looks for the address of your sync server in this order:

1. `BURNRATE_HUB_URL`, from your system or the `.env` file.
2. An address built into the app. Public releases have none.
3. The address you typed in the app. It is removed when you sign out.

The address is left out of logs, error messages and diagnostics.

If the server cannot be reached when you sign out, the app tells it the next time you sign in to that server.

To reach your server from outside your network, see [Tailscale Serve](self-hosting.md#with-tailscale-serve-instead-of-caddy). For older servers, see [Upgrade the sign-in](self-hosting.md#auth-model-upgrade-and-rollback).
