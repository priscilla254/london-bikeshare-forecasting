# Decisions

Design decisions and the reasoning behind them. The first section was fixed before any code was written. The second records choices made while building the ingestion pipeline. Open questions are marked `TODO`.

## Modelling and experiment decisions

### Unit of analysis: areas, not docks
**Decision:** forecast for about 20 to 40 areas, each a group of nearby stations formed by a lat/lon grid or by clustering.
**Why:** single stations are noisy and have small counts, and an operator rebalances by neighbourhood, not by dock.
**Trade-off:** area totals can hide a single empty station. Dock-level forecasting is a stretch goal.

### Areas: k-means with 30 areas (provisional, 9 Dec 2026)
**Decision:** group stations with k-means on their location into `AREA_N_CLUSTERS = 30` areas, with a fixed random seed. The station→area map is computed once and saved, so an area means the same stations in every backtest fold. New stations join the nearest existing area.
**Implementation:** `python -m bikeshare.areas --data-dir data` fitted the map on the 9 Dec 14:31 UTC snapshot: 795 stations in 30 areas of 13–44 stations each. Areas are numbered west to east (0 = Hammersmith, 29 = Cubitt Town) and named after their most common neighbourhood. The map is saved to `reference/station_areas.csv` on `main`, not the data branch, so it is versioned with the code that uses it. Re-running the command refuses to overwrite it without `--force`.
**Evidence** (first ~23 hours of 15-minute data, from `scripts/explore.py`). The network covers about 11 × 17 km, and the median distance to the nearest station is 216 m.

| Method | Areas | Stations per area | Docks per area |
|---|---|---|---|
| 2 km grid | 43 | 1 – 57 | 18 – 1,519 |
| 2.5 km grid | 29 | 1 – 84 | 26 – 2,174 |
| k-means, k=20 | 20 | 19 – 59 | 520 – 1,739 |
| **k-means, k=30** | **30** | **13 – 44** | **365 – 1,217** |
| k-means, k=40 | 40 | 8 – 32 | 193 – 941 |

**Why:** a grid ignores where stations are. Some cells hold a single station, while busy central cells hold 50 times more. k-means follows the real layout and keeps areas of similar size. k=30 sits in the middle of the agreed 20–40 range: every area has at least 13 stations, so the area-level shares are not dominated by one or two docks.
**Trade-off:** k-means borders are less intuitive than grid squares, and the result depends on the seed. Fixing the seed and saving the map handles the second point.
**Re-checked 23 Dec 2026 (16 days of data): kept.** Refitting gives areas of 17–39 stations, and a grid still leaves cells holding a single station, so there's no reason to refit. 6 stations missing from the map are existing stations that were closed on 9 Dec; they joined the nearest area as designed.

### Forecast target and horizon
**Decision:** the probability that an area is empty or full **1 hour ahead** (or the bikes available). 3 hours ahead is a second horizon if time allows.
**Why:** one hour is roughly how long a rebalancing van or a rider incentive needs to act.

### "Empty" and "full" thresholds: 30%, with a sensitivity check (provisional, 9 Dec 2026)
**Decision:** an area is **empty** when at least 30% of its working stations have 0 bikes, and **full** when at least 30% have 0 free docks (`AREA_EMPTY_SHARE`, `AREA_FULL_SHARE`). Results are also reported at 20%, 30% and 40% (`AREA_THRESHOLD_SENSITIVITY`), so they visibly don't depend on one convenient cut-off.
**Evidence** (same first ~23 hours, k=30):

| Rule | True in this share of area-snapshots | Areas that ever hit it |
|---|---|---|
| ≥ 20% of stations empty | 15.2% | 22 / 30 |
| ≥ 30% of stations empty | 5.4% | 14 / 30 |
| ≥ 40% of stations empty | 2.8% | 3 / 30 |
| ≥ 20% of stations full | 7.4% | 11 / 30 |
| ≥ 30% of stations full | 2.2% | 6 / 30 |
| ≥ 40% of stations full | 0.1% | 2 / 30 |

**Why 30%:** the threshold controls how rare the event is.
- **20%** is too low: it's true 15% of the time, and in a 13-station area 3 empty docks trigger it. That's everyday noise, not a shortage worth a van.
- **40%** is too high: only 3 areas ever reach it, which is too few to learn from or evaluate on.
- **30%** is uncommon but still happens across many areas. It means about a third of an area is unusable, so a rider would likely have to walk to the next area.

**Implementation** (`targets.py`, step 3):
- A station counts only when it is **in service**: installed, not locked, at least one usable dock (bikes + free docks > 0) and a known bike count. If we can't tell whether a station is empty, it is left out rather than guessed. An area with nothing in service has an unknown state.
- "At least 30%" is compared with a tiny tolerance, so 3 of 10 stations counts even when floating point gives 0.29999….
- The target is the state at the snapshot **nearest to t + 60 minutes, within 10 minutes**. Real runs land a minute or so off the quarter-hour, so an exact match would almost never exist. If there's no snapshot close enough (after an outage), the target is missing and the row can't be used for training or scoring. On the first ~26 hours, 93% of rows had a target, and the rest were the final hour and the hours around the 8 Dec outage.
- On the same data: areas are empty in 5.3% and full in 2.1% of area-snapshots, and the state is the same an hour later in 96.9% (empty) and 98.0% (full) of rows.

**Trade-off:** the value is a judgement from one December weekday. Weekends and warmer weather will shift these rates, and quiet residential areas may never reach any fixed threshold.
**Re-checked 23 Dec 2026 (16 days of data): kept at 30%.**
- Over all days the rate fell to 2.6% (empty) and 1.3% (full), because weekends and the Christmas season are quiet. On normal working days (Mon–Thu, 9–17 Dec) it was 4.0–6.6% (empty), close to the 5–10% aim. 21 areas were ever empty and 13 ever full, a wider spread than the first day suggested.
- The cost is a thin set of events to learn from. Counted from 9 Dec, an area switched into "empty" within the hour 292 times at 30%, against 720 at 20%. For "full" it was 179 against 448.
- Fallback: if the models clearly can't learn from the 30% events, move to 20–25%. The planned 20/30/40% sensitivity check will show this.

### Baselines
**Decision:** persistence ("same as now") and same-hour-last-week. A model only counts if it beats both.
**Why:** bike availability is very persistent over an hour, so a model that can't beat "nothing changes" adds no value.
**Implementation** (`forecast/baselines.py`, 9 Dec 2026):
- Both return a probability per row of the feature table, for "empty" or "full", so they are scored exactly like the models.
- They predict exactly 0 or 1. Log loss punishes a confident miss without limit, so the backtest will clip probabilities before scoring.
- **Same hour last week means t + 1 h − 7 days, not t − 7 days.** We predict the state at t + 1 h, so the matching moment last week is an hour after t − 7 d. A first draft used t − 7 d and was an hour off. The feature `last_week_<state>_1h_ahead` is the target of the row 7 days earlier: observed at t − 7 d + 1 h, long before t, so not a leak.
- Where a baseline has no input (a gap, or less than a week of history) its prediction is missing. Every method must be scored on the same rows, so no method can look better by skipping hard cases. This means scoring can't start until there is a week of history.

### Also evaluate on state changes (9 Dec 2026)
**What we saw:** with the 30% rule, an area is in the same state 1 hour later about **97%** of the time for empty and **98%** for full. "Switches on within the hour" happens in only 1–1.5% of area-snapshots.
**Decision:** besides overall metrics, the backtest reports metrics on the rows where the state changes within the hour. The key question is whether the model catches areas *about to* run out, and how much warning it gives.
**Update (23 Dec 2026):** over 16 days, the state is the same an hour later 98.6% (empty) and 99.1% (full) of the time, because quiet weekends and holidays barely change. Scoring the change rows matters even more.
**Why:** overall accuracy would let persistence win almost by default, even though it can never warn about a new shortage. Warning about new shortages is what an operator needs.

### Cleaning rules found while exploring (9 Dec 2026)
- **Broken docks are normal.** At about 84% of stations, bikes plus free docks is less than `n_docks`; about 8–9% of all docks are unusable at any time. Use bikes + free docks as an area's working capacity, and "full" means 0 free docks, not bikes = `n_docks`.
- **Closed stations still say `installed=true`.** Three stations reported 0 or 1 docks for a while (Maida Vale, Regency Street, Lancaster Drive). A station with 0 docks is out of service and is excluded, not counted as empty.
- **Duplicate snapshots happen.** GitHub's backup run fired at 01:16 on 9 Dec, 30 seconds after the 01:15 timer run. Feature code resamples to the 15-minute grid, so the duplicate collapses into one point.
- **Past weather gets revised.** 38% of past hours changed between fetches (by up to 1 °C), which confirms that features must use the weather known at prediction time (see "Weather: one point, every fetch kept").

### Report working days, weekends and holidays separately (23 Dec 2026)
**What we saw:** shortages are almost entirely a working-day, commuter effect. Over 7–23 Dec, areas were empty 4.4% of the time on working days, 0.2% at weekends and 0.3% in the holiday period (21–23 Dec so far). 583 of the 622 rows where an area's "empty" state changed within the hour were on working days. From Friday 18 Dec, shortages almost vanished.
**Decision:** each feature row gets a `period`: "working_day", "weekend" or "holiday" (a bank holiday, or a date in `config.HOLIDAY_SEASONS`, currently 21 Dec 2026 – 3 Jan 2027). The backtest reports every metric for each period separately, as well as overall. `is_holiday_season` is also available to the models as a feature.
**Why:** on quiet days almost nothing changes, so every method looks excellent. Pooling them with working days would hide how well a model does when shortages actually happen.
**Season dates (revised 23 Dec 2026):** the season runs from **Mon 21 Dec 2026 to Sun 3 Jan 2027**, the London school break from the Monday to the Sunday before term restarts. A first version started it on Fri 18 Dec, the first quiet day in our data. That was earlier than every convention checked, and the history doesn't support it:
- **Conventions:**
  - TfL's festive operations run 24 Dec – 3 Jan.
  - London schools break up after Fri 18 Dec, are off Mon 21 Dec – Fri 1 Jan (some to 3 Jan), and return around Mon 4 Jan.
  - DfT traffic statistics exclude all school and public holidays.
  - Prophet-style models flag only the days around 25 Dec. A Capital Bikeshare project found that too narrow, because the quiet days around Christmas caused most of its errors.
- **TfL daily hires, 2011–2025 (excluding 2020–21)**, weekdays compared with mid-Nov to early-Dec:
  - 11–18 Dec: 85–89% of normal.
  - 19–22 Dec: 71–78%.
  - 23 Dec – 1 Jan: 32–48%.
  - Back to 85–95% from about 7 Jan.

  In 2015/16, which had the same calendar as 2026/27 (Christmas on a Friday, 4 Jan a Monday), Fri 18 Dec was 101% of normal and the dip began Mon 21 Dec. Activity was back to 83–97% on Mon 4 and Tue 5 Jan.
- **Our 18 Dec:** bike activity was 84% of the previous Friday, much like rainy Wed 16 Dec (81%). It was rainy (2.1 mm), a Friday, the last school day and a typical office-party day. It is treated as a quiet working day, not a holiday.
- **The weekend before (19–20 Dec)** is left as an ordinary weekend: Sat 19 Dec 2015 was 129% of a normal Saturday (Christmas shopping). Weekends inside the break (26–27 Dec, 2–3 Jan) count as holiday.

**Trade-off:** hire counts measure trips, not shortages, and the same-calendar evidence is one year. The end date is the least certain part.
**TODO:** confirm the end of the holiday season from data once normal weeks resume in January. Most of the evidence comes from 2 normal working weeks (9–17 Dec), so backtest results firm up as January weeks arrive.

### Validation: walk-forward only
**Decision:** walk-forward (rolling-origin) backtesting. Never random train/test splits.
**Why:** a random split puts future snapshots in the training data, which leaks information and makes results look better than they would be live.

### Models: simple first
**Decision:** a regularised linear/logistic model first, then LightGBM.
**Why:** the simple model is easy to explain and gives a second reference point. LightGBM has to justify its extra complexity against it.
**Logistic regression implementation** (`forecast/model.py`, 23 Dec 2026). One model per target ("empty", "full"), built as a scikit-learn pipeline that is fitted on training rows only:
- **Inputs:** 28 numeric features (state now, 15-minute and 1-hour lags, the bike-change demand proxy, 1-day and 1-week lags, the last-week-at-t+1h input, hour as sin/cos, weather now and next hour), 5 yes/no flags, and area and weekday as one-hot columns, so each area gets its own baseline risk. A guard refuses any `target_*` or `*_changes` column as an input.
- **Missing values:** filled with the training median, plus a "was missing" indicator, so the model can tell "unknown" from "typical". A feature with no values at all in training (the 1-week lags in the first week) is kept as a constant instead of being dropped, so the set of inputs never changes between folds.
- **Scaling:** standardised, so the L2 penalty treats every feature equally and the weights are comparable. `coefficients()` lists them with odds ratios, to explain the model.
- **Regularisation:** L2 with `C = 1.0` (`config.MODEL_LOGISTIC_C`), to be tuned only on training folds.
- **No class re-weighting:** re-weighting the rare class would inflate the probabilities, and the operator needs honest ones ("30% means 30%"). Rarity is handled in how we score, not in training.

**Known risk with little data:** with only a handful of working days, each day's weather acts almost like a label for that day, and the 1-week lags only exist for the later training days. Either can pick up accidental correlations. More weeks of data, the walk-forward backtest, and tuning `C` are the checks against this.

### Experiment: simulated incentive with a switchback design
**Decision:** simulate a credit that rewards riders for returning bikes to low-stock areas.
- **Primary metric:** share of area-hours with no bikes.
- **Included:** power and sample size with clustering; effect size with a confidence interval; CUPED; A/A tests; a peeking demo; a **switchback** design.
**Why switchback:** bikes move between areas, so treating one area changes its neighbours (interference). Switching the treatment on and off over time for the whole city avoids this.
**Important:** the experiment is **simulated**. We inject the treatment effect ourselves, so the experiment tests whether the *method* recovers a known effect, not whether a real incentive would work.

### Storage: daily-partitioned Parquet plus DuckDB
**Decision:** Parquet files partitioned by date, queried through DuckDB.
**Why:** free, file-based, no server to run, fast analytical queries, and the files can be committed to git.

## Ingestion decisions

### Demand is a proxy
The TfL feed is an availability snapshot, not trip data. "Demand" will be approximated by the net change in bikes per area per interval. That change mixes rentals, returns and operator rebalancing, which cannot be separated.

### Idempotent appends through file names
Each snapshot is written to a file named after its `fetched_at` timestamp. Writing the same snapshot again overwrites the same file instead of adding rows, so re-running is always safe. This avoids reading existing data to de-duplicate, and keeps the logic to one line.
Files are written to a temporary name and then renamed. The rename is atomic, so a crash can't leave a half-written file.
**Trade-off:** many small files. See "Repository size" below.

### Collected data lives on a separate `data` branch
The scheduled workflow commits data to an orphan `data` branch, never to `main`. `main` stays code-only, so its history is readable and cloning it is fast. `data/` is gitignored on `main`.

### Failure policy: keep collecting
- A failed quality check is logged at ERROR, but the snapshot is still stored. A flagged snapshot can be filtered out later; a missing one can't be recovered.
- A weather failure on its own is not fatal, because the bike data is the core of the project.
- The collector exits non-zero only when TfL can't be collected (unreachable after retries, or no stations returned). That turns the GitHub Actions run red.

### Snapshot timing is irregular
GitHub's scheduled workflows are best-effort: runs start late and are sometimes skipped. The `snapshot_gap` check records gaps as warnings, and feature code must resample to a regular grid rather than assume a run every 15 minutes.

### Runs are triggered by an external timer (changed 8 Dec 2026)
**What happened:** GitHub's own scheduler started only 1 of about 80 expected runs in the first 21 hours. Runs started by hand (`workflow_dispatch`) began within a second.
**Decision:** an external timer (cron-job.org, free) calls GitHub's `workflow_dispatch` API every 15 minutes. GitHub's `schedule` stays as an hourly backup. The token it uses is fine-grained: limited to this repo, with only "Actions: read and write", so it can start workflows but can't read or change code.
**Trade-offs:** depends on a free third-party service, and the token must be renewed before it expires. cron-job.org emails on failed calls, so either problem is noticed quickly. If both triggers fire close together, `concurrency` queues one run behind the other, and the extra snapshot is harmless.

### Quality thresholds
These are set in `config.py` as starting points, to be revisited once real data shows what is normal:

| Setting | Value |
|---|---|
| Capacity tolerance | 2 docks |
| Station-count drop that fails | more than 10% |
| Feed frozen (fails), daytime 06:00–00:00 London time | freshest station older than 30 minutes (60 until 23 Dec 2026) |
| Feed frozen (fails), night 00:00–06:00 London time | freshest station older than 60 minutes (4 hours until 23 Dec 2026) |
| Single station stale (warns only) | no update for 24 hours |
| Gap that warns | over 45 minutes |

About 795 stations are returned per snapshot.

### Stale stations: separate "quiet station" from "frozen feed" (changed 8 Dec 2026)
**What happened:** the first version failed a snapshot when more than 25% of stations hadn't updated for 6 hours. The first overnight snapshot (8 Dec, 05:29 UTC) failed: 312 stations (39%) had last updated between 21:00 and 23:00 the evening before. But the feed was working: the most recently updated station had changed 1.8 minutes earlier.
**What we learned:** TfL's per-station `modified` time moves only when something happens at that station. Between two snapshots, all 772 stations whose counts changed also had a new timestamp. It measures station *activity*, not feed health, so many quiet stations at night is normal.
**Decision:** two separate checks.
- `feed_freshness` (can fail): looks at the most recently updated station in all of London. If even that one is old, the feed has stopped. The limit is longer at night, when there may genuinely be no rides at all. Day and night are decided in London local time (GMT/BST), because riding habits follow the clock, not UTC.
- `stale_stations` (warns only): lists individual stations unchanged for 24 hours, which is long enough that overnight quiet never triggers it.

**Trade-off:** a feed that freezes in the early hours is flagged after up to 60 minutes (4 hours before 23 Dec). Data from those hours matters least.
**First look (9 Dec 2026, one night):** even between 02:00 and 04:00 London time, the freshest station was never more than 2.6 minutes old, so both limits are very generous. Not changed yet: one night is not enough. Section 7 of `scripts/explore.py` prints this table.
**Tightened (23 Dec 2026, 16 nights):** the freshest station was never older than 6.9 minutes at night or 16.1 minutes by day. The limits went from 60 / 240 minutes to **30 minutes by day and 60 at night**. That still leaves a wide margin, catches a frozen feed within the hour, and none of the 1,480 past snapshots would have failed.

### Weather: one point, every fetch kept
- **One point:** a single point in central London is used for weather. London weather varies far less across the city than bike demand does.
- **Every fetch kept:** each fetch overlaps the previous ones. All fetches are kept as "vintages" so features can use only the weather that was known at prediction time.

### Feature table: a 15-minute grid with no look-ahead (9 Dec 2026)
**Decision:** `features.build_features` gives one row per area per 15 minutes. At grid time t:
- **State:** taken from the latest snapshot **at or before t**, if it's at most 20 minutes old (`FEATURE_MAX_SNAPSHOT_AGE_MINUTES`). Runs land about a minute after the quarter-hour, so a grid point normally uses a ~14-minute-old snapshot. If a run is missed, that row is dropped instead of quietly reusing older data. Duplicate snapshots collapse automatically.
- **Lags:** read off a complete per-area grid. They cover the state 15 minutes, 1 hour, 1 day and 1 week earlier, plus the net bike change over 15 minutes and 1 hour (the demand proxy).
- **Calendar:** London local hour, day of week, weekend and bank holiday, plus sin/cos of the hour so linear models see 23:00 and 00:00 as neighbours.
- **Weather:** current hour and next hour, from the most recent fetch made at or before t.
- **Target:** reuses `targets.add_targets` on the grid. "Nearest to t + 60 min" is then exactly the grid point t + 60 min, so there's still only one target definition.

**Why:** a feature that uses data from after t makes a backtest look better than live use would be. A test checks this directly: features computed with all data and with data cut off at t must be identical.
**Trade-off:** taking the snapshot at or before t means the state is ~14 minutes old at prediction time. Snapping a 08:01 snapshot to the 08:00 grid point would be fresher, but it would be using a minute of the future.

### Bank holidays: hard-coded list (9 Dec 2026)
**Decision:** England & Wales bank holidays for 2026–27 are listed in `config.UK_BANK_HOLIDAYS`, checked against gov.uk's published list. `features.bank_holidays` raises an error if the data reaches a year the list doesn't cover.
**Why:** this avoids a new dependency (the `holidays` package) for 8 dates a year. Failing loudly means the list can't silently go out of date.

### Weather fetch extended to tomorrow (changed 9 Dec 2026)
**What happened:** with `forecast_days=1`, each fetch ended at midnight UTC. Building features showed that from 23:00 there was no next-hour forecast, and at 00:00 no current-hour weather, in any fetch.
**Decision:** `forecast_days=2`. Each fetch is now about 72 hourly rows instead of 48, which is still a few KB. Data collected before the change keeps those small nightly gaps, and the features leave them missing.

### Secrets and configuration
The optional `TFL_APP_KEY` is read from an environment variable (a GitHub Actions secret in CI). Nothing reads `.env` files, which avoids an extra dependency. TfL works without a key at one request per 15 minutes.

### Repository size
One run adds about 52 KB: about 5 MB a day, or 150 MB a month. That passes GitHub's recommended 1 GB in roughly 6 to 7 months. If the `data` branch gets too large, either make the external timer hourly or compact each past day's snapshots into one daily Parquet file.
