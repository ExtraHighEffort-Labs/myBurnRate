# Roadmap

This is what we intend to work on. It is not a promise, and there are no dates. For what already works, see the [README](README.md) and the [releases](https://github.com/ExtraHighEffort/myBurnRate/releases).

## Now

These are being finished for the next release.

- **A calmer first start.** Show clearly which tools were found, what to do when nothing was found, and sample data to look at first.
- **Codex's 5-hour limit.** Show it next to the weekly limit on plans that have one.
- **Keep updates working.** Versions 0.6.41 and later accept updates from this repository and from ExtraHighEffort-Labs, so they can keep updating if the project's address changes. Version 0.6.40 would then need [one manual download](docs/install.md#update-an-existing-installation), as older versions already do. Your history and settings stay in place.

## Next

- **A signed Windows installer.** The installer has no Windows publisher signature yet, so Windows warns about it and some computers block it. The release process has a step for it. It needs a certificate. See [code signing](docs/code-signing.md).
- **Install with winget.** One command to install and update on Windows.

## Later

- **The full window on macOS and Linux.** Today they get a basic window with tokens and API value.
- **Usage from WSL.** The Windows app cannot read the files of tools that run inside WSL.

## Not planned

- **Sitting between your tool and its provider.** The app reads usage after the fact. It does not forward model requests.
- **Reading Claude's sign-in.** Claude limits come from what Claude Code, Claude Desktop or Traycer already saved or report.
- **Analytics.** The app does not report how you use it.
- **Saving prompts or code.**
- **A hub on the public internet.** Your [own hub](docs/self-hosting.md) belongs on a private network.

## Help us choose

These reports are the most useful:

| Topic | What to include |
| --- | --- |
| A forecast that was wrong | The tool, the limit, when it really ran out and your time zone |
| A tool we do not support | Which files it writes, with a made-up sample |
| A wrong or missing price | The model name and a link to the provider's price page |
| Trouble installing | Your system, how you installed and the first step that went wrong |

[Open an issue](https://github.com/ExtraHighEffort/myBurnRate/issues/new/choose). Leave out personal paths, account details and real session files.
