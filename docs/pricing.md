# Prices, plans and API value

**API value** is what your recorded tokens would cost at the provider's public API prices. It is an estimate, not a bill. If you pay a monthly fee, you do not owe this amount.

- [What the signs mean](#what-the-signs-mean)
- [How the value is worked out](#methodology)
- [What the value leaves out](#what-the-value-leaves-out)
- [Prices that rest on an assumption](#prices-that-rest-on-an-assumption)
- [Live prices](#live-prices)
- [Plans and value](#plans-and-value)
- [Price files](#price-files), for contributors

## What the signs mean

| You see | Meaning |
| --- | --- |
| `$12.50` | What the tokens would cost at public API prices. |
| `$12.50+` | Some usage has no known price or is incomplete. The real value is higher. |
| **May be incomplete** beside the total | The same, or your other computers could not be read. Select it to see why. |
| `—` | Nothing in it has a price. This is not zero. |
| `$0` | The usage really costs nothing, for example with a free model. |

Some detailed views put `≈` before an amount that is worked out from a public price. The weekly picture you can copy uses `≥` instead of `+`.

A price is missing? [What to do](troubleshooting.md#a-price-shows-)

## Methodology

1. **Each request counts once.** The app reads tokens per model request, as the tool recorded them. OpenCode records them per step.
2. **Tokens are fresh input, cache reads, cache writes and output.** Reasoning tokens are part of the output and are not added twice.
3. **The price is the one that was valid when the request finished.** A later price change does not alter older usage.
4. **Long prompts and busy hours count.** Some providers charge more for the whole request above a prompt length, for example above 272,000 tokens at OpenAI. DeepSeek V4.1 Flash and V4 Pro cost twice as much from 01:00 to 04:00 and from 06:00 to 10:00 UTC, Monday to Friday. At DeepSeek itself, Chinese public holidays such as January 1, 2027 have no busy hours.
5. **A special speed or place counts when the record names it.** That is Fast mode and US-only processing in Claude Code, and the speed set for a conversation in Codex 0.144.0 (July 9, 2026) and later: Fast, Ultrafast or Flex. Codex [does not write down every speed](#what-the-value-leaves-out). The app multiplies the normal price as the provider's page says and lists the usage as its own model, for example **GPT-6.2 Sol Fast**.
6. **Cache reads and writes have their own prices.** Claude's 5-minute and 1-hour cache writes are priced separately. OpenAI cache writes cost 1.25 times fresh input.
7. **A charge from the provider wins.** The app uses it instead of its own calculation when the source has one: OpenRouter through Traycer, Grok Build, Copilot CLI and the OpenAI and Anthropic organization reports.
8. **A cost estimated by the tool itself is the last choice.** It is used only when there is no price for the model and the tokens are complete.
9. **Nothing is guessed.** When part of a request is unknown, its tokens are shown and its value is not. A model without a price is never counted as `$0`.

Qoder sometimes records credits and no tokens. The app values them at Qoder's list price of $20 for 1,500 credits.

**Today** starts at midnight in your time zone. When a missing price is added later, the usage it covers gets its value automatically.

### Usage and price changes

**What changed** in Spend splits a change in two. **Price changes** is what the usage of this period costs more or less than it would have at the price of the earlier period. It is only there when a provider's price began or ended between the two. **Usage** is the rest: more or less work, other or new models, longer prompts and busy hours. A correction to the price list changes both periods and is not a price change. An amount the provider reported, or a model you already used before its price was known, **cannot be split** and has its own line.

### What the value leaves out

The app does not know about these, so the value of such a request is off:

| Not included | What that does to the value |
| --- | --- |
| Fast speed in other tools, and in older history whose files are gone | Too low. Fast costs 2 to 6 times the Standard price that the app uses. |
| Fast speed that Codex does not write down: before version 0.144.0, in the first turn of a new conversation before version 0.163.0 (October 15, 2026), and when a tool sets the speed for a single turn | Too low, usually by half. Nothing in the file shows it, so there is no `≈`. |
| Flex that a tool asked for in Codex before version 0.156.0 (September 22, 2026) | Too low, by half. Codex left it out of the request, but its file says Flex. |
| Codex requests that asked for Fast and got Standard | Too high. OpenAI can move some Fast requests to Standard and bill them that way. Codex records only what it asked for, so these amounts have a `≈`. |
| A speed without a published price, such as Flex for GPT-6.3 Astra | The app uses the Standard price and marks it `≈`. |
| Batch and background discounts | Too high, by up to half. |
| Surcharges for data residency at OpenAI, FedRAMP and Private Inference | Too low, by 10% to 40%. |
| 12-hour cache writes at OpenAI | Too low. The app uses the 30-minute price, which is half. |
| Claude Opus 4.6 and Sonnet 4.x prompts above 200,000 tokens before March 13, 2026 | Too low. The app uses the normal price. |
| Fees for Gemini cache storage, Perplexity citations, search and other tools | Not counted. |

When the provider's own charge is used (rule 7), it already includes them.

### Prices that rest on an assumption

The official pages leave these open, so detailed views put `≈` before the amounts. Last checked on December 23, 2026.

- **Codex Auto-review:** OpenAI publishes no price for it. On July 30, 2026 it said that Auto-review moves from GPT-5.4 to GPT-5.6 Luna, so the app uses the price of those models. If OpenAI has changed the model since, the amount is wrong.
- **DeepSeek holidays:** DeepSeek says that Chinese public holidays have no busy hours, but gives no dates. The app uses the days off that China's government announced for 2026 and 2027. OpenCode Go and OpenRouter do not mention holidays, so there the busy hours stay.
- **Qwen3 Coder Flash, Qwen3.7 and Qwen Plus on OpenRouter:** Cached input costs 20% of the input price, or 10% when the tool set the cache itself. Records do not say which, so the app uses the 20% that OpenRouter lists. Cached input can be valued at up to twice its real price.
- **Perplexity Sonar Deep Research:** Reasoning costs $3 per million tokens and the answer $8. The app counts both as output at $8, so the value is too high.

## Live prices

The app comes with a price list and keeps it up to date. It asks for the current list shortly after it starts and then every 15 minutes. The request carries no usage data. **Refresh pricing** asks at once.

The list is made by a [GitHub workflow](../.github/workflows/prices.yml) in this repository. It is scheduled every 15 minutes, but GitHub runs it only a few times a day. A new price can take some hours to reach you.

The workflow reads the official price pages of Anthropic, OpenAI, Google, xAI, Z.AI, DeepSeek, OpenCode Go and OpenRouter. Other providers are only watched, and a person updates their prices.

| Change on a price page | What happens |
| --- | --- |
| A new model | It has a price from the moment the workflow first reads it. Earlier usage of it stays without one. |
| A changed price | It is used once two readings agree, from the time of the first. |
| A price more than 3 times higher or lower, or a page that looks wrong | A person checks it first. |
| A changed OpenRouter price | The last price must be at least 7 days old. A change of at least 2% must hold for 24 hours before the feed applies it or asks a person to review it. |
| A price the maintainers set by hand | It is never changed automatically. |

When [OpenRouter](https://openrouter.ai/docs/guides/overview/models) lists no separate cache read price, the app values cached input at the input price. If the listing explicitly says zero, cache reads are free.

The app ignores a list that is older than its own release, misses many models or does not come from official pages. It then keeps the last good one. The same happens when you are offline. **Diagnostics** shows when prices were last checked.

Versions up to 0.6.42 cannot read a price with several prompt lengths from this list. They show `—` for those models.

To use only the prices in the app, set `BURNRATE_NO_PRICE_FEED=1`. [How to set it](configuration.md#environment-variables) Your own `SPEND_PRICING_PATH` turns live prices off too. The sample data never uses them.

## Plans and value

**Plans** puts the API value beside what your plans cost over the same days.

The summary shows **API value** for usage during paid dates, **Period fees** for the selected span and **Monthly rate** for plans that are active today. A plan that ended inside the period can still contribute fees. Select the ended-plan amount to review that history. **Manage** opens the plan editor, **Renewals** opens the calendar and **Simulate** previews a pause without changing any plans.

`3.2× plan cost` means the usage would have cost 3.2 times the plan's price at API rates. It is not profit, and it is not money you saved. A `+` means some usage has no price, so the real number is higher.

- A plan's cost is spread evenly over the days of its month, quarter or year. Halfway through the month, half the fee is counted.
- **All computers** includes each computer's synced usage. A saved fee counts once across computers. The Plans period can differ from the Spend period. A single computer's report has no account-wide plan comparison.
- OpenCode and ZCode share one source. OpenCode Go is separate. Different profiles can have separate fees. Where the records cannot identify the paying subscription, Plans groups their usage by provider. Each event counts once on a covered day, even if two plans overlap.
- A period can include earlier prices and ended plans. The group total includes their fees and eligible usage. An earlier fee can appear even after the plan leaves the active list.
- Usage outside the dates of any plan is not compared with a plan.
- Reports from OpenAI Admin and Anthropic Admin are left out.
- OpenRouter and DeepSeek are prepaid. They have no monthly fee, so they are not compared.

### Add or change a plan

Open **Settings → Plans**. The heading tells you whether you are editing this computer or your sync server. **Nothing here changes a subscription or cancels billing at the vendor.** A pause preview is temporary.

1. Choose **Add plan**. A preset fills in editable fields. Check the price per month, quarter or year against your bill, choose the first active day and give separate accounts distinct names such as *Pro (Personal)* and *Pro (Work)*.
2. Check **Match usage from**. A saved provider takes priority. For older **Custom** entries, an unambiguous name such as *Antigravity Ultra 200* or *Muse Code* can link the report to usage. Settings shows the link without changing the stored entry. If the provider is wrong or unclear, use **History & corrections → Correct**. A missing subscription price is different from an unknown API price.
3. For a new tier, choose **Change name or price** and set the first day of the change. Earlier days keep both their name and price. For example, changing *Codex Pro 200* to *Codex Pro 500* from the 15th leaves the old entry through the 14th.
4. If the $500 term already exists with the wrong name, use **Correct** on that term. Leave its price and dates alone, fix the name, review the before and after amounts and confirm. The tracker never renames a tier just because its price changed.

### Clean up plans

**Review overlaps** shows entries with matching names, provider, price and billing interval on overlapping dates. **Imported** marks a plan transferred from another store. Both originals and transfers can be genuine. Nothing is merged automatically. Check the entry numbers, accounts and dates before selecting rows. For bulk changes, select up to 100 entries, preview the effect and confirm. If another computer changes an entry, reload the plans and review the selection again.

- **End tracking** keeps the cost through the inclusive last active day. Ending today moves the plan into **Ended plans** immediately. To reopen it, correct the last active day.
- **Exclude mistakes** is for entries that should never have counted, including duplicates already ended. It takes the entire entry out of totals for all dates. If only part of a term was wrong, correct its dates instead.
- **Excluded from totals** keeps the original terms. Select entries and choose **Restore to totals** to count them again.

For a synced account, use an updated desktop and sync server for bulk actions and dated name changes. A disconnected computer cannot change the server's plans. Older versions may show excluded plans as ended before their first day. Update before editing them to see their original dates and restore controls.

With the [Python package](install.md#linux) you can add and list plans from the command line. The plan and price are examples.

```powershell
burnrate subscription add --tool-key claude-code --name "Claude Code" --amount-usd 20 --cadence monthly --start-date 2026-09-01
burnrate subscription list
```

When you connect to a sync server for the first time, your plans are copied to it. From then on the server's version counts.

## Price files

This part is for contributors. To add or correct a price, follow [Adding a price revision](../CONTRIBUTING.md#adding-a-price-revision).

Prices are YAML files in `pricing/`. Each row has a start date, and an end date that is not included. Each has a `source_url` on the provider's own site.

A price is `exact` or `derived`. An amount counts as exact only when the file is `exact` and the source is Codex, Claude Code, OpenAI Admin or Anthropic Admin. Everything else is derived, and so is any speed other than Standard in Codex. A price without an official page must be `exactness: derived` and `source_policy: owner-asserted`, with a `source_note` that explains it.

| File | Exactness | Used for |
| --- | --- | --- |
| `openai.yaml` | exact | Codex, OpenAI Admin |
| `anthropic.yaml` | exact | Claude Code, Anthropic Admin |
| `openai-auto-review.yaml`, `openai-daybreak.yaml` | derived, owner-asserted | Codex Auto-review, Daybreak Blue and Red |
| `copilot.yaml` | derived | GitHub Copilot CLI, when a call has no recorded charge |
| `deepseek.yaml` | derived | DeepSeek API |
| `google.yaml` | derived | Gemini models in Antigravity |
| `inception.yaml` | derived | Inception Mercury, up to the end of its API on December 28, 2026. Usage until then keeps its value. |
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

When a page gives only a date, the price starts at midnight UTC. When a page changes without a date, the new price starts on the first day a copy of the page shows it, so usage from just before can be valued at the old one. Notes on single dates are in the YAML files.

To list recorded models that have no price, run this from the source code or the Python package. It only reads the database and never uses the network:

```powershell
python -m spend_app.pricing_audit --database "C:\path\to\BURNRATE\spend.db"
```
