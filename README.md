<p align="center">
  <img src="docs/images/mark.svg" width="72" height="72" alt="">
</p>

<h1 align="center">myBurnRate</h1>

<p align="center">
  <strong>Know when your AI plan runs out.</strong><br>
  Track usage across coding agents, find a backup when a limit hits<br>
  and see what each repository would cost at published API rates.
</p>

<p align="center">
  <a href="https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/myBurnRate_0.6.42_x64-setup.exe"><img alt="Download for Windows x64" src="https://img.shields.io/badge/Download_for_Windows_x64-194EDB?style=for-the-badge"></a>
  <a href="docs/install.md#macos-and-linux"><img alt="Install on macOS or Linux" src="https://img.shields.io/badge/macOS_%26_Linux-172441?style=for-the-badge"></a>
</p>

<p align="center">
  <a href="https://extrahigheffort-labs.github.io/myburnrate/#forecast">Try a forecast</a> ·
  <a href="docs/providers.md#connecting-sources">Connect your tools</a> ·
  <a href="docs/install.md#verify-a-download">Verify a download</a> ·
  <a href="#documentation">Documentation</a>
</p>

<p align="center">
  <a href="https://github.com/ExtraHighEffort/myBurnRate/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ExtraHighEffort/myBurnRate/actions/workflows/ci.yml/badge.svg?branch=prod"></a>
  <a href="https://github.com/ExtraHighEffort/myBurnRate/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/ExtraHighEffort/myBurnRate?sort=semver&amp;label=release"></a>
  <a href="LICENSE"><img alt="Apache 2.0 license" src="https://img.shields.io/badge/license-Apache--2.0-355173"></a>
</p>

<p align="center">
  <img src="docs/images/native-desktop.png" width="820" alt="Overview predicts Claude Code will run out at 3:30 PM and suggests Codex until the reset. Spend breaks down the same day by model and API cost.">
  <br><sub>Overview and Spend with sample data. Try the desktop with <code>burnrate desktop --demo</code> after installing the Python package.</sub>
</p>

## What you can see

- **How long will this plan last?** See the estimated time left in each usage window, the next reset and which tool can cover a gap.
- **Which project used the most?** Break down usage by repository, tool or model. Compare the same tokens at another model’s rates.
- **Is the subscription worth keeping?** Compare a plan’s cost with the API value of the work it covered over the same period.

Pin the **mini monitor** to a corner of your screen. Hover for the next reset, your backup tool and the other plans running low.

<p align="center">
  <img src="docs/images/corner-pill.png" width="740" alt="Compact mini monitor and its expanded forecast in light and dark themes, using sample data.">
</p>

## Supported tools

| Tool | Usage and API value | Plan or balance |
| --- | --- | --- |
| Claude Code, including extra accounts | Local transcripts | 5-hour and weekly |
| Codex | Local sessions | Weekly, and 5-hour on plans that have it |
| OpenCode with Z.AI Coding Plan and ZCode | Local sessions | Shared 5-hour and weekly credits |
| OpenCode Go (experimental), including extra profiles | Local sessions | 5-hour, weekly and monthly |
| Grok Build (experimental) | Local sessions | Weekly |
| Google Antigravity (experimental) | Local usage | Gemini and third-party windows |
| Muse Code (experimental) | Local usage | 5-hour and weekly |
| GitHub Copilot CLI (experimental) | Per-call usage and metered cost | — |
| Qoder (experimental) | Tokens and credits | — |
| MiniMax Agent (experimental) | Local token counts | — |
| Traycer (experimental) | OpenRouter and historical Grok usage | — |
| OpenRouter via Traycer | Traycer usage | Prepaid USD balance with a management key |
| DeepSeek | — | Prepaid balance with an API key |
| OpenAI and Anthropic organizations | Optional admin API | — |

[Source locations, account setup and duplicate handling](docs/providers.md)

## Install

**Current release** · [v0.6.42](https://github.com/ExtraHighEffort/myBurnRate/releases/tag/v0.6.42) · [Release notes](docs/releases/RELEASE-0.6.42.md) · [Changelog](CHANGELOG.md)

**Windows 10 or 11, x64** — [Download the installer](https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/myBurnRate_0.6.42_x64-setup.exe). It installs for your user account. Windows may show an unknown publisher. [Verify the download](docs/install.md#verify-a-download) before running it.

**macOS and Linux** — Follow the [Python 3.12 setup guide](docs/install.md#macos-and-linux) to install the wheel in a virtual environment. The app is distributed on GitHub Releases and has no PyPI package.

On first launch, open **Settings → Sources**, choose **Auto-detect**, review the suggested locations and select **Connect**. [Troubleshoot an empty dashboard](docs/troubleshooting.md#empty-hud-right-after-install).

<details>
<summary>Command-line installation and verification</summary>

On Windows, the [PowerShell installer](https://github.com/ExtraHighEffort/myBurnRate/releases/latest/download/install-native.ps1) checks the installer’s size, checksum and update signature. [Review the script and verification steps](docs/install.md#windows-powershell) first.

With a Python 3.12 virtual environment active, install the current wheel and try sample data.

```bash
python -m pip install "https://github.com/ExtraHighEffort/myBurnRate/releases/download/v0.6.42/burnrate-0.6.42-py3-none-any.whl"
burnrate desktop --demo
```

To verify a downloaded wheel, run these commands in the directory containing the wheel and its matching `SHA256SUMS`. The first uses GitHub CLI. The second uses GNU coreutils.

```bash
gh attestation verify burnrate-0.6.42-py3-none-any.whl --repo ExtraHighEffort/myBurnRate --source-ref refs/tags/v0.6.42
sha256sum -c --ignore-missing SHA256SUMS
```

</details>

## Privacy and security

The desktop app works without a myBurnRate account. It reads local usage records, keeps its database on your computer and listens on `127.0.0.1`. It does not store your prompts, code or responses. Price and update checks contact GitHub. Provider connections and multi-computer sync are optional.

[What leaves your device](docs/privacy.md) · [Update signatures](docs/code-signing.md) · [Security policy](SECURITY.md)

## How the numbers work

If you pay **$20** for a plan and the same usage would cost **$75** at API rates, your subscription still costs **$20**. myBurnRate shows the API estimate separately so you can compare plans.

| Display | Meaning |
| --- | --- |
| `$12.50` | Exact amount from an authoritative source and matching rates |
| `≈ $12.50` | Estimate based on recorded usage and published prices |
| `≥ $12.50` | Only part of the usage can be priced |
| `—` | No reliable value available |

[Pricing methodology](docs/pricing.md#methodology) · [Architecture and data flow](docs/architecture.md)

## Upgrade, uninstall & build from source

- **Update** an installed Windows app or managed desktop under **Settings → General → Check for updates → Install & restart**. See [other installation types and older clients](docs/install.md#update-an-existing-installation).
- **Uninstall** through Windows Installed Apps or remove the wheel from its Python environment. [Keep or remove local data](docs/install.md#uninstall).
- **Build** from source with the [development setup](CONTRIBUTING.md#development-setup).

<details>
<summary>Optional · Permanently remove local data</summary>

This is separate from uninstalling. [Back up your data](docs/troubleshooting.md#backup-and-restore) and read [what gets erased](docs/privacy.md#how-to-wipe) first. With the CLI still installed, `burnrate wipe --credentials --data --yes` deletes myBurnRate credentials, the database, logs and caches.

</details>

## Documentation

| I want to… | Start here |
| --- | --- |
| Set up the desktop | [Installation](docs/install.md) · [Sources](docs/providers.md) · [Desktop guide](docs/native-app.md) |
| Understand a number | [Pricing and plans](docs/pricing.md) · [Troubleshooting](docs/troubleshooting.md) |
| Run my own setup | [CLI and settings](docs/configuration.md) · [Self-hosting](docs/self-hosting.md) · [Cloud deployment](docs/cloud-deployment.md) |
| Contribute | [Roadmap](ROADMAP.md) · [Development](CONTRIBUTING.md) · [Releases](docs/releasing.md) |

## Support and license

[Report a bug](https://github.com/ExtraHighEffort/myBurnRate/issues/new?template=bug_report.md) · [Request a feature](https://github.com/ExtraHighEffort/myBurnRate/issues/new?template=feature_request.yml) · [Report a vulnerability privately](https://github.com/ExtraHighEffort/myBurnRate/security/advisories/new) · [Code of conduct](CODE_OF_CONDUCT.md)

Released under the [Apache License 2.0](LICENSE). See [third-party notices](NOTICE). myBurnRate is an independent project and is unaffiliated with the providers it supports.
