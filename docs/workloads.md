# Plan and review AI workloads

This desktop preview uses saved usage, dated API prices, plan terms and measured allowance readings. All forecasting runs locally. It requires no language model, external inference service or codeQomposer installation. Search with **Ctrl+K** or open a report from the main window.

## Will my workload fit?

Open **Overview → Plan a workload**. Pick the provider or tool and a model you used in the past 28 days. Choose Research, Implementation, Debugging, Review or Swarm. Set reasoning effort, parallel agents and minutes per agent. Select **Estimate workload**. Save a named preset to repeat it on this computer.

Choose the layout and starting context before saving a preset.

- **Independent** assumes the agents stay active for the full duration. Two agents working for 30 minutes each represent one active agent-hour.
- **Coordinator + workers** includes one full-time coordinator in the count. Enter the expected active share for each worker. Four agents for an hour with workers active half the time give 2.5 active agent-hours. The token estimate can use separate measured rates for explicitly linked parents and children. Three comparable confirmed runs with linked children can suggest a different worker share. The suggestion never changes a plan automatically. Choose **Swarm** for the workload type if appropriate. Overlap alone cannot establish a Swarm.
- **Automatic** considers continuation when the selected tool and model have one recently active session with usable history. With several possible sessions it uses the broader history. **Fresh session** blends the opening three active five-minute intervals with the overall rate because the first interval can be partial. **Continuing session** uses later activity from sessions with at least two more active intervals. Each stage needs at least five historical checks with lower mean absolute error and lower median percentage error than the pooled estimate. The typical cache reuse shown for a stage is a measurement from similar sessions. No context contents are read.

Read the results in this order.

1. **Left now** comes from a fresh provider reading. A percentage is a share of the whole window. Using 8 percentage points with 20% left would leave 12%.
2. **Estimated use** comes from earlier observations. Each window stands on its own. A weekly limit and a rolling limit can both constrain the same work. Adding those percentages would count the workload twice.
3. **Risk** is high when the middle estimate reaches the remaining amount and possible when only the upper estimate reaches it. A favorable verdict requires a range that fits, at least five comparable checks and at least 80% of those outcomes inside the range. If all historical changes are whole percentage points, the upper estimate must leave at least one point to spare. This is a caution threshold. It does not establish the probability of running out. Unknown windows prevent a favorable overall verdict. A measured empty allowance takes priority.
4. **Try fewer agents** or a shorter run when a suggestion appears. The calculation leaves 10% of the remaining allowance as a buffer at the upper estimate. Re-estimate before acting. Other usage can change the result.

No quota verdict is available for a missing or stale meter, a window that resets during the run, or fewer than three comparable observations. A token estimate can still be available. Pay-as-you-go balances do not establish a subscription allowance. An unavailable hub cannot supply an account-wide answer.

### How estimates learn

The planner considers the 200 most active tool and model pairs in the preceding 28 days. A session needs at least two occupied five-minute intervals, complete token measurements and 15 minutes of inactivity. This is a proxy for a completed session. A resumed session can change the next estimate. The planner retains at most 60 recent samples per pair in a report. A reported effort narrows the token sample when at least three sessions match. Otherwise the estimate pools efforts and says so.

The planner first looks for three eligible sessions of the chosen workload type. It tries to match the requested reasoning effort within that group. If either match is too small, it says which records were pooled. You can label past sessions in **Efficiency → Agent**. Historical checks use today's labels to replay earlier usage, so a correction can change their results. Only tracked runs compare against a forecast saved before work began.

For a quota estimate the planner measures increases over 15–120 minutes within one known reset and source. It requires attributable activity from a single model. Only an interval attributable to one session can take on that session's workload label. The planner needs intervals from three distinct matching sessions to narrow the quota history. Repeated polls of the same reading count once. Conflicting readings break a comparison. After a downward correction, the meter must regain its previous high before a new comparison starts. Readings capped at 100% cannot establish full demand. Sparse readings and model-specific pools with uncertain attribution can leave a gap. Other traffic on the same account can still distort the result.

The range uses conservative ranks near the 8th and 92nd percentiles and keeps the full observed range in small samples. Its middle estimate stays inside these bounds.

- For tokens, at least three comparable sessions must have finished in the past six hours. At least one must cover the planned active time per agent. When both conditions hold, the planner sets aside the highest and lowest recent rates and takes the geometric mean of the rest. With exactly three, that leaves the middle rate. Otherwise it uses the historical median. All eligible sessions still inform the range.
- For a meter with more than eight eligible intervals, the planner uses the nearest third by active agent time, keeping at least eight. It combines those observations into a demand curve. Increasing the amount of work cannot lower the pooled upper estimate just because the nearest examples changed. Where estimates for smaller calibrated plans conflict, a separate safety check protects the verdict. Suggested configurations are checked again before display.

**How reliable is this?** shows the history available for each window. The desktop compares a recency-weighted median, similar-duration sessions, median regression, small boosted regression trees and a weighted combination of predictions. A meter can also learn from fresh input, cache reads and writes, output and separately reported reasoning. Reasoning stays within output. Each model is fit for its own tool and model, with separate histories per allowance window and reading source. API prices are never used as a proxy for a quota.

The first ten usable samples allow the comparisons to start. The desktop picks a candidate using at least six earlier checks and tests it on the latest third. It reserves at least four later cases for tokens and ten for quotas, where coarse readings can make a few guesses look too good. It needs more than a 5% improvement in mean absolute error and no increase in median absolute error on the reserved cases. Otherwise the historical estimate stays in use. All candidates share the same empirical bounds. A short local validation can still miss a change in usage.

Historical checks use the recorded amount of active time and show how often outcomes landed inside the estimated range. They exclude late imports and readings first polled after the test began. Missing ingestion times disqualify a sample from training without removing its usage from reports. A planned run can still take longer, consume more or encounter other activity.

### Follow a run

**Track this run** freezes the plan, token range and available allowance readings. Start the agents separately. You can track tokens without a quota meter. While the desktop is visible it checks saved records about once a minute. **Refresh** checks immediately. The Overview button points back to the run, including after a restart. Editing a different plan does not change the tracked one.

After five minutes the planner projects remaining work from sessions that had similar starts. For plans up to an hour, it can compare token totals, the last five minutes of activity, event counts and cache reuse with at least eight earlier starts. The upper estimate allows for the recent pace to continue and checks similar sessions that kept working. Short sessions still count toward the middle estimate. A longer plan, continuing context or sparse history uses the launch estimate and measured pace. The live display separates recorded tokens, the original range and the current projection. Long inactivity pauses the projection. Token use alone never produces an allowance reading. A fresh meter change can update expected headroom and warn about exhaustion before the planned finish. The app does not pause or launch agents.

Wait for the records to arrive, then use **Finish isolated run** only if this workload was the sole consumer. Otherwise discard it. The minimum interval is five minutes and the maximum is seven days. The app cannot reliably distinguish unrelated work using the same tool and model. It checks for incomplete data, excess simultaneous sessions and other models sharing a meter. It skips changed sources, resets, decreasing percentages, conflicting readings, gaps over two hours and stale readings. Flat or exhausted readings cannot measure full demand. The two readings must be close to the actual start and finish for calibration. Scoring requires elapsed time within 10% of plan.

**Checked runs** compares recorded consumption with the original estimate. Up to three live updates are captured while the app is open, one in each five-minute period starting at minutes 5, 10 and 15. These snapshots stay in memory until confirmation and are lost on restart. The original estimate survives a restart. Token totals, active time, concurrency and cache observations are saved with the confirmed outcome. Tokens and quota are calibrated separately for the selected configuration, including layout, worker share and starting context.

Three distinct qualifying runs in 28 days with the same provider, model, workload, effort and parallelism replace the pooled quota rate for that window. Only runs forecast after calibration can validate the personalized estimate. Moderate confidence requires six matching runs, a limited spread and at least two thirds of three or more checked forecasts inside their ranges. A favorable verdict still requires five checks and 80% coverage. The token error is the median absolute percentage error. The quota error is the median absolute difference in percentage points of that window. Neither measures billing accuracy.

## Compare agent efficiency

Open **Spend → Efficiency**. Compare the last 7, 14 or 28 complete local days with the preceding period. Choose tokens, cache reuse, API value per active hour or per session for the daily trend. Expand a provider, model, session or subagent to inspect its measurements.

- An agent row represents one recorded session. Short identifiers distinguish sessions across computers. Explicit Codex child links are available for newly read local records. Forks, overlapping activity and similar project names alone do not prove a child relationship. Older or synced rows can lack this information. Child totals are already in the overall total.
- Active hours count occupied five-minute intervals separately for each session. Two simultaneous agents contribute two intervals. Human work time and work quality cannot be inferred from this measure.
- Fresh input, cache reads, cache writes, output and unclassified tokens contribute to the total. Reasoning is reported separately and never added again. An explicit warning identifies records where a provider reported more reasoning than output. Credit-only records cannot establish zero token use. Cache reuse divides reads by all input, including writes. Estimated savings apply the event’s dated discount to cache reads.
- Agent and subagent rankings page through 150 sessions at a time. **Show more** expands the current page. Multiple project associations stay visible as such.
- API value uses published prices at the time of each event. **≥** signals a subtotal. A dash means unavailable. Missing prices or sessions suppress averages that need them. Organization billing imports stay separate from session activity.

### Classify a past session

Choose **Agent** or **Subagent**, expand a row and check the project, time and token mix. The times are the starts of its first and last occupied five-minute intervals in this period. A session with one interval is brief. Otherwise the pattern highlights at least 80% cache reads, at least 50% output or at least 50% fresh input and writes. Other complete sessions show a mixed pattern. These percentages describe recorded tokens, independent of the task.

Newly read Codex sessions can supply an explicit review marker or a recognized child role. Select a workload type to correct that label or classify an older session. **Unclassified** lets you suppress a tool label. Choose the tool's default again to remove your correction. **Clear local labels** removes all your labels for this connection, including those on other pages. It keeps presets and confirmed runs.

If you label at least four sessions alike, the desktop can show a hint for similar unlabeled sessions. It requires the same tool, model, project and token pattern, with at least 80% agreement among your labels on the loaded agent and subagent pages. A child counts once. Brief, incomplete and mixed-project or mixed-model rows cannot be matched. Hints never apply themselves, train another prediction or suggest Swarm. Select a type to confirm it.

## Find peaks

Open **Spend → Heatmap**. Each cell represents an hour, day, week or month. The four views cover seven local dates, thirteen Monday-based weeks, 52 weeks and twelve months respectively. Select a cell or use the arrow keys, Home and End. Repeated clock hours share a cell. The current period is partial. Blank cells have no recorded measure.

Filter tokens and API value by provider, model, project, agent session and computer. Selecting a project narrows the available agents and models. Large project and agent lists have pages of 500.

**Quota** requires All computers and one specific provider window. It initially selects the window with the most cells showing measured increases. Each cell counts increases above the previous high for that reset in percentage points, assigned to the later reading. Recovering from a downward correction cannot count the same usage twice. A flat pair can establish a measured zero. Unknown readings, gaps over two hours, source changes and resets break the comparison. This conservative measure can undercount usage. Project and agent attribution are unavailable in this mode.

## Read and share a week

**Spend → Weekly report** summarizes the last complete Monday–Sunday in the report timezone. The desktop prepares it on the first eligible refresh after the week closes. Reopening can incorporate late uploads and corrections. Use the arrows for up to twelve earlier weeks.

**Largest changes** shows the provider and project with the biggest absolute token changes among those with complete counts in both weeks. These two views overlap. Records ingested or updated more than 24 hours after use are flagged and still count on their original activity dates. The time gap alone does not identify its cause.

API value, accrued subscription fees and provider-reported charges are separate. The charge subtotal excludes conflicting billing records and periods crossing a week boundary. Fees and account-wide utilization require All computers. A day with at least twice the preceding week’s median active-day tokens is highlighted if at least four usable baseline days exist. The leading tool shows where recorded activity occurred. A low observed peak or an unmatched subscription is a reason to check collection and shared use before drawing conclusions.

**Share** opens a preview. Choose a token, session or API-value headline, accent, landscape or square format, and whether to include cache reuse. The card includes daily token bars. It omits identifiers, tool and model names, projects, machine names, plan fees and charges. Only **Copy image** writes the picture to the clipboard. Nothing is posted.

## Check renewals and resets

Open **Plans → Renewals & resets**. Pick a date to see overlapping plans and the day’s events. The agenda lists the whole month. Navigate up to twelve months in either direction.

Monthly, quarterly and annual estimates assume a saved term starts a billing cycle. A short month uses its last day and a longer month returns to the original day. A price change may have a different effective date from the provider’s billing date. Confirm charges with the provider.

Upcoming reset times come from the latest reported windows. A past rollover requires a lower reading from the same source in the next window after the earlier deadline. Changing a rolling deadline alone creates no calendar event. Forecasted exhaustion uses the existing recent pace estimate and must fall before reset. A historical 100% reading marks an observed exhaustion, without implying continuous downtime. Older readings may already have expired from local retention.

## Privacy and synchronization

The configured hub can aggregate the existing synced usage and quota records. Tracking sends a numeric start-time filter to that same service. Plans, labels, model selection and saved outcomes stay on the desktop. Tracking requires the all-computers view and pauses when that view is unavailable. Local preferences hold presets, the pending run and up to 60 confirmed outcomes per connection. Choose **Remove** for a preset, **Discard** for a pending run or **Clear calibration history** under checked runs. No prompts, responses, source code or provider credentials enter these reports. See [Privacy](privacy.md) and [Architecture](architecture.md).
