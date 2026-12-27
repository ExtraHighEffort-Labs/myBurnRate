# Plan and review AI workloads

This local desktop preview uses saved usage, dated API prices, plan terms and measured allowance readings. It does no inference and sends no messages. You can use it without codeQomposer. Search with **Ctrl+K** or open a report from the main window.

## Will my workload fit?

Open **Overview → Plan a workload**. Pick the provider or tool and a model you used in the past 28 days. Choose Research, Implementation, Debugging, Review or Swarm. Set reasoning effort, parallel agents and minutes per agent. Select **Estimate workload**. Save a named preset to repeat it on this computer.

For example, two parallel agents running for 30 minutes represent one agent-hour. They finish in half an hour if they start together. The model assumes continuous activity and linear scaling. It cannot know how often agents will wait on tools, share context or retry.

Read the results in this order.

1. **Left now** comes from a fresh provider reading. A percentage is a share of the whole window. Using 8 percentage points with 20% left would leave 12%.
2. **Estimated use** comes from earlier observations. Each window stands on its own. A weekly limit and a rolling limit can both constrain the same work. Adding those percentages would count the workload twice.
3. **Risk** is high when the middle estimate reaches the remaining amount, possible when only the upper estimate reaches it, and lower when the range fits. Unknown windows prevent a favorable overall verdict. A measured empty allowance takes priority. These labels express scenarios, never probabilities.
4. **Try fewer agents** or a shorter run when a suggestion appears. The calculation leaves 10% of the remaining allowance as a buffer at the upper estimate. Re-estimate before acting. Other usage can change the result.

No quota verdict is available for a missing or stale meter, a window that resets during the run, or fewer than three comparable observations. A token estimate can still be available. Pay-as-you-go balances do not establish a subscription allowance. An unavailable hub cannot supply an account-wide answer.

### How estimates learn

The planner considers the 200 most active tool and model pairs in the preceding 28 days. A session needs at least two occupied five-minute intervals, complete token measurements and 15 minutes of inactivity. This is a proxy for a completed session. A resumed session can change the next estimate. The planner retains at most 60 recent samples per pair in a report. A reported effort narrows the token sample when at least three sessions match. Otherwise the estimate pools efforts and says so.

For a quota estimate the planner measures increases over 15–120 minutes within one known reset and source. It requires attributable activity from a single model. Sparse readings, corrections and model-specific pools with uncertain attribution can leave a gap. Other traffic on the same account can still distort the result. These are empirical rates, with no fixed multiplier for task type, reasoning effort or provider. The range drops the outer tenth on each side when enough samples exist. Actual usage can fall outside the observed range.

**Track this run** freezes the plan and readings. It never launches agents. After the work finishes, wait for a new reading, then select **Finish isolated run** only if the planned workload was the only consumer of that allowance. Otherwise discard it. The minimum interval is five minutes. The planner compares the observed change with the original forecast. It skips changed sources, resets, decreasing percentages and stale readings. Flat or exhausted readings cannot measure full demand. The two readings must be close to the actual start and finish for calibration. Scoring also requires elapsed time within 10% of the planned duration.

Three qualifying runs in 28 days with the same provider, model, workload, effort and parallelism replace the pooled quota rate for that window. Moderate confidence requires six matching runs, a limited spread and at least two thirds of three or more checked forecasts inside their ranges. Smaller or inconsistent samples stay low confidence. Historical checks train only on sessions that ended before the tested session started. The median absolute percentage error concerns token throughput. It does not measure billing accuracy.

## Compare agent efficiency

Open **Spend → Efficiency**. Compare the last 7, 14 or 28 complete local days with the preceding period. Choose tokens, cache reuse, API value per active hour or per session for the daily trend. Expand a provider, model, session or subagent to inspect its measurements.

- An agent row represents one recorded session. Short identifiers distinguish sessions across computers. Explicit Codex child links are available for newly read local records. Forks, overlapping activity and similar project names alone do not prove a child relationship. Older or synced rows can lack this information. Child totals are already in the overall total.
- Active hours count occupied five-minute intervals separately for each session. Two simultaneous agents contribute two intervals. Human work time and work quality cannot be inferred from this measure.
- Fresh input, cache reads, cache writes, output and unclassified tokens contribute to the total. Reasoning is shown within output. Cache reuse divides reads by all input, including writes. Estimated savings apply the event’s dated discount to cache reads.
- API value uses published prices at the time of each event. **≥** signals a subtotal. A dash means unavailable. Missing prices or sessions suppress averages that need them. Organization billing imports stay separate from session activity.

## Find peaks

Open **Spend → Heatmap**. Each cell represents an hour, day, week or month. The four views cover seven local dates, thirteen Monday-based weeks, 52 weeks and twelve months respectively. Select a cell or use the arrow keys, Home and End. Repeated clock hours share a cell. The current period is partial. Blank cells have no recorded measure.

Filter tokens and API value by provider, model, project, agent session and computer. **Quota** requires All computers and one specific provider window. It shows changes between comparable readings in percentage points, assigned to the later reading. Project or agent attribution would be speculative, so those filters are unavailable in quota mode. Quota history can be much shorter than usage history.

## Read and share a week

**Spend → Weekly report** summarizes the last complete Monday–Sunday in the report timezone. The desktop prepares it on the first eligible refresh after the week closes. Reopening can incorporate late uploads and corrections. Use the arrows for up to twelve earlier weeks.

API value, accrued subscription fees and provider-reported charges are separate. The charge subtotal excludes conflicting billing records and periods crossing a week boundary. Fees and account-wide utilization require All computers. A day with at least twice the preceding week’s median active-day tokens is highlighted if at least four usable baseline days exist. The leading tool shows where recorded activity occurred. A low observed peak or an unmatched subscription is a reason to check collection and shared use before drawing conclusions.

**Share** opens a preview. Choose a token, session or API-value headline, accent, landscape or square format, and whether to include cache reuse. The card includes daily token bars. It omits identifiers, tool and model names, projects, machine names, plan fees and charges. Only **Copy image** writes the picture to the clipboard. Nothing is posted.

## Check renewals and resets

Open **Plans → Renewals & resets**. Pick a date to see overlapping plans and the day’s events. The agenda lists the whole month. Navigate up to twelve months in either direction.

Monthly, quarterly and annual estimates assume a saved term starts a billing cycle. A short month uses its last day and a longer month returns to the original day. A price change may have a different effective date from the provider’s billing date. Confirm charges with the provider.

Only reported reset times are shown. Rolling windows do not repeat on an invented schedule. Forecasted exhaustion uses the existing recent pace estimate and must fall before reset. A historical 100% reading marks an observed exhaustion, without implying continuous downtime. Older readings may already have expired from local retention.

## Privacy and synchronization

The configured hub can aggregate the existing synced usage and quota records. The desktop labels local fallback. Presets, the pending run and the latest 60 confirmed outcomes stay in local preferences, separated by connection. Choose **Remove** for a preset, **Discard** for a pending run or **Clear calibration history** under checked runs. No prompts, responses, source code or provider credentials enter these reports. See [Privacy](privacy.md) and [Architecture](architecture.md).
