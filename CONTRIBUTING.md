# Contributing to myBurnRate

Thanks for helping. You do not need to know the whole project to make a useful change. This page covers setup, the checks to run, and how to add a price or a tool.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md). Your contribution is licensed under [Apache-2.0](LICENSE). There is nothing to sign.

**Found a security problem or a leaked key?** Do not open an issue. Follow [SECURITY.md](SECURITY.md).

**Use made-up data only.** Never put real session files, prompts, databases, keys, email addresses or personal paths in an issue, pull request, test or screenshot. Tests and examples use invented names such as Northwind.

## Good first contributions

Look at issues marked [good first issue](https://github.com/ExtraHighEffort-Labs/myBurnRate/labels/good%20first%20issue). If there are none, these are good places to start:

- **A missing or wrong price.** You edit one YAML file and link the provider's price page. See [adding a price revision](#adding-a-price-revision).
- **A step in the docs that did not work for you.** Fix the sentence that sent you the wrong way.
- **A message in the app that you did not understand.** Propose clearer words.
- **A test for a bug you can describe with made-up data.**

Small fixes can go straight to a pull request. For a new tool, a new setting, or a change to prices or stored data, open an issue first so we can agree on the approach. One change per pull request.

Please leave version numbers, release notes and tags to the maintainer.

## Development setup

You need Python 3.12 and Git. The full window works only on Windows. The service, the readers and most tests also work on Linux.

Windows PowerShell:

```powershell
git clone https://github.com/ExtraHighEffort-Labs/myBurnRate.git
cd myBurnRate
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

Linux:

```sh
git clone https://github.com/ExtraHighEffort-Labs/myBurnRate.git
cd myBurnRate
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Check that it works with sample data. This does not read your own usage:

```sh
burnrate desktop --demo
```

| Command | What it does |
| --- | --- |
| `burnrate demo` | Runs only the service with a month of sample data in a temporary folder |
| `burnrate doctor` | Checks Python, the database, prices, the window's files and the port |
| `burnrate desktop --check-only` | Checks whether this computer can show the window |

To run it on your own data, set `BURNRATE_DEV=1` first. The database then stays inside the repository, in a folder Git ignores. If myBurnRate is also installed on this computer, close it, because both use port 17331.

`install.ps1` sets up the source version to start with Windows. `scripts/uninstall-burnrate.ps1` removes it. You do not need them to contribute.

### Where things are

| Path | Contents |
| --- | --- |
| `spend_app/` | The service, readers, prices, sync and window |
| `spend_app/adapters/` | One reader per tool |
| `spend_app/ui/` | The page inside the window. It is built into `spend_app/wealthfront_ui.html`. Do not edit that file |
| `pricing/` | Prices, one file per provider |
| `tests_spend/` | Tests |
| `packaging/`, `scripts/` | Installer and release tools |
| `deploy/` | Docker files for a hub and a multi-user server |

[Architecture](docs/architecture.md) explains how the parts work together.

## Checks to run

Run the tests for the part you changed:

```sh
python -m pytest tests_spend/test_pricing.py -q
```

| You changed | Run |
| --- | --- |
| A price | `python -m pytest tests_spend/test_pricing.py tests_spend/test_price_history.py -q` |
| A document | `python -m pytest tests_spend/test_docs_procedures.py -q` |
| The page in the window | `python -m spend_app.ui.build`, then `python -m pytest tests_spend/test_ui_bundle_freshness.py tests_spend/test_wealthfront_ui.py tests_spend/test_wealthfront_layout.py -q` |
| Python code | The tests of that module, then `python -m ruff check --select E9,F63,F7,F82 spend_app tests_spend` |

`python -m pytest -n auto` runs everything. This takes a few minutes on Linux and can take 20 minutes or more on Windows. You can leave it to the pull request checks.

Commit the rebuilt `wealthfront_ui.html` together with changes in `spend_app/ui/`.

### Rules for the window

- Put colors only in `spend_app/ui/css/00_tokens.css`, for both light and dark.
- Text is at least 10.5 px, with a contrast of 4.5:1 or more.
- Nothing is cut off or overlaps at widths from 304 to 480 px.
- Keep existing element IDs and classes.

`python scripts/validate-browser.py` tests the page in Google Chrome. It needs Chrome and Node.js.

### Dependency locks

After you change a dependency in `pyproject.toml`, run these commands and commit all five files:

```sh
uv lock
uv export --locked --no-dev --extra build --no-emit-project --format requirements.txt -o requirements-build.txt
uv export --locked --no-dev --no-emit-project --format requirements.txt -o requirements-runtime.txt
uv export --locked --extra dev --no-emit-project --format requirements.txt -o requirements-dev.txt
uv export --locked --extra dev --extra build --no-emit-project --format requirements.txt -o requirements-ci.txt
```

## Adding a price revision

Prices are in `pricing/<provider>.yaml`. This is an example with an invented provider:

```yaml
provider: northwind
exactness: derived
prices:
  - model_key: northwind:northwind-2
    aliases: [opencode:northwind-2]
    input_per_mtok: 2.00
    cached_input_per_mtok: 0.20
    cache_write_per_mtok: 2.50
    output_per_mtok: 8.00
    effective_from: 2026-11-03T00:00:00Z
    source_url: https://docs.example.com/pricing
```

1. Find the price on the provider's own page. Resellers and price lists from other projects do not count.
2. Copy the rates per million tokens. If the page does not state one, say so in the pull request. Do not guess, and do not use zero for "unknown".
3. Set `effective_from` to the day the price started. Go further back only if you can link a page that shows the same price then. The [Wayback Machine](https://web.archive.org/) often has one.
4. If the price changed, keep the old entry. Add `effective_to` to it with the same time as the new `effective_from`. Two entries for one model must not overlap.
5. Add other names that tools use for the model under `aliases`.
6. Use `exactness: derived` for published prices. `exact` is only for usage that comes from the provider's own billing.
7. Run the price tests.

Look at an existing file for prices that depend on prompt length, for one-hour cache writes, and for what Fast mode and US-only processing cost (`fast_multiplier`, `us_multiplier`).

When a provider stops a model, add `effective_to` and `retired: true` to its entry and keep it. Older usage still needs the price.

The app also downloads [live prices](docs/pricing.md#live-prices), which cover many new models without a change here. A price you edit by hand wins over the live one. Add `automatic: false` to an entry that the feed must not change.

## Adding a provider

Open an issue first with the [new tool form](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues/new?template=new_tool.yml). We need to know which files the tool writes and what they look like.

`spend_app/adapters/minimax_local.py` is a small reader to copy from.

1. **Write the reader** in `spend_app/adapters/<tool>_local.py`. It opens files read-only and returns rows with tokens, model and time. Give each call an ID made from the data, so reading a file twice adds nothing. Do not keep any conversation text.
2. **Register it** in `spend_app/providers.py`: the default folder, a `ConnectionSpec` and a provider entry. Mark it `experimental` if the tool does not document its files.
3. **Add its name, color and logo.** `git grep minimax_local` and `git grep '"minimax"'` show every place an existing tool appears.
4. **Add prices** if the models have none yet.
5. **Say what works with it** in `spend_app/provider_directory.py`: usage, prices, limits, balance and what it needs. Leave the limits empty if the app reads none. Then run `python -m spend_app.provider_directory --write`. It updates the tables in the README and on the providers page.
6. **Write tests** with files made up in the test. Cover normal data, no data, incomplete data and reading the same file twice.
7. **Update the docs**: [where the source is read](docs/providers.md#where-each-source-is-read) and [privacy](docs/privacy.md#what-it-reads).

A check that goes online needs more: an entry with its exact address in `spend_app/integration_policy.py`, a switch in **Settings → Sources** if it reuses another tool's sign-in, and a row in the [privacy page](docs/privacy.md#what-leaves-your-computer).

## Rules for all changes

**Privacy**

- Save usage only. Never save or log prompts, replies, code, tool calls, keys or full paths.
- Never read Claude's sign-in.
- Do not add analytics or any request the privacy page does not list.

**Numbers**

- Missing data stays missing. "Unknown", "no price" and "$0" are three different things.
- Keep input, cached input, cache writes, output and reasoning apart. Do not count reasoning twice.
- Never invent a limit for a pay-as-you-go provider.
- A provider outage must not look like zero usage.

**Providers**

- The app never sits between a tool and its provider.
- A failure in one reader must not stop the others.
- Do not call the app official, and do not suggest that a provider supports it. Record the source and license of any logo or other bundled file in `NOTICE`.

**Tests**

- No internet, no real keys and no real home folder. Use `tmp_path`, and pass in the clock and the web answers.

## Pull requests

- Say what was wrong, what you changed and how you checked it.
- Write commit subjects as a short instruction, for example "Read Codex's five-hour limit on plans that have one".
- Update the docs in the same pull request if people will notice the change.
- Open it as a draft while you work. The checks start when you mark it ready. They run again after each push.
- `prod` accepts a pull request only when all checks pass and it is up to date.

You do not have to fix a failed check alone. Say where you are stuck.

Questions are welcome in [issues](https://github.com/ExtraHighEffort-Labs/myBurnRate/issues).
