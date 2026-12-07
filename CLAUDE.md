# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A portfolio project: collect **live** London bike-share availability (TfL BikePoint) and hourly weather (Open-Meteo) every 15 minutes, then later forecast which areas will run short of bikes/docks in the next hour and run a **simulated** rebalancing-incentive experiment. The full spec lives outside the repo at `C:\Users\prisc\OneDrive\Desktop\Projects\bikeshare-project-spec.md` (build steps 1–9, each with acceptance criteria, and the fixed design decisions).

Current scope is ingestion only. `areas`, `features`, `forecast/`, `experiment/` and `app/` are to be stubs (docstring stating the plan + `raise NotImplementedError`), not implementations.

## Commands

The local venv is `.venv` (Python 3.12 on this machine; CI and the spec target 3.11, and `requires-python >= 3.11`).

```bash
pip install -e ".[dev]"                     # core + pytest/ruff; ".[model]" adds lightgbm, statsmodels, streamlit, sklearn
pytest                                      # live-API tests are excluded by default (addopts = -m 'not live')
pytest tests/test_quality.py::test_many_stale_stations_fail   # single test
pytest -m live                              # only the tests that hit real APIs
ruff check . && ruff format --check .       # CI runs exactly these plus pytest
python -m bikeshare.ingest.run --data-dir data -v   # collect one real snapshot
```

`TFL_APP_KEY` (env var) is optional; everything works without it.

## Architecture

One collection run (`bikeshare/ingest/run.py`) does, per source: fetch → parse → quality checks → append to Parquet → save quality report → print one summary line.

- **Fetching** (`ingest/http.py::get_json`): retries network errors and 429/5xx with exponential backoff, fails immediately on other HTTP errors, raises `FetchError`. Fetchers take a `requests.Session` argument so tests can inject fakes.
- **Parsing** (`ingest/tfl.py`, `ingest/weather.py`): TfL values arrive as strings inside `additionalProperties`; they are cast defensively and missing/junk values become nulls (nullable `Int64`/`boolean` dtypes, never float-coerced ints). All timestamps are UTC (`timeutils.as_utc`).
- **Storage** (`storage.py`): one Parquet file per snapshot at `data/<dataset>/date=YYYY-MM-DD/part-<fetched_at stamp>.parquet`. **Idempotency comes from the filename**: re-writing the same `fetched_at` overwrites the same file (atomic temp-file + `os.replace`), so appends never need to read existing data. `connect()` gives an in-memory DuckDB with views `tfl` / `weather` over the Parquet globs (hive partitioning adds a `date` column). `latest_snapshot()` picks the newest file by name.
- **Weather rows overlap by design**: each fetch returns ~48 hourly rows (past day + today), stored as a "vintage" keyed on `fetched_at` + `time`. Feature code must take the latest `fetched_at` per hour.
- **Quality** (`quality.py`): pure functions over DataFrames returning `CheckResult(pass|warn|fail)`, aggregated into a `QualityReport` (worst status wins), saved as JSON under `data/quality/`. All thresholds are in `config.py`. Snapshot gaps are only ever `warn` because GitHub cron is best-effort.
- **Failure policy** (deliberate, keep it): failed quality checks are logged at ERROR but the data is still stored; weather failing alone is non-fatal; the CLI exits non-zero only when TfL can't be collected (unreachable after retries, or zero stations). The previous snapshot is loaded *before* writing the new one so checks compare against the last run.
- **Data branch**: collected Parquet is committed by the scheduled workflow to a dedicated `data` branch, never `main`. `data/` is gitignored on `main`. CI skips pushes to `data`.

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
