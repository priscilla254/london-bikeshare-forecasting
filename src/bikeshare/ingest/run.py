"""Command-line entry point: collect one snapshot of TfL and weather data.

    python -m bikeshare.ingest.run [--data-dir data] [--verbose]

Steps, for each source:
    fetch -> parse -> quality checks (vs the previous snapshot) -> append to Parquet

Failure policy:
- A failed *quality check* is logged loudly but the data is still stored.
  Flagged snapshots can be filtered later; a missing one is gone for good.
- Weather failing on its own is logged but is not fatal; bikes are the core data.
- The exit code is non-zero only on total failure: TfL could not be fetched
  after retries, or returned no stations. That makes the GitHub Actions run go
  red, which is the signal we want.

Reads the optional TfL key from the TFL_APP_KEY environment variable.
"""

import argparse
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import requests

from bikeshare import config, quality, storage
from bikeshare.ingest.http import FetchError
from bikeshare.ingest.tfl import fetch_bikepoints, parse_bikepoints
from bikeshare.ingest.weather import fetch_weather, parse_weather

log = logging.getLogger("bikeshare.ingest.run")


@dataclass
class SourceResult:
    """What happened to one data source in this run."""

    name: str
    ok: bool = False
    rows: int = 0
    error: str | None = None
    report: quality.QualityReport | None = None
    extra: dict[str, int] = field(default_factory=dict)

    def describe(self) -> str:
        if not self.ok:
            return f"{self.name}: FAILED ({self.error})"
        extras = "".join(f", {v} {k}" for k, v in self.extra.items())
        failed = ",".join(self.report.failed) if self.report and self.report.failed else "none"
        status = self.report.status if self.report else "n/a"
        return f"{self.name}: {self.rows} rows{extras}, quality={status}, failed checks={failed}"


def _now_utc() -> datetime:
    # Whole seconds keep file names tidy; snapshots are minutes apart anyway.
    return datetime.now(UTC).replace(microsecond=0)


def collect_tfl(
    session: requests.Session, data_dir: Path, app_key: str | None, now: Callable[[], datetime]
) -> SourceResult:
    result = SourceResult(config.TFL_DATASET)
    fetched_at = now()
    try:
        raw = fetch_bikepoints(session, app_key=app_key)
    except (FetchError, ValueError) as exc:
        result.error = str(exc)
        log.error("TfL fetch failed: %s", exc)
        return result
    if not raw:
        result.error = "TfL returned no stations"
        log.error(result.error)
        return result

    df = parse_bikepoints(raw, fetched_at)
    # Read the previous snapshot *before* writing, so we compare against it, not ourselves.
    previous = storage.latest_snapshot(config.TFL_DATASET, data_dir)
    result.report = quality.check_tfl(df, previous)
    quality.log_report(result.report)
    quality.save_report(result.report, data_dir)

    result.rows = storage.write_tfl(df, data_dir)
    result.extra["stations"] = int(df["station_id"].nunique())
    result.ok = True
    return result


def collect_weather(
    session: requests.Session, data_dir: Path, now: Callable[[], datetime]
) -> SourceResult:
    result = SourceResult(config.WEATHER_DATASET)
    fetched_at = now()
    try:
        raw = fetch_weather(session)
    except (FetchError, ValueError) as exc:
        result.error = str(exc)
        log.error("Weather fetch failed: %s", exc)
        return result

    df = parse_weather(raw, fetched_at)
    result.report = quality.check_weather(df, fetched_at)
    quality.log_report(result.report)
    quality.save_report(result.report, data_dir)

    result.rows = storage.write_weather(df, data_dir)
    result.ok = True
    return result


def run(
    session: requests.Session,
    data_dir: Path = config.DEFAULT_DATA_DIR,
    app_key: str | None = None,
    now: Callable[[], datetime] = _now_utc,
) -> tuple[int, str]:
    """Collect both sources. Returns (exit_code, one-line summary).

    Takes the session and clock as arguments so tests can supply fakes.
    """
    tfl = collect_tfl(session, data_dir, app_key, now)
    # Weather is collected even if TfL failed: it's independent and cheap.
    weather = collect_weather(session, data_dir, now)
    summary = " | ".join([tfl.describe(), weather.describe()])
    return (0 if tfl.ok else 1), summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect one TfL + weather snapshot.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=config.DEFAULT_DATA_DIR,
        help="root folder for Parquet files and quality reports (default: data)",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="show debug logging")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    # Optional: without a key TfL still works, just with a lower rate limit.
    app_key = os.environ.get(config.TFL_APP_KEY_ENV) or None
    log.info("TfL app key %s", "found" if app_key else "not set (using anonymous access)")

    with requests.Session() as session:
        exit_code, summary = run(session, args.data_dir, app_key)
    print(summary)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
