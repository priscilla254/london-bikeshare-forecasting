"""Data-quality checks for each collected snapshot.

Every check returns a CheckResult with a status:

    pass  - looks fine
    warn  - worth knowing about, but expected now and then (e.g. a late cron run)
    fail  - the data is probably wrong and should be looked at

A failed check is *logged loudly but never stops collection*: a gap in the
history is worse than a flagged snapshot, which we can always filter out later.

Checks are plain functions over DataFrames, so tests can feed them deliberately
broken frames. Thresholds live in `config.py`.
"""

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from bikeshare import config
from bikeshare.storage import file_stamp
from bikeshare.timeutils import as_utc

log = logging.getLogger(__name__)

Status = Literal["pass", "warn", "fail"]
_SEVERITY = {"pass": 0, "warn": 1, "fail": 2}

# Columns without which a row is useless.
TFL_ID_COLS = ["fetched_at", "station_id"]
TFL_COUNT_COLS = ["n_bikes", "n_ebikes", "n_standard_bikes", "n_empty_docks", "n_docks"]
# Counts the forecast actually relies on; nulls here are worth a warning.
TFL_CORE_COUNT_COLS = ["n_bikes", "n_empty_docks", "n_docks"]

# Cap on station ids listed in a report, so one bad snapshot can't bloat the log.
MAX_IDS_IN_DETAILS = 20


@dataclass
class CheckResult:
    name: str
    status: Status
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class QualityReport:
    dataset: str
    fetched_at: pd.Timestamp
    checks: list[CheckResult]

    @property
    def status(self) -> Status:
        """The worst status of any check."""
        return max((c.status for c in self.checks), key=_SEVERITY.__getitem__, default="pass")

    @property
    def failed(self) -> list[str]:
        return [c.name for c in self.checks if c.status == "fail"]

    @property
    def warned(self) -> list[str]:
        return [c.name for c in self.checks if c.status == "warn"]

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "fetched_at": self.fetched_at.isoformat(),
            "status": self.status,
            "checks": [asdict(c) for c in self.checks],
        }


def _ids(df: pd.DataFrame, mask: pd.Series) -> list[str]:
    return df.loc[mask, "station_id"].astype(str).head(MAX_IDS_IN_DETAILS).tolist()


# --- Individual TfL checks ---------------------------------------------------


def check_capacity(df: pd.DataFrame, tolerance: int = config.CAPACITY_TOLERANCE) -> CheckResult:
    """bikes + empty docks should not exceed total docks.

    TfL counts can be off by a dock or two (broken docks, a bike mid-return),
    so small excesses are a warning and only larger ones fail. Stations with a
    missing count can't be checked and are skipped.
    """
    excess = (df["n_bikes"] + df["n_empty_docks"] - df["n_docks"]).astype("Float64")
    over = (excess > 0).fillna(False)
    over_tol = (excess > tolerance).fillna(False)
    details = {
        "over_by_any": int(over.sum()),
        "over_tolerance": int(over_tol.sum()),
        "unchecked_missing_counts": int(excess.isna().sum()),
        "tolerance": tolerance,
        "station_ids": _ids(df, over_tol if over_tol.any() else over),
    }
    if over_tol.any():
        msg = f"{int(over_tol.sum())} stations exceed n_docks by more than {tolerance}"
        return CheckResult("capacity", "fail", msg, details)
    if over.any():
        msg = f"{int(over.sum())} stations exceed n_docks within tolerance ({tolerance})"
        return CheckResult("capacity", "warn", msg, details)
    return CheckResult("capacity", "pass", "bikes + empty docks within n_docks", details)


def check_negative_counts(df: pd.DataFrame) -> CheckResult:
    """No count can be below zero."""
    cols = [c for c in TFL_COUNT_COLS if c in df.columns]
    negative = (df[cols] < 0).fillna(False)
    per_col = {c: int(n) for c, n in negative.sum().items() if n}
    if per_col:
        mask = negative.any(axis=1)
        details = {"by_column": per_col, "station_ids": _ids(df, mask)}
        return CheckResult(
            "negative_counts", "fail", f"negative values in {list(per_col)}", details
        )
    return CheckResult("negative_counts", "pass", "no negative counts")


def check_nulls(df: pd.DataFrame) -> CheckResult:
    """Nulls in id columns fail; nulls in core counts only warn.

    A missing count for one station is normal for TfL (the parser tolerates
    it); a missing station_id or timestamp means the row can't be used at all.
    """
    id_nulls = {c: int(n) for c, n in df[TFL_ID_COLS].isna().sum().items() if n}
    count_nulls = {c: int(n) for c, n in df[TFL_CORE_COUNT_COLS].isna().sum().items() if n}
    details = {"id_columns": id_nulls, "count_columns": count_nulls}
    if id_nulls:
        return CheckResult("nulls", "fail", f"nulls in id columns {list(id_nulls)}", details)
    if count_nulls:
        return CheckResult("nulls", "warn", f"nulls in count columns {list(count_nulls)}", details)
    return CheckResult("nulls", "pass", "no nulls in key columns", details)


def check_station_count(
    df: pd.DataFrame,
    previous: pd.DataFrame | None,
    max_drop: float = config.MAX_STATION_DROP_FRACTION,
) -> CheckResult:
    """Fail if the number of stations falls sharply versus the last snapshot.

    A big drop usually means a partial API response, not stations vanishing.
    """
    now = int(df["station_id"].nunique())
    if previous is None or previous.empty:
        return CheckResult("station_count", "pass", f"{now} stations (no previous snapshot)")
    before = int(previous["station_id"].nunique())
    drop = (before - now) / before if before else 0.0
    details = {"current": now, "previous": before, "drop_fraction": round(drop, 4)}
    if drop > max_drop:
        msg = f"station count fell {drop:.0%} ({before} -> {now})"
        return CheckResult("station_count", "fail", msg, details)
    return CheckResult("station_count", "pass", f"{now} stations (previous {before})", details)


def is_night(fetched_at: pd.Timestamp) -> bool:
    """True if `fetched_at` falls in the quiet overnight window, in London local time."""
    hour = as_utc(fetched_at).tz_convert(config.LONDON_TZ).hour
    return config.NIGHT_START_HOUR <= hour < config.NIGHT_END_HOUR


def check_feed_freshness(
    df: pd.DataFrame,
    day_limit_minutes: float = config.FEED_STALE_AFTER_MINUTES_DAY,
    night_limit_minutes: float = config.FEED_STALE_AFTER_MINUTES_NIGHT,
) -> CheckResult:
    """Fail if TfL's feed looks frozen: even the most recently updated station is old.

    A station's `source_modified` only moves when something happens there, so
    one quiet station says nothing about the feed. But if *no* station in London
    has changed for a long time, the feed has almost certainly stopped. "A long
    time" is longer at night, when there may genuinely be no rides at all.
    """
    fetched_at = as_utc(df["fetched_at"].max())
    night = is_night(fetched_at)
    limit = night_limit_minutes if night else day_limit_minutes
    period = "night" if night else "day"

    freshest = df["source_modified"].max()
    if pd.isna(freshest):
        details = {"period": period, "limit_minutes": limit}
        return CheckResult("feed_freshness", "fail", "no station has a timestamp", details)

    age = (fetched_at - freshest).total_seconds() / 60
    # Saved in every report so the day/night limits can later be set from real data.
    details = {"freshest_age_minutes": round(age, 1), "period": period, "limit_minutes": limit}
    if age > limit:
        msg = f"no station updated for {age:.0f} min ({period} limit {limit:.0f} min)"
        return CheckResult("feed_freshness", "fail", msg, details)
    msg = f"freshest station updated {age:.0f} min ago ({period})"
    return CheckResult("feed_freshness", "pass", msg, details)


def check_stale_stations(
    df: pd.DataFrame, stale_after_hours: float = config.STATION_STALE_AFTER_HOURS
) -> CheckResult:
    """Warn about individual stations whose TfL timestamp hasn't moved for a long time.

    Only ever a warning: a few stuck stations (broken sensor, closed for works)
    don't make the snapshot untrustworthy, but they are worth listing. The limit
    is long (24h) so that ordinary overnight quiet never triggers it. Whether
    the feed as a whole is frozen is `check_feed_freshness`'s job.
    """
    age_hours = (df["fetched_at"] - df["source_modified"]).dt.total_seconds() / 3600
    stale = (age_hours > stale_after_hours).fillna(False)
    details = {
        "stale": int(stale.sum()),
        "no_timestamp": int(df["source_modified"].isna().sum()),
        "stale_after_hours": stale_after_hours,
        "station_ids": _ids(df, stale),
    }
    if stale.any():
        msg = f"{int(stale.sum())} stations not updated for > {stale_after_hours:.0f}h"
        return CheckResult("stale_stations", "warn", msg, details)
    msg = f"no station unchanged for > {stale_after_hours:.0f}h"
    return CheckResult("stale_stations", "pass", msg, details)


def check_snapshot_gap(
    fetched_at: pd.Timestamp,
    previous_fetched_at: pd.Timestamp | None,
    max_gap_minutes: float = config.MAX_GAP_MINUTES,
) -> CheckResult:
    """Warn when the time since the last snapshot is longer than expected.

    GitHub's cron is best-effort: runs are often late and sometimes skipped. So
    a gap is a warning to record, not a failure, and later stages must not
    assume snapshots arrive exactly every 15 minutes.
    """
    if previous_fetched_at is None:
        return CheckResult("snapshot_gap", "pass", "first snapshot, no gap to measure")
    gap = (fetched_at - previous_fetched_at).total_seconds() / 60
    details = {"gap_minutes": round(gap, 1), "max_gap_minutes": max_gap_minutes}
    if gap <= 0:
        msg = f"snapshot is not newer than the previous one ({gap:.1f} min)"
        return CheckResult("snapshot_gap", "warn", msg, details)
    if gap > max_gap_minutes:
        msg = (
            f"{gap:.0f} min since previous snapshot (expected ~{config.EXPECTED_INTERVAL_MINUTES})"
        )
        return CheckResult("snapshot_gap", "warn", msg, details)
    return CheckResult("snapshot_gap", "pass", f"{gap:.0f} min since previous snapshot", details)


# --- Reports -----------------------------------------------------------------


def check_tfl(df: pd.DataFrame, previous: pd.DataFrame | None = None) -> QualityReport:
    """Run every TfL check. `previous` is the last stored snapshot, if any."""
    fetched_at = as_utc(df["fetched_at"].max())
    prev_at = None
    if previous is not None and not previous.empty:
        prev_at = as_utc(previous["fetched_at"].max())
    checks = [
        check_capacity(df),
        check_negative_counts(df),
        check_nulls(df),
        check_station_count(df, previous),
        check_feed_freshness(df),
        check_stale_stations(df),
        check_snapshot_gap(fetched_at, prev_at),
    ]
    return QualityReport(config.TFL_DATASET, fetched_at, checks)


def check_weather(df: pd.DataFrame, fetched_at: pd.Timestamp) -> QualityReport:
    """Light checks for weather: did we get hours back, and are values present?"""
    value_cols = [c for c in df.columns if c not in ("fetched_at", "time")]
    if df.empty:
        rows = CheckResult("weather_rows", "fail", "no hourly rows returned")
    else:
        rows = CheckResult("weather_rows", "pass", f"{len(df)} hourly rows")
    nulls = {c: int(n) for c, n in df[value_cols].isna().sum().items() if n}
    if nulls:
        null_check = CheckResult("weather_nulls", "warn", f"nulls in {list(nulls)}", nulls)
    else:
        null_check = CheckResult("weather_nulls", "pass", "no null weather values")
    return QualityReport(config.WEATHER_DATASET, as_utc(fetched_at), [rows, null_check])


def log_report(report: QualityReport) -> None:
    """Fails go to ERROR so they stand out in the Actions log; warnings to WARNING."""
    for check in report.checks:
        if check.status == "fail":
            log.error("QUALITY FAIL [%s] %s: %s", report.dataset, check.name, check.message)
        elif check.status == "warn":
            log.warning("quality warn [%s] %s: %s", report.dataset, check.name, check.message)
    log.info("quality [%s] overall: %s", report.dataset, report.status)


def save_report(report: QualityReport, data_dir: Path = config.DEFAULT_DATA_DIR) -> Path:
    """Write the report as JSON to data/quality/date=YYYY-MM-DD/<dataset>-<stamp>.json."""
    folder = data_dir / config.QUALITY_DIR / f"date={report.fetched_at:%Y-%m-%d}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{report.dataset}-{file_stamp(report.fetched_at)}.json"
    path.write_text(json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8")
    return path
