# Prices, plans and API value

**API value** is what your recorded tokens would cost at the provider's public API prices. It is an estimate, not a bill. If you pay a monthly fee, you do not owe this amount.

- [What the signs mean](#what-the-signs-mean)
- [How the value is worked out](#methodology)
- [What the value leaves out](#what-the-value-leaves-out)
- [Live prices](#live-prices)
- [Plans and value](#plans-and-value)
- [Price files](#price-files), for contributors

## What the signs mean

| You see | Meaning |
| --- | --- |
| `$12.50` | Everything in the period has a price. |
| `$12.50+` | Some usage has no known price or is incomplete. The real value is higher. |
| `—` | Nothing in it has a price. This is not zero. |
| `$0` | The usage really costs nothing, for example with a free model. |

Some detailed views put `≈` before an amount that is worked out from a public price. The weekly picture you can copy uses `≥` instead of `+`.

A price is missing? [What to do](troubleshooting.md#a-price-shows-)

## Methodology

1. **Each request counts once.** The app reads tokens per model request, as the tool recorded them. OpenCode records them per step.
2. **Tokens are fresh input, cache reads, cache writes and output.** Reasoning tokens are part of the output and are not added twice.
3. **The price is the one that was valid when the request finished.** A later price change does not alter older usage.
4. **Long prompts and busy hours count.** Some providers charge more for the whole request above a prompt length, for example above 272,000 tokens at OpenAI. DeepSeek V4.1 Flash and V4 Pro cost twice as much from 01:00 to 04:00 and from 06:00 to 10:00 UTC, Monday to Friday.
5. **Cache reads and writes have their own prices.** Claude's 5-minute and 1-hour cache writes are priced separately. OpenAI cache writes cost 1.25 times fresh input.
6. **A charge from the provider wins.** The app uses it instead of its own calculation when the source has one: OpenRouter through Traycer, Grok Build, Copilot CLI and the OpenAI and Anthropic organization reports.
7. **A cost estimated by the tool itself is the last choice.** It is used only when there is no price for the model and the tokens are complete.
8. **Nothing is guessed.** When part of a request is unknown, its tokens are shown and its value is not. A model without a price is never counted as `$0`.

Qoder sometimes records credits and no tokens. The app values them at Qoder's list price of $20 for 1,500 credits.

**Today** starts at midnight in your time zone. When a missing price is added later, the usage it covers gets its value automatically.

### What the value leaves out

The app does not know about these, so the value of such a request is off:

| Not included | What that does to the value |
| --- | --- |
| Fast and Ultrafast speed (Codex, OpenAI API, Claude) | Too low. These cost about 2 to 6 times the Standard price that the app uses. |
| Batch, Flex and background discounts | Too high, by up to half. |
| Surcharges for data residency, US-only processing, FedRAMP and Private Inference | Too low, by 10% to 40%. |
| 12-hour cache writes at OpenAI | Too low. The app uses the 30-minute price, which is half. |
| Claude Opus 4.6 and Sonnet 4.x prompts above 200,000 tokens before March 13, 2026 | Too low. The app uses the normal price. |
| Fees for Gemini cache storage, search and other tools | Not counted. |

When the provider's own charge is used (rule 6), it already includes them.

## Live prices

The app comes with a price list and keeps it up to date. It asks for the current list shortly after it starts and then every 15 minutes. The request carries no usage data. **Refresh pricing** asks at once.

The list is made by a [GitHub workflow](../.github/workflows/prices.yml) in this repository. It is scheduled every 15 minutes, but GitHub runs it only a few times a day. A new price can take some hours to reach you.

The workflow reads the official price pages of Anthropic, OpenAI, Google, xAI, Z.AI, DeepSeek, OpenCode Go and OpenRouter. Other providers are only watched, and a person updates their prices.

| Change on a price page | What happens |
| --- | --- |
| A new model | It has a price from the moment the workflow first reads it. Earlier usage of it stays without one. |
| A changed price | It is used once two readings agree, from the time of the first. |
| A price more than 3 times higher or lower, or a page that looks wrong | A person checks it first. |
| An OpenRouter price | It is used when it moved at least 2%, stayed the same for 24 hours and last changed at least 7 days ago. |
| A price the maintainers set by hand | It is never changed automatically. |

The app ignores a list that is older than its own release, misses many models or does not come from official pages. It then keeps the last good one. The same happens when you are offline. **Diagnostics** shows when prices were last checked.

Versions up to 0.6.42 cannot read a price with several prompt lengths from this list. They show `—` for those models.

To use only the prices in the app, set `BURNRATE_NO_PRICE_FEED=1`. [How to set it](configuration.md#environment-variables) Your own `SPEND_PRICING_PATH` turns live prices off too. The sample data never uses them.

## Plans and value

**Plans** puts the API value beside what your plans cost over the same days.

`3.2× plan cost` means the usage would have cost 3.2 times the plan's price at API rates. It is not profit, and it is not money you saved. A `+` means some usage has no price, so the real number is higher.

- A plan's cost is spread evenly over the days of its month, quarter or year. Halfway through the month, half the fee is counted.
- Two plans that use the same source are compared together. OpenCode and ZCode share one source.
- Usage outside the dates of any plan is not compared with a plan.
- Reports from OpenAI Admin and Anthropic Admin are left out.
- OpenRouter and DeepSeek are prepaid. They have no monthly fee, so they are not compared.

### Add or change a plan

Open **Settings → Plans**. The app suggests plans it recognizes. A price counts only after you confirm it.

- **Change price** is for a new price from a date on. Earlier days keep the old one.
- **Correct**, under **History**, fixes a mistake in the past. You see the effect before you save.
- **End plan** stops counting it after the last active day. The plan moves to **Ended plans**. To reopen it, choose **Correct** and clear the last active day.

Nothing here cancels or changes the subscription at the provider.

With the [Python package](install.md#macos-and-linux) you can do the same from the command line. The plan and price are examples.

```powershell
burnrate subscription add --tool-key claude-code --name "Claude Code" --amount-usd 20 --cadence monthly --start-date 2026-09-01
burnrate subscription list
```

When you connect to a sync server for the first time, your plans are copied to it. From then on the server's version counts.

## Price files

This part is for contributors. To add or correct a price, follow [Adding a price revision](../CONTRIBUTING.md#adding-a-price-revision).

Prices are YAML files in `pricing/`. Each row has a start date, and an end date that is not included. Each has a `source_url` on the provider's own site.

A price is `exact` or `derived`. An amount counts as exact only when the file is `exact` and the source is Codex, Claude Code, OpenAI Admin or Anthropic Admin. Everything else is derived. A price without an official page must be `exactness: derived` and `source_policy: owner-asserted`, with a `source_note` that explains it.

| File | Exactness | Used for |
| --- | --- | --- |
| `openai.yaml` | exact | Codex, OpenAI Admin |
| `anthropic.yaml` | exact | Claude Code, Anthropic Admin |
| `openai-auto-review.yaml`, `openai-daybreak.yaml` | derived, owner-asserted | Codex Auto-review, Daybreak Blue and Red |
| `copilot.yaml` | derived | GitHub Copilot CLI, when a call has no recorded charge |
| `deepseek.yaml` | derived | DeepSeek API |
| `google.yaml` | derived | Gemini models in Antigravity |
| `inception.yaml` | derived | Inception Mercury |
| `isoquant.yaml` | derived | Models hosted by Isoquant |
| `meta.yaml` | derived | Muse Code |
| `meta-wonder-full.yaml` | derived, owner-asserted | Muse Wonder Full 1.0, at the regular Wonder 1.0 price |
| `opencode-go.yaml` | derived | OpenCode Go and Go Plus |
| `opencode-zen.yaml` | derived | Models OpenCode records by a short name |
| `openrouter.yaml` | derived | OpenRouter, MiniMax Agent and Qoder |
| `openrouter-deepseek-estimate.yaml` | derived, owner-asserted | DeepSeek V4.1 Flash requests in September 2026 without a recorded charge |
| `xai.yaml` | derived | Grok Build |
| `xai-build.yaml` | derived, owner-asserted | Grok 4.6 Build turns from August 27 to September 21, 2026 without a recorded charge |
| `zai.yaml` | derived | Z.AI Coding Plan in OpenCode and ZCode |
| `cursor.yaml` | derived | Old backups only |

When a page gives only a date, the price starts at midnight UTC. Notes on single dates are in the YAML files.

To list recorded models that have no price, run this from the source code or the Python package. It only reads the database and never uses the network:

```powershell
python -m spend_app.pricing_audit --database "C:\path\to\BURNRATE\spend.db"
```
