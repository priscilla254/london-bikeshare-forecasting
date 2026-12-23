# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A portfolio project: collect **live** London bike-share availability (TfL BikePoint) and hourly weather (Open-Meteo) every 15 minutes, then later forecast which areas will run short of bikes/docks in the next hour and run a **simulated** rebalancing-incentive experiment.

## Commands

The local venv is `.venv` (Python 3.12 on this machine; CI and the spec target 3.11, and `requires-python >= 3.11`).

```bash
pip install -e ".[dev,model]"               # what CI installs; core + pytest/ruff; ".[model]" adds lightgbm, statsmodels, streamlit, sklearn
pytest                                      # live-API tests are excluded by default (addopts = -m 'not live')
pytest tests/test_quality.py::test_feed_frozen_in_daytime_fails   # single test
pytest -m live                              # only the tests that hit real APIs
ruff check . && ruff format --check .       # CI runs exactly these plus pytest
python -m bikeshare.ingest.run --data-dir data -v   # collect one real snapshot
python scripts/explore.py --data-dir data           # exploration report (needs ".[model]")
git fetch origin data && git worktree add data data # check out the collected-data branch as ./data
```

`TFL_APP_KEY` (env var) is optional; everything works without it.

## Architecture

One collection run (`bikeshare/ingest/run.py`) does, per source: fetch → parse → quality checks → append to Parquet → save quality report → print one summary line.

- **Fetching** (`ingest/http.py::get_json`): retries network errors and 429/5xx with exponential backoff, fails immediately on other HTTP errors, raises `FetchError`. Fetchers take a `requests.Session` argument so tests can inject fakes.
- **Parsing** (`ingest/tfl.py`, `ingest/weather.py`): TfL values arrive as strings inside `additionalProperties`; they are cast defensively and missing/junk values become nulls (nullable `Int64`/`boolean` dtypes, never float-coerced ints). All timestamps are UTC (`timeutils.as_utc`).
- **Storage** (`storage.py`): one Parquet file per snapshot at `data/<dataset>/date=YYYY-MM-DD/part-<fetched_at stamp>.parquet`. **Idempotency comes from the filename**: re-writing the same `fetched_at` overwrites the same file (atomic temp-file + `os.replace`), so appends never need to read existing data. `connect()` gives an in-memory DuckDB with views `tfl` / `weather` over the Parquet globs (hive partitioning adds a `date` column). `latest_snapshot()` picks the newest file by name.
- **Weather rows overlap by design**: each fetch returns ~72 hourly rows (yesterday, today, tomorrow), stored as a "vintage" keyed on `fetched_at` + `time`. Feature code must take the latest `fetched_at` per hour.
- **Areas** (`areas.py`): stations are grouped into 30 areas by k-means on location (sklearn, `model` extra). The map is fitted once into `reference/station_areas.csv`, versioned on `main`; `python -m bikeshare.areas` refuses to overwrite it without `--force`, because refitting changes what every area means. `assign_areas()` keeps saved stations in their area and sends unseen stations to the nearest area centre (`new_station=True`).
- **Targets** (`targets.py`): `area_states()` gives one row per (snapshot, area) with counts over *in-service* stations only (installed, unlocked, usable docks > 0, known bike count) and `is_empty`/`is_full` at the 30% share. `add_targets()` adds the state at the snapshot nearest t+60 min (within 10 min, else missing) and `*_changes` flags. `scripts/explore.py` uses these same functions, so its tables always match the targets.
- **Features** (`features.py`): `build_features(tfl, weather, station_map)` gives one row per (area, 15-min grid time). The rule everything follows is **no look-ahead**: a grid time uses the latest snapshot *at or before* it (≤ 20 min old, else no row), lags are grid shifts on a complete per-area grid, and weather comes from the latest fetch made at or before t (`merge_asof` backward, `by` hour). Targets reuse `targets.add_targets` on the grid. Rows without a target are kept for live prediction; training must filter `target_empty.notna()`. `test_build_features_has_no_look_ahead` guards this. DuckDB returns local-time timestamps, so feature code converts to UTC first. Each row has a `period` ("working_day" / "weekend" / "holiday", from bank holidays and `config.HOLIDAY_SEASONS`); shortages are almost all on working days, so the backtest reports every metric per period.
- **Model** (`forecast/model.py`): `training_rows(features, target)` keeps rows with a known target; `fit(X, y)` builds a scikit-learn pipeline (median impute + missing indicators with `keep_empty_features=True`, standard scaling, one-hot `area_id`/`day_of_week`, L2 logistic regression with `config.MODEL_LOGISTIC_C`); `predict_proba` returns a Series; `coefficients` gives weights and odds ratios. `FEATURE_COLUMNS` is the single list of inputs, and `prepare_features` refuses target columns. No class re-weighting, to keep probabilities honest. `kind="lightgbm"` is not built yet.
- **Baselines** (`forecast/baselines.py`): `persistence` and `same_hour_last_week` return 0/1 probabilities per feature row for target `"empty"` or `"full"`; `BASELINES` maps name to function for the backtest. Same-hour-last-week uses `last_week_<state>_1h_ahead`, the state at t + 1h − 7d (the target of the row 7 days earlier), not t − 7d.
- **Quality** (`quality.py`): pure functions over DataFrames returning `CheckResult(pass|warn|fail)`, aggregated into a `QualityReport` (worst status wins), saved as JSON under `data/quality/`. All thresholds are in `config.py`. Snapshot gaps are only ever `warn` because run timing is never guaranteed.
- **Failure policy** (deliberate, keep it): failed quality checks are logged at ERROR but the data is still stored; weather failing alone is non-fatal; the CLI exits non-zero only when TfL can't be collected (unreachable after retries, or zero stations). The previous snapshot is loaded *before* writing the new one so checks compare against the last run.
- **Data branch**: collected Parquet is committed by `ingest.yml` (triggered every 15 min by an external timer via `workflow_dispatch`, with an hourly GitHub cron backup) to a dedicated `data` branch, never `main`. `data/` is gitignored on `main`. CI skips pushes to `data`.

## Testing conventions

- Unit tests must never call the network. Use `tests/fixtures/*.json` (trimmed real responses; the TfL one includes a station with missing keys) via the `tfl_raw` / `weather_raw` fixtures in `conftest.py`.
- `tests/fakes.py`: `FakeSession` replays responses in call order; `RoutedSession` answers by URL so one API can fail while the other works. The `no_sleep` fixture makes retry backoff instant.
- `run.run()` takes `session` and a `now` callable; tests pass a fake clock. Storage/quality tests write only under `tmp_path`.
- Any test that hits a real API is marked `@pytest.mark.live`.
- Parquet round-trips may come back at `us` rather than `ns` precision depending on pandas version; assert on timezone, not exact datetime dtype.

## Project rules (from the spec)

- The incentive experiment is **simulated**; say "simulated" in code, docs and dashboard.
- Never write results, metrics or claims into docs before they exist; use placeholders like `TODO: fill after backtest`.
- Ask the user before adding any dependency not already in `pyproject.toml`.
- Free tools only, no paid cloud.
- Prefer simple, well-commented code the user can explain in an interview; small logical commits.
- Decided design (don't relitigate): forecast unit is ~20–40 areas of grouped stations; target is P(area empty/full) 1h ahead; baselines are persistence and same-hour-last-week; validation is walk-forward only, never random splits; storage is daily-partitioned Parquet + DuckDB.
