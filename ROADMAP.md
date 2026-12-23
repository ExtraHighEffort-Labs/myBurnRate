# Roadmap

This is what we intend to work on. It is not a promise, and there are no dates. For what already works, see the [README](README.md) and the [releases](https://github.com/ExtraHighEffort-Labs/myBurnRate/releases).

## Now

- **Keep updates working.** myBurnRate now lives in the ExtraHighEffort Labs organization, and links to the old address redirect. Versions 0.6.41 and later update in the app. Older ones need [one manual download](docs/install.md#update-an-existing-installation). Your history and settings stay in place.

## Next

- **A signed Windows installer.** The installer has no Windows publisher signature yet, so Windows warns about it and some computers block it. The release process has a step for it. It needs a certificate. See [code signing](docs/code-signing.md).
- **Install with winget.** One command to install and update on Windows.

## Later

- **The full window on Linux.** Today it gets a basic window with tokens and API value.
- **Usage from WSL.** The Windows app cannot read the files of tools that run inside WSL.

## Not planned

- **A version for macOS.** 0.6.42 was the last one that supported it.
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

[Open an issue](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues/new/choose). Leave out personal paths, account details and real session files.
