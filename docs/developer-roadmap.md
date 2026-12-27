# myBurnRate developer roadmap

Started from v0.6.37 on 2026-12-23. Checked against v0.6.43 and built on 2026-12-24.

The previous five improvements shipped in 0.6.44 on 24 December 2026. The new work below is a local review candidate. Keep it out of public feature claims until release.

## Workload intelligence · local review

The [workload guide](workloads.md) describes the available controls and limits. The [architecture notes](architecture.md#workload-reports) describe the read path and the future Swarm contract.

| Phase | Implemented locally | Reliability check before release |
| --- | --- | --- |
| 1. Workload planning | Consumption ranges, measured headroom, per-window risk, safer configurations, presets, workload labels, isolated-run checks and calibration | Compare chronological holdouts and confirmed outcomes for each supported window. Check personalized predictions separately from the pooled forecasts that trained them. |
| 2. Agent efficiency | Provider, model and session comparisons, explicit child links and roles, local corrections, token patterns, cache savings and API value | Check label agreement against user-confirmed intent. Keep inferred patterns separate from task labels and test unknown roles and shared sessions. |
| 3. Heatmap | Four time scales, five usage filters, separate account-wide quota lanes and keyboard inspection | Check dense years, DST boundaries, gaps, reset transitions and partial totals. |
| 4. Weekly report | Closed-week comparisons, activity drivers, fees, utilization, recommendations and private share previews | Verify late uploads and account changes. Check both image formats and confirm identifiers stay out of the export. |
| 5. Subscription calendar | Estimated renewals, overlapping terms, reported resets, pace projections and exhausted readings | Check short months, early terminations, missing readings and changing reset dates. |

### Adaptive forecasting · local review

The planner now compares fresh and continuing sessions, separates coordinated workers from independent agents and checks demand across increasing plan sizes. Live projections use measured progress, comparable session starts and provider-specific meter evidence. Confirmed outcomes preserve the launch forecast. The desktop tests numerical forecasting methods chronologically and retains the historical fallback.

- [x] Add a reusable offline replay for launch and 5, 10 and 15 minute checkpoints. Check simulated headroom at 1, 2, 5, 10 and 20 percentage points.
- [x] Compare quota decisions across independent and coordinated plans. Keep user labels, pending plans and calibration local.
- [ ] Collect prospective isolated outcomes with authentic roles and planned durations. Review overestimates, high-side misses, unavailable forecasts and interval widths by model and window.
- [ ] Measure progress toward median token error below 25% at launch and 15% at ten minutes, coverage of 85–90%, fewer than 5% incorrect favorable verdicts and calculation within 100 ms after loading history. These are evaluation targets. Treat simulated headroom and actual exhaustion separately.

### Remaining review gates

- Local replay now checks historical session rates and measured quota changes with a chronological split. Keep confirmed workload outcomes separate from historical proxies. Validate additional accounts, missing-usage cases and actual exhaustion before making general reliability claims.
- Recheck first-load and repeat timings on large histories with mixed providers. Compare the grouped valuation with individual request pricing after every pricing-engine change. A service benchmark covers report generation only. Record time to interactive on the native desktop separately.
- The five dialogs passed synthetic layout checks in light and dark at 304, 320, 336, 364, 380, 480, 760 and 1,120 CSS pixels. The browser checks also cover contrast at 320 pixels, keyboard navigation, label editing and private sharing. Verify the native WebView2 window and multi-monitor DPI changes separately.
- Check a paired desktop and hub with authorized test accounts before shipping. Existing syncing is unchanged. Older hubs lack this report, and local annotations and presets stay on their originating computer.
- **Subscription optimizer is deferred.** Revisit it only after these five features are implemented and reliable. The existing plan-price comparison remains available.

## Why we stand out

A developer working across agents and computers can answer three questions in one place. What is my subscription worth at published API rates? Will I run out before reset? How much of this number can I trust?

## Product page copy for today

**Is your AI plan worth it? Will it last the week?**

Compare your subscription cost with what the same usage would cost at published API rates. See which limit is likely to run out first, right from a small floating desktop meter.

- **See what counts.** Estimates, partial totals and missing prices are clearly marked.
- **See the whole picture.** Combine usage from multiple computers through your own optional hub.
- **Keep your work private.** BURNRATE stores usage metadata without saving your prompts, code or responses.

*API-equivalent value is an estimate. Your provider determines your bill. Quota and forecast availability varies by source.*

Pair this copy with a synthetic Plans comparison and the corner pill showing a forecast. Link to [supported sources](providers.md), [pricing](pricing.md) and [privacy](privacy.md). Avoid claims of guaranteed savings, universal support or superior accuracy without comparative evidence.

## Previous release · 0.6.44

These improvements extend the [desktop features](native-app.md) and [hub](self-hosting.md).

### 1. Explain whether a total is complete

Today a subtotal reveals missing prices, and the coverage command helps diagnose collection gaps. A user still has to piece together whether pricing, collection or sync explains a low number.

- [x] Add a “What’s included?” view for the selected period and computers. Show priced and unpriced event counts, incomplete records, source freshness and pending sync separately.
- [x] Link each issue to the relevant existing action, such as refreshing pricing or checking a disconnected source.
- **Done when** a synthetic account with one unpriced model and one offline computer shows both issues. Fixing one clears only that issue. Never infer complete collection from 100% of recorded events being priced.

### 2. Show what drove a spike

Spend already breaks down usage. The next question is why this week looks different.

- [x] Compare equal elapsed periods and rank changes by project, tool and model. Separate increased usage from rate changes where the records allow it.
- [x] Show newly connected sources and delayed uploads separately. Keep unattributed usage visible.
- **Done when** a known increase reconciles to the displayed total, a delayed upload is assigned to its usage date, and a missing baseline never produces a misleading percentage.

### 3. Add project budgets and early warnings

Existing alerts cover provider limits. A developer also needs a warning when one project consumes more than intended.

- [x] Start with optional monthly API-equivalent targets per project. Show pace, projected month-end value and configurable warnings. Label these as usage targets, separate from cash expenses.
- [x] Reuse quiet hours and deduplicate alerts across sync and restarts.
- [ ] Left: budgets for real billed amounts, targets that follow you to another computer, and a way to change the quiet hours.
- **Done when** crossing a threshold triggers one warning, replaying events triggers none, and incomplete data cannot produce an “under budget” assurance.

### 4. Help users decide what to renew

Plans already compares accrued fees with API-equivalent usage. Extend it to answer “What if I changed plans?”

- [x] Let users enter an alternative monthly price and compare it against the same usage period. Show the break-even point and assumptions.
- [x] Flag shared subscriptions, partial periods, missing prices and unknown plan limits. Never assume the cheaper plan could handle the same workload.
- [ ] Left: how close you came to your limits over a month. The app keeps about 30 days of readings and does not use them for this yet.
- **Done when** shared usage counts once, changing a hypothetical fee leaves saved settings untouched, and uncertain coverage prevents a definitive recommendation.

### 5. Make provider support easier to evaluate

Several integrations are experimental, and some sources supply only usage or a balance.

- [x] Publish a searchable matrix for usage, pricing, quota, balances, supported platforms and stability. Setup, Settings, the README and the providers page use the same list.
- [ ] Left: show the list on the product page itself. It links to the providers page today.
- [ ] Left: prioritize integration work by documented user demand and missing capabilities. Add synthetic regression cases before changing experimental status.
- **Done when** a buyer can check their exact tool before installing, and a usage-only source never implies quota support.

## Previous release follow-up

1. Add **What’s included?** and **What changed** to the product page, with pictures of the sample data.
2. Watch which questions people still ask before choosing from the "Left" lines.
