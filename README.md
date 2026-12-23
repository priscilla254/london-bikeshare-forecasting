# London Bike-Share Forecasting and Experiment

Forecasts which areas of London's bike-share network will run out of bikes or free docks in the next hour, using **live** data from TfL collected every 15 minutes. It also tests, in a **simulated** experiment, whether paying riders a credit to move bikes would help.

> **About the experiment:** the incentive experiment is **simulated**. No real offer is made to anyone. The treatment effect is injected into real collected data, so the experiment shows whether the *method* (design, power, analysis) recovers a known effect. It says nothing about how real riders would respond.

## The decision it supports

A bike-share operator loses rides when a docking area has no bikes (nobody can start a trip) or no free docks (nobody can end one). If the operator knows an hour ahead which areas will be short, they can send a rebalancing van or offer riders an incentive to move bikes.

- **Forecast:** for each area, how likely is it to be empty or full 1 hour from now?
- **Experiment (simulated):** would a credit for returning bikes to low-stock areas reduce the share of area-hours with no bikes?

**Recommendation:** Data is still being collected. A recommendation will follow after the backtest and simulated experiment.

## Status

- [x] Live collection of TfL station availability and hourly weather
- [x] Data-quality checks on every snapshot
- [x] Append-only Parquet storage, queried with DuckDB
- [x] CI (lint and tests) and a scheduled collection workflow every 15 minutes
- [x] Group stations into areas (30 areas, k-means, saved map)
- [x] Features (lags, calendar, weather join) and 1-hour-ahead targets
- [x] Baselines (persistence, same hour last week)
- [ ] Models and walk-forward backtest
- [ ] Simulated experiment: power, switchback design, analysis, CUPED, A/A tests
- [ ] Dashboard

Collection comes first because the forecast needs weeks of history. The models, backtest and simulated experiment exist as stubs that describe their plan (see `src/bikeshare/forecast/` and `src/bikeshare/experiment/`). No forecast metrics are reported yet.

## Data sources and limits

| Source | What | Key |
|---|---|---|
| [TfL BikePoint](https://api.tfl.gov.uk/BikePoint) | Bikes, e-bikes, empty docks and total docks at every docking station (about 795 stations) | Optional `TFL_APP_KEY`, only raises the rate limit |
| [Open-Meteo](https://open-meteo.com/) | Hourly temperature, precipitation and wind for central London | None |

**Limits to keep in mind:**
- **No trip data.** BikePoint is a snapshot of availability, not a record of journeys. "Demand" is a **proxy**: the net change in bikes per area per interval. It mixes rentals, returns and operator rebalancing, which cannot be told apart.
- **Irregular timing.** Runs are started every 15 minutes by an external timer calling GitHub's API, with GitHub's own hourly schedule as a backup. Either can occasionally miss a run. Gaps are recorded by the quality checks rather than assumed away.
- **One weather point.** Weather is fetched for a single point in central London.

Column definitions are in [docs/data_dictionary.md](docs/data_dictionary.md), and the reasoning behind design choices is in [docs/decisions.md](docs/decisions.md).

## Architecture

```mermaid
flowchart LR
    cron["external timer every 15 min<br/>(+ hourly GitHub cron backup)"] --> run["ingest/run.py"]
    tfl["TfL BikePoint API"] --> run
    om["Open-Meteo API"] --> run
    run --> parse["parse<br/>tfl.py, weather.py"]
    parse --> qc["quality.py<br/>pass / warn / fail"]
    prev[("previous snapshot")] --> qc
    qc --> store["storage.py<br/>append-only Parquet"]
    store --> branch[("data branch<br/>tfl/ weather/ quality/")]
    branch --> duck["DuckDB views"]
    duck -.-> later["areas, features, baselines<br/>(built); models, backtest,<br/>simulated experiment, dashboard<br/>(planned)"]
```

Each run:
1. Fetches both APIs, retrying with backoff on network errors and 429/5xx responses.
2. Parses the responses into typed tables.
3. Checks the new snapshot against the previous one.
4. Writes one Parquet file per snapshot (`tfl/date=YYYY-MM-DD/part-<time>.parquet`) and commits it to the `data` branch.

Re-running the same snapshot overwrites the same file, so it never creates duplicates. A failed quality check is logged but does not stop collection. The run is only marked failed when TfL can't be reached.

## How to run

Requires Python 3.11 or later.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"            # add ".[dev,model]" for the later-stage libraries

python -m bikeshare.ingest.run     # collect one snapshot into ./data and print a summary
```

`TFL_APP_KEY` is optional. Set it as an environment variable to use a TfL key.

### Working with the collected data

The scheduled workflow commits data to the `data` branch. To use it locally, check that branch out as `./data`:

```bash
git fetch origin data
git worktree add data data         # later: git -C data pull
```

Then query it:

```python
from bikeshare.storage import query

query("SELECT date, count(DISTINCT fetched_at) AS snapshots FROM tfl GROUP BY date ORDER BY date")
```

## How to test

```bash
pytest                             # unit tests; never touch the network
pytest -m live                     # the tests that call the real APIs
ruff check . && ruff format --check .
```

Unit tests use saved API responses in `tests/fixtures/`. CI runs the same three commands on Python 3.11 for every push and pull request.

## Repository layout

```
src/bikeshare/
  ingest/        fetch + parse TfL and weather, CLI entry point (run.py)
  storage.py     Parquet writer and DuckDB helpers
  quality.py     data-quality checks and reports
  config.py      URLs, paths and thresholds
  areas.py       stations -> 30 areas (k-means), saved map
  targets.py     area empty/full states and 1-hour-ahead targets
  features.py    feature table: 15-min grid, lags, calendar, weather, targets
  forecast/      baselines.py (persistence, same hour last week), model.py (logistic regression; LightGBM next); backtest is a stub
  experiment/    stubs for the simulated experiment
scripts/explore.py  data exploration report behind the area and threshold choices
app/             dashboard placeholder (Streamlit)
reference/station_areas.csv  saved station -> area map (python -m bikeshare.areas)
docs/            decisions and data dictionary
.github/workflows/  ci.yml (lint + tests), ingest.yml (scheduled collection)
```

## Results

Data is still being collected. Forecast and experiment results will follow.
