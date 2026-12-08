# Decisions

Design decisions and the reasoning behind them. The first section was fixed before any code was written. The second records choices made while building the ingestion pipeline. Open questions are marked `TODO`.

## Modelling and experiment decisions

### Unit of analysis: areas, not docks
**Decision:** forecast for about 20 to 40 areas, each a group of nearby stations formed by a lat/lon grid or by clustering.
**Why:** single stations are noisy and have small counts, and an operator rebalances by neighbourhood, not by dock.
**Trade-off:** area totals can hide a single empty station. Dock-level forecasting is a stretch goal.
**TODO:** choose grid or k-means, and the number of areas, after looking at collected data.

### Forecast target and horizon
**Decision:** the probability that an area is empty or full **1 hour ahead** (or the bikes available). 3 hours ahead is a second horizon if time allows.
**Why:** one hour is roughly how long a rebalancing van or a rider incentive needs to act.
**TODO:** define the exact thresholds for "empty" and "full" for an area (e.g. share of stations with no bikes).

### Baselines
**Decision:** persistence ("same as now") and same-hour-last-week. A model only counts if it beats both.
**Why:** bike availability is very persistent over an hour, so a model that can't beat "nothing changes" adds no value.

### Validation: walk-forward only
**Decision:** walk-forward (rolling-origin) backtesting. Never random train/test splits.
**Why:** a random split puts future snapshots in the training data, which leaks information and makes results look better than they would be live.

### Models: simple first
**Decision:** a regularised linear/logistic model first, then LightGBM.
**Why:** the simple model is easy to explain and gives a second reference point. LightGBM has to justify its extra complexity against it.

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
| Feed frozen (fails), daytime 06:00–00:00 London time | freshest station older than 60 minutes |
| Feed frozen (fails), night 00:00–06:00 London time | freshest station older than 4 hours |
| Single station stale (warns only) | no update for 24 hours |
| Gap that warns | over 45 minutes |

About 795 stations are returned per snapshot.

### Stale stations: separate "quiet station" from "frozen feed" (changed 8 Dec 2026)
**What happened:** the first version failed a snapshot when more than 25% of stations hadn't updated for 6 hours. The first overnight snapshot (8 Dec, 05:29 UTC) failed: 312 stations (39%) had last updated between 21:00 and 23:00 the evening before. But the feed was working: the most recently updated station had changed 1.8 minutes earlier.
**What we learned:** TfL's per-station `modified` time moves only when something happens at that station. Between two snapshots, all 772 stations whose counts changed also had a new timestamp. It measures station *activity*, not feed health, so many quiet stations at night is normal.
**Decision:** two separate checks.
- `feed_freshness` (can fail): looks at the most recently updated station in all of London. If even that one is old, the feed has stopped. The limit is longer at night, when there may genuinely be no rides at all. Day and night are decided in London local time (GMT/BST), because riding habits follow the clock, not UTC.
- `stale_stations` (warns only): lists individual stations unchanged for 24 hours, which is long enough that overnight quiet never triggers it.

**Trade-off:** a feed that freezes in the early hours is only flagged after up to 4 hours, or at 06:00 when the daytime limit applies. Data from those hours matters least.
**TODO:** after about a week of night-time snapshots, check the freshest-station age by London hour (saved in every report as `freshest_age_minutes`) and set the day and night limits from that data.

### Weather: one point, every fetch kept
- **One point:** a single point in central London is used for weather. London weather varies far less across the city than bike demand does.
- **Every fetch kept:** each fetch overlaps the previous ones. All fetches are kept as "vintages" so features can use only the weather that was known at prediction time.

### Secrets and configuration
The optional `TFL_APP_KEY` is read from an environment variable (a GitHub Actions secret in CI). Nothing reads `.env` files, which avoids an extra dependency. TfL works without a key at one request per 15 minutes.

### Repository size
One run adds about 52 KB: about 5 MB a day, or 150 MB a month. That passes GitHub's recommended 1 GB in roughly 6 to 7 months. If the `data` branch gets too large, either make the external timer hourly or compact each past day's snapshots into one daily Parquet file.
