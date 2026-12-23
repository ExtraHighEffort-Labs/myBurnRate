# Pricing, Plans & Value

myBurnRate never invents a dollar amount. Every figure is billed-exact, a published-rate equivalent (`≈`), operator-configured subscription proration, a labeled forecast, or unavailable (`—`). Runtime authority is the effective-dated YAML catalog under `pricing/`, evaluated by `PricingEngine` (`effective_to` is exclusive).

## Methodology

One rule produces every token count and API-equivalent dollar figure (HUD, hero total, burn rate, share card, analytics):

1. **Unit = one model request.** Claude Code and Codex record one request each; OpenCode a step; Grok Build per-call lines in `unified.jsonl` and completed turns in `updates.jsonl` (covered calls fold into the turn; incomplete turns keep their calls).
2. **Tokens = fresh input + cache reads + cache writes + output.** Reasoning counts once, inside output: Claude, Codex, Grok, Antigravity and Copilot CLI already include it; OpenCode Go, DeepSeek API and OpenRouter in OpenCode report it separately, so it is added. Cache reads and 1-hour cache writes are subsets, never added twice.
3. **Value = published API list price effective when the request ran,** with these modifiers: prompt-length tiers per request (OpenAI > 272K, xAI ≥ 200K, Meta Muse Ember > 200K, Claude Haiku 5.5 > 100K, and every tier OpenRouter lists, such as Qwen3.7 Flash at 32K and 256K), 5-minute vs. 1-hour cache-write rates, and weekday UTC peak hours (DeepSeek V4.1 Flash and V4 Pro: 01:00–04:00 and 06:00–10:00 UTC, Mon–Fri). The tier a request reaches prices the whole request. [Some modifiers are not applied](#what-the-value-leaves-out).
4. **An authoritative provider charge wins over the card:** OpenRouter's billed cost via Traycer, OpenAI/Anthropic admin cost reports, Grok Build's `costUsdTicks` (1 USD = `10^10` ticks, summed per call before turn aggregation), and GitHub Copilot CLI's embedded `copilotUsage.totalNanoAiu` (1 USD = `10^11` nano-AIU). Qoder credit-only proxied calls (`qmodel_latest` → Qwen4 Max, `mmodel_latest` → MiniMax M4, `xmodel` → MiMo-V2.6-Pro) have zero token counts and value `original_credits` at Qoder's published credit-pack list rate (`$20 / 1,500 credits = $0.013333.../credit`) as a derived (`≈`) list-value equivalent while keeping `billable` / discounted `credits` distinct from list value.
5. **A tool's own estimate never outranks a card.** OpenCode's per-step `cost` omits peak hours and is used only when no card exists and token telemetry is complete.
6. **Missing components are never zero.** Incomplete observations keep measured tokens while value stays unavailable (an unknown cache split is never billed as fresh input). If other events in the window have reliable values the subtotal is a known floor (`≥`); if none do it is `—`. A genuine measured zero stays `$0`.
7. **Revaluation and boundaries.** Adding a dated card revalues earlier unpriced events automatically. A request belongs to its completion instant; "Today" starts at local midnight (`SPEND_TIMEZONE`); rolling windows use elapsed UTC seconds.

## Exact, derived, unpriced & `$0`

Invoice-exact spend (`usage_events.is_exact = 1`) needs **both** a `source` in `codex_local`, `openai_admin`, `claude_local`, `anthropic_admin` **and** a matching card with `exactness: exact`. Everything else priced from a card is **derived** (`≈`, a published-rate equivalent, not a bill). Owner-asserted cards (for example Codex preview IDs with no official price page) must set `exactness: derived`, `source_policy: owner-asserted` and a `source_note`.

| State | Display |
| --- | --- |
| Priced + exact source + exact card | Plain currency |
| Priced + derived card | `≈` published-rate equivalent |
| Mixed priced + unpriced/incomplete | Known subtotal (`≥`) with unpriced models named |
| Unpriced model / expired promo | Stored in `unpriced_usage_events`; `—`, never `$0` |
| Measured zero (priced model, 0 tokens, or a real `$0` card) | `$0` |

### What the value leaves out

These change what some requests cost. The app does not apply them yet, so the value of such a request is wrong even when its card is exact:

| Not applied | Effect on those requests |
| --- | --- |
| Fast and Ultrafast speed (Codex, OpenAI API, Claude Fast mode) | Valued at the Standard price. Fast costs 2× to 2.5× as much, Ultrafast 3× to 6× |
| Batch, Flex and background discounts | Valued too high, by up to half |
| Data residency, US-only inference, FedRAMP and Private Inference surcharges | Valued without the surcharge, which is 10% to 40% |
| 12-hour OpenAI cache writes | Valued at the 30-minute rate, half of the real one |
| Claude Opus 4.6 and Sonnet 4.x prompts above 200K tokens before March 13, 2026 | Valued at the normal price |
| Gemini context-cache storage per hour, search grounding and other per-call tool fees | Not included |

A provider charge that the tool records (rule 4) already includes them.

Read-only audit of recorded model IDs and rate coverage (never migrates, never calls the network, never fills in a price):

```powershell
python -m spend_app.pricing_audit --database "C:\path\to\spend.db"
```

## What each field & cache metric means

| Field | Includes | Excludes |
| --- | --- | --- |
| **Billed-exact / published-rate value** | YAML-priced or provider-billed usage | Subscription fees, forecasts |
| **Today / burn rate / usage value** | Exact + published-rate usage | Subscription proration |
| **Effective cost / 1M tokens** | Token classes with reliable pricing | Unpriced tokens, subscriptions |
| **Cache hit rate** | `cache_read_input / total_input` | Incomplete telemetry (`—`, never estimated) |
| **Cache savings** | Per-event no-cache counterfactual minus actual cached-input cost | Blended averages; `—` if any cached event is unpriced or incomplete |
| **Forecast** | Labeled projection from paced usage | Complete projection when pricing is incomplete (becomes a known-spend floor) |

Anthropic 5-minute and 1-hour cache writes use separate rates when reported. OpenAI cache writes follow the 1.25× uncached-input convention. A provider with no billed cache-write class stores `0` ("not billed", not "unknown").

## Packaged price cards

Each file under `pricing/` declares `provider`, `exactness` and effective-dated rows with an HTTPS `source_url` on an official provider host (aggregators and Requesty are never rate authorities). Read each file's `source_url` for current numbers.

| File | Exactness | Coverage |
| --- | --- | --- |
| `openai.yaml` | exact | Codex Desktop, OpenAI Admin |
| `anthropic.yaml` | exact | Claude Code, Anthropic Admin |
| `openai-auto-review.yaml`, `openai-daybreak.yaml` | derived *(owner-asserted)* | Codex Auto-review at GPT-5.4's rate through July 29, 2026 and at GPT-5.6 Luna's from July 30, when [OpenAI moved it](https://community.openai.com/t/announcing-a-major-price-drop-for-5-6-terra-and-luna-and-fast-mode-for-5-6-sol/1388484); Daybreak Blue and Red at the models they point to |
| `copilot.yaml` | derived | GitHub Copilot CLI metered rates (e.g. `copilot:mai-code-2-flash`); embedded `totalNanoAiu` takes precedence |
| `deepseek.yaml` | derived | DeepSeek API (weekday UTC `peak_hours_utc` 2× on V4.1 Flash / V4 Pro) |
| `google.yaml` | derived | Antigravity IDE & T3 ACP Gemini equivalents, including [Gemini Helium](https://ai.google.dev/gemini-api/docs/pricing#gemini-helium) (`gemini-4-helium` in Antigravity) from December 18, 2026 |
| `inception.yaml` | derived | Inception Mercury |
| `meta.yaml` | derived | Muse Code (`dev.meta.ai`, Ember 1.0 > 200K tier & Ember 1.1 flat list rate) |
| `meta-wonder-full.yaml` | derived *(owner-asserted)* | Subscription-only Muse Wonder Full 1.0 estimated at regular Wonder 1.0 rates |
| `isoquant.yaml` | derived | Isoquant-hosted DeepSeek and GLM models |
| `opencode-zen.yaml` | derived | OpenCode's own list price for models it records by short name, such as `opencode:kimi-k3` |
| `opencode-go.yaml` | derived | OpenCode Go & Go Plus, including DeepSeek peak hours and the October 23, 2026 [Kimi K3 cache write](https://github.com/anomalyco/opencode/commit/0749dec67568a5a4dcc8ce42b2db5da8fe4ce6fa) and [Kimi K3.1 Pro launch rates](https://github.com/anomalyco/opencode/commit/755bbc743a497526262461852b52b0c7995e27d1) |
| `openrouter.yaml` | derived | OpenRouter, MiniMax Agent, and Qoder model list rates (`qwen4-35b-a3b`, `minimax-m4`, etc.). OpenRouter lists the cheapest host of a model at that moment, so these rates apply to usage that went through OpenRouter. Its short names belong to the model's own provider when that provider has a card |
| `openrouter-deepseek-estimate.yaml` | derived *(owner-asserted)* | September 2026 DeepSeek V4.1 Flash requests without a routed charge, using DeepSeek's direct rates from launch |
| `xai.yaml` | derived | SuperGrok / Grok Build at xAI API rates |
| `xai-build.yaml` | derived *(owner-asserted)* | Grok 4.6 Build turns missing a charge from August 27 through September 21, 2026, at the observed base rate |
| `zai.yaml` | derived | OpenCode / ZCode Z.AI Coding Plan (credits ≠ invoice USD) |
| `cursor.yaml` | derived | Legacy backup compatibility only |

The [OpenAI changelog](https://developers.openai.com/api/docs/changelog) dates GPT-5.6's launch to July 9, 2026, the Terra and Luna cuts to July 30, and the Sol promotion to August 21. Sol's promotion ran "until November 30, 2026"; OpenAI's page still listed it on December 1 at 09:34 UTC, so the catalog ends it at midnight in San Francisco (08:00 UTC). When a source gives only a date, the catalog uses midnight UTC.

Cards of older models start on their launch day when an archived price page confirms the rate, so Codex and Claude Code history from before you installed the app has a value. Links to the archived pages are in the YAML files. A rate requires complete token data and a matching model ID. A session's last model alone cannot establish the model used by an earlier request.

To add a price revision, follow [CONTRIBUTING.md](../CONTRIBUTING.md#adding-a-price-revision).

## Live prices

Packaged cards are the starting point. Every 15 minutes a GitHub Action ([prices.yml](../.github/workflows/prices.yml)) reads the official price pages of Anthropic, OpenAI, Google, xAI, Z.AI, DeepSeek, OpenCode Go and OpenRouter and publishes the current cards as one file on this repository's `price-feed` branch. The app asks for that file every 15 minutes and prices with it, including usage that was waiting for a rate. Models without a page the feed can read reliably (Meta, Inception, Isoquant, Copilot, OpenCode Zen) are watched for changes and reported for review.

| Change on an official page | What the feed does |
| --- | --- |
| New model | Priced from the moment the feed first reads it, never back-dated |
| New price | Applied after two readings in a row agree, from the time of the first |
| Price up or down more than 3×, free, or cached input above fresh input | Not applied; listed in a GitHub issue for review |
| Several prompt-length tiers | Each tier is read with its own rates. A condition the reader does not know is left to a person |
| A model that bills only its input or only its output | Listed for review once; a card decides it |
| OpenRouter price | Applied when it moves at least 2%, stays the same for 24 hours and the previous change is at least 7 days old |
| Owner-asserted card, or a card with `automatic: false` | Never changed |

The app checks the file by the same rules as a packaged card: official source hosts only, no overlapping dates, finite prices. It ignores a file built for an older release or missing more than 10% of the cards it shipped with. Versions up to 0.6.42 cannot read several tiers, so the feed leaves those models unpriced (`—`) there instead of charging long prompts at the short rate. If a check fails or the computer is offline, the last good cards stay in force. Diagnostics shows when prices were last checked, and **Refresh pricing** checks at once.

Set `BURNRATE_NO_PRICE_FEED=1` to use only the packaged cards. A custom `SPEND_PRICING_PATH` also turns the feed off, and `--demo` never uses it. Hosted Cloud prices with its packaged cards.

## Configured subscriptions

A fresh `burnrate init` seeds no subscriptions. Manage plans in **Settings → Plans** (or **Manage** on the Plans card), or by CLI:

```powershell
burnrate subscription add --tool-key claude-code --name "Claude Code" --amount-usd 20 --cadence monthly --start-date 2026-09-01
burnrate subscription list
burnrate subscription apply --json '{"action": ...}'
```

- **Terms.** Each plan has an ID, version and nonoverlapping effective-dated terms. `start_date` and `end_date` (last active day) are both **inclusive**: a term starting Sep 15 closes its predecessor on Sep 14, and ending a plan today moves it to **Ended plans** while keeping charges through today.
- **Change price vs. Correct.** **Change price** is a real price change going forward and preserves earlier terms. **Correct** fixes a historical typo after a server-generated before/after preview with the affected-day count. Deletion is intentionally unavailable, and stale edits get a conflict until reloaded. **Correct** on an ended plan shows its last active day: keep it and the plan stays ended; empty it to reopen the plan (over the API, confirm with the `preview_token` of the preview's `reopen` entry).
- **Not a cancellation.** Ending a plan here never cancels the vendor subscription. Pay-as-you-go balances (OpenRouter, DeepSeek) set `is_payg=1` and never get an invented cap.
- **Hub adoption.** Signing in to a hub imports each dated local plan once so the hub owns shared plan history; later sign-ins keep hub edits and refresh linked local copies.

## Plans and value

Plans & Value (`/api/subscriptions/value`, the desktop Plans tab) puts **calendar-prorated plan cost** beside **API-equivalent reference usage** over the same half-open UTC interval `[start_utc, end_utc)` in `SPEND_TIMEZONE`: `this_month` is local month start through `asOf` (never mixed with a full-month fee); `last_month` is the full previous local month.

**Proration and grouping**

- Exact `Decimal` proration: each local day contributes `daily_rate × (overlap_seconds / day_duration_seconds)` using the day's real length (23, 24 or 25 hours across DST). Daily rates divide by the actual days in the month, quarter or year (365/366).
- Plans sharing inseparable telemetry form **one group**: **OpenCode and ZCode** share tool key `opencode`; legacy `cursor` plans group into `grok`. Group cost sums its accruals; each eligible event is matched to the **union** of active intervals and counted **once**. Usage outside any plan is **Unassigned / no configured plan**.
- Excluded from the reference-value numerator: admin/invoice streams (`openai_admin`, `anthropic_admin`, `provider_cost_buckets`), plan fees, and unpriced or incomplete events.

**Reference-value multiple** = reference value ÷ positive configured accrued group cost, over the same interval. It is **not** ROI, cash saved, profit or a downgrade recommendation.

| Condition | Display |
| --- | --- |
| Complete positive value ÷ complete positive cost | Exact ratio (`30.00×`) |
| Partial positive value ÷ complete positive cost | Lower bound (`≥ 30.00×`) |
| Zero/missing cost, no priced usage, or incompatible scope | Unavailable with reason; never `∞` or `0×` |

**Pricing coverage vs. collection evidence** are never collapsed. *Coverage*: how much of the recorded usage could be valued (complete, partial with named unpriced models, unavailable). *Evidence*: whether source health suggests history was actively captured (fresh, stale, partial, disabled, failing). Unrelated source failures never taint another group, and **Last month** health is a current snapshot, not proof of past completeness. Each group's **"Why this number?"** lists period bounds, contributing plans and accrual math, included tools, unpriced gaps, source freshness and the formula.
