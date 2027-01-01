<p align="center">
  <a href="https://extrahigheffort-labs.github.io/myburnrate/"><img src="docs/images/banner.png" width="1280" alt="myBurnRate. Know when your AI plan runs out, and which of your other tools can carry you to the reset."></a>
</p>

<h1 align="center">myBurnRate</h1>

<p align="center">
  A free desktop app for people who code with more than one AI plan.<br>
  It reads usage that Claude Code, Codex, OpenCode, Grok and others already save on your computer,<br>
  then tells you when a plan runs out, what can take over and when it comes back.
</p>

<p align="center">
  <a href="https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.1/myBurnRate_0.7.1_x64-setup.exe"><img alt="Download for Windows x64" src="https://img.shields.io/badge/Download_for_Windows_x64-151412?style=for-the-badge"></a>
  <a href="docs/install.md#linux"><img alt="Basic window for Linux" src="https://img.shields.io/badge/Linux_(basic)-6B5FB5?style=for-the-badge"></a>
</p>

<p align="center">
  <a href="https://extrahigheffort-labs.github.io/myburnrate/#forecast">Try a forecast in your browser</a> ·
  <a href="docs/providers.md#connecting-sources">Supported tools</a> ·
  <a href="docs/faq.md">Questions</a> ·
  <a href="#documentation">Documentation</a>
</p>

<p align="center">
  <a href="https://github.com/ExtraHighEffort-Labs/myBurnRate/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ExtraHighEffort-Labs/myBurnRate/actions/workflows/ci.yml/badge.svg?branch=prod"></a>
  <a href="https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/ExtraHighEffort-Labs/myBurnRate?sort=semver&amp;label=release"></a>
  <a href="LICENSE"><img alt="Apache 2.0 license" src="https://img.shields.io/badge/license-Apache--2.0-355173"></a>
</p>

<p align="center">
  <img src="docs/images/demo.gif" width="720" alt="Claude Code runs out around 3:30 PM. Working faster moves the time to 3:07 PM. Preview then marks Codex as cover from 3:30 PM until Claude Code is back at 4:34 PM.">
  <br><sub>The Windows app with sample data.</sub>
</p>

## What it answers

- **Will I make it to the reset?** The headline names the time your main tool runs out, worked out from your recent pace.
- **What do I use instead?** It names another tool, or another account, with room for the *whole* gap. If there is none, it says so.
- **Which project used it all?** See usage by project, model or tool, and what it would have cost at public API rates.
- **What if I switched models?** In [Spend](docs/native-app.md), choose a model and compare its simulated API value with the original. Try just part of your workload with **Adjust**.
- **Is each plan worth keeping?** Compare a plan's price with the API value of the work it covered. Then try pausing one and see which gaps lose their backup.

<p align="center">
  <img src="docs/images/native-desktop.png" width="900" alt="Two views with sample data. Spend lists today's projects at API rates. Plans compares each subscription's price with its API value.">
</p>

The **mini monitor** sits in a corner of your screen and shows the time left. Point at it for the next reset, your backup and other plans running low.

<p align="center">
  <img src="docs/images/corner-pill.png" width="740" alt="The mini monitor and its card in light and dark themes, with sample data.">
</p>

## Install

**Windows 10 or 11, x64.** [Download the installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.1/myBurnRate_0.7.1_x64-setup.exe) ([v0.7.1](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/tag/v0.7.1), [release notes](docs/releases/RELEASE-0.7.1.md)). It needs no administrator rights.

> [!NOTE]
> The installer is not signed yet, so Windows may say **Windows protected your PC**. [Check the download](docs/install.md#verify-a-download) first, then choose **More info → Run anyway**. If Smart App Control is on, Windows blocks unsigned apps and has no exception for a single app. [More about Windows warnings](docs/install.md#windows-warnings)

**Linux.** For now you get a [basic window](docs/install.md#linux) with tokens and API value by tool and model. Forecasts, backup suggestions, Plans and the mini monitor need Windows. It installs from a Python 3.12 wheel. macOS is not supported.

> [!WARNING]
> Do not run `pip install burnrate`. On PyPI that name belongs to an unrelated project. myBurnRate is only on GitHub Releases.

Then open myBurnRate. It lists the tools it found, and there is usually nothing else to set up. No tools yet? Choose **See it with sample data**.

## Supported tools

<!-- What works with each tool. Made by python -m spend_app.provider_directory --write -->

| Tool | Usage and API value | Limit or balance |
| --- | --- | --- |
| Claude Code | Its session files. You can add more accounts. | 5-hour and weekly. Claude Ultra has only the weekly one. |
| Codex | Session files of the app, the CLI and VS Code. You can add more profiles. | 5-hour and weekly. Some plans have only the weekly one. |
| OpenCode | Its local database. You can add more profiles. | No limits of its own. The Z.AI Coding Plan and OpenCode Go you can use in it have theirs. |
| Z.AI Coding Plan | Runs in OpenCode and ZCode, counted under those tools | 5-hour and weekly. Both count credits. |
| ZCode | Its local database. Only runs on the Z.AI Coding Plan. | 5-hour and weekly. The same ones as Z.AI Coding Plan. |
| OpenCode Go *(experimental)* | Runs in OpenCode. You can add more profiles. | 5-hour, weekly and monthly |
| Grok Build *(experimental)* | Its session files | Weekly. Read from its own log, so use it once for a new reading. |
| Antigravity *(experimental)* | The open Antigravity app, and conversations started in T3 Code | 5-hour and weekly. Gemini models have their own, and Claude and GPT models share theirs. |
| Muse Code *(experimental)* | Its session files | 5-hour and weekly. Meta reports them only for a few hours after you use Muse. |
| GitHub Copilot CLI *(experimental)* | Each call in its session files | No limits |
| Qoder *(experimental)* | Tokens and credits in its session files | No limits |
| MiniMax Agent *(experimental)* | Token counts in its local database | No limits |
| Traycer *(experimental)* | Runs you started from Traycer | No limits of its own. It can add those of Claude Code and Grok Build. |
| OpenRouter | Runs in OpenCode and Traycer, counted under those tools | Prepaid balance, with a management key |
| DeepSeek | Runs in OpenCode, counted under that tool | Prepaid balance in US dollars, with an API key |
| OpenAI Admin | OpenAI's reports for your whole organization | No limits |
| Anthropic Admin | Anthropic's reports for your whole organization | No limits |

**Not supported:** Cursor, xAI API and Requesty.

<!-- End of what works with each tool -->

*Experimental* means the tool can change its files without notice, and that source can stop until myBurnRate catches up. Tools that run inside WSL are not read by the Windows app. [Where each source is read](docs/providers.md)

## Privacy

There is no myBurnRate account to create, and the app has no analytics or telemetry of its own. Your prompts, replies and code are not stored. The database stays on your computer, and the app listens only on `127.0.0.1`.

| What leaves your computer | When | Turn it off |
| --- | --- | --- |
| Update check, to GitHub | Shortly after start, then daily | `BURNRATE_NO_UPDATE_CHECK=1` |
| Public price list, from GitHub | Every 15 minutes | `BURNRATE_NO_PRICE_FEED=1` |
| A request for your limits, to Z.AI, OpenCode or Muse Code | Only after you say yes in setup or **Settings → Sources**. The request carries the sign-in that tool saved on your computer | **Settings → Sources** |
| The same, through the `agy` or Traycer command | Only after you say yes. The command uses its own sign-in | **Settings → Sources** |
| Balances, organization usage and sync | Only after you set them up | Disconnect or sign out in **Settings** |
| Diagnostic data, to Microsoft | While the window is open. It comes from WebView2, the Windows part that draws the window | [Partly, in Windows](docs/privacy.md#the-window) |

The names starting with `BURNRATE_` go in the app's settings file: [how to set one](docs/configuration.md#set-a-variable). If you updated from 0.6.42 or earlier, the limit requests you had [stay on](docs/privacy.md#plan-checks).

For Claude Code and Codex it reads limits those tools already save. It never reads your Claude sign-in. [Everything it reads and sends](docs/privacy.md) · [Security policy](SECURITY.md)

## How to read the numbers

Three different things are easy to mix up:

- **Limits** come from the tool or its provider: 54% left, back at 4:34 PM.
- **Forecasts** are estimates from your recent pace. They change when your pace does. [How forecasts work](docs/native-app.md#pace-forecasts--desktop-notifications)
- **API value** is what the same tokens would cost at public API rates. It is **not your bill**. A $20 plan still costs $20 when its usage is worth $75.

| Display | Meaning |
| --- | --- |
| `$12.50` | What the tokens would cost at public API prices. An estimate, not a bill |
| `$12.50+` | At least this much. Part of the usage has no known price |
| **May be incomplete** beside the total | Part of the usage has no known price, or your other computers could not be read. Select it to see why |
| `—` | Not known. It is never shown as zero |

[How prices are worked out](docs/pricing.md#methodology), and [what they leave out](docs/pricing.md#what-the-value-leaves-out)

## Update or remove

- **Update** in **Settings → General → Check for updates → Install & restart**. The app checks a signature before it installs anything. [Other installation types](docs/install.md#update-an-existing-installation)
- **Remove** it in Windows **Settings → Apps → Installed apps**. Your history stays unless you tick **Also delete my myBurnRate data**. [Remove everything](docs/install.md#uninstall)

<details>
<summary>Install from the command line, or check a download</summary>

On Windows, the [PowerShell installer](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/latest/download/install-native.ps1) checks the installer's size, checksum and update signature. [Read the script and the steps](docs/install.md#windows-powershell) first.

In a Python 3.12 virtual environment, install the wheel and open the sample data. No Python 3.12? [Use uv](docs/install.md#linux).

```bash
python -m pip install "https://github.com/ExtraHighEffort-Labs/myBurnRate/releases/download/v0.7.1/burnrate-0.7.1-py3-none-any.whl"
burnrate desktop --demo
```

To check a wheel, run these where the wheel and its `SHA256SUMS` are. The first uses GitHub CLI, the second GNU coreutils.

```bash
gh attestation verify burnrate-0.7.1-py3-none-any.whl --repo ExtraHighEffort-Labs/myBurnRate --source-ref refs/tags/v0.7.1
sha256sum -c --ignore-missing SHA256SUMS
```

</details>

## Documentation

| I want to… | Start here |
| --- | --- |
| Get going | [Install](docs/install.md) · [Connect tools](docs/providers.md#connecting-sources) · [Desktop guide](docs/native-app.md) |
| Fix something | [Troubleshooting](docs/troubleshooting.md) · [Questions](docs/faq.md) |
| Understand a number | [Pricing and plans](docs/pricing.md) · [Privacy](docs/privacy.md) |
| Use several computers | [Self-hosting](docs/self-hosting.md) · [Settings and commands](docs/configuration.md) |
| Contribute | [Contributing](CONTRIBUTING.md) · [Architecture](docs/architecture.md) · [Roadmap](ROADMAP.md) · [Changelog](CHANGELOG.md) |

## Help and feedback

[Report a bug](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues/new?template=bug_report.yml) · [Suggest something](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues/new?template=feature_request.yml) · [Report a vulnerability privately](https://github.com/ExtraHighEffort-Labs/myBurnRate/security/advisories/new) · [Code of conduct](CODE_OF_CONDUCT.md)

Made by [ExtraHighEffort Labs](https://extrahigheffort-labs.github.io/). Released under the [Apache License 2.0](LICENSE), with [third-party notices](NOTICE). myBurnRate is independent and not affiliated with the companies whose tools it supports.
