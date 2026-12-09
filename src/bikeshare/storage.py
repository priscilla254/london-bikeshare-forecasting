"""Append-only Parquet storage, partitioned by collection date, plus DuckDB helpers.

Layout on disk (one file per snapshot):

    data/tfl/date=2026-12-07/part-20261207T081500Z.parquet
    data/weather/date=2026-12-07/part-20261207T081500Z.parquet

How appends stay idempotent
---------------------------
Each snapshot has a single `fetched_at` timestamp, and the file name is built
from it. Writing the same snapshot again therefore *overwrites the same file*
rather than adding a second copy, so re-running is always safe. Within a
snapshot we also drop duplicate keys (`fetched_at` + `station_id` for TfL), so
a file can never hold the same row twice.

Files are written to a temporary name first and then renamed into place. A
rename is atomic, so a crash mid-write never leaves a half-written Parquet
file for DuckDB to choke on.

Weather note: every weather fetch returns ~72 hourly rows (yesterday, today, tomorrow),
so consecutive snapshots overlap on `time`. That is deliberate: we keep each
fetch as a "vintage". Feature code later picks the latest `fetched_at` per hour.
"""

import logging
import os
from pathlib import Path

import duckdb
import pandas as pd

from bikeshare import config

log = logging.getLogger(__name__)

# Filename-safe UTC timestamp, e.g. 20261207T081500Z (microseconds kept if present).
_FILE_TS_FORMAT = "%Y%m%dT%H%M%S"


def file_stamp(ts: pd.Timestamp) -> str:
    """UTC timestamp -> '20261207T081500Z'. Also used to name quality reports."""
    stamp = ts.strftime(_FILE_TS_FORMAT)
    if ts.microsecond:
        stamp += f"{ts.microsecond:06d}"
    return f"{stamp}Z"


def _snapshot_filename(fetched_at: pd.Timestamp) -> str:
    return f"part-{file_stamp(fetched_at)}.parquet"


def _atomic_write_parquet(df: pd.DataFrame, path: Path) -> None:
    """Write to `<path>.tmp`, then rename over `path` in one step."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)  # atomic on the same filesystem, overwrites if present


def write_snapshot(
    df: pd.DataFrame,
    dataset: str,
    key_cols: list[str],
    data_dir: Path = config.DEFAULT_DATA_DIR,
) -> int:
    """Append a parsed snapshot to `<data_dir>/<dataset>/date=YYYY-MM-DD/`.

    Returns the number of rows written. Safe to call twice with the same data.
    `df` must have a UTC `fetched_at` column plus every column in `key_cols`.
    """
    missing = [c for c in ["fetched_at", *key_cols] if c not in df.columns]
    if missing:
        raise ValueError(f"{dataset}: missing required columns {missing}")
    if df.empty:
        log.info("%s: empty frame, nothing written", dataset)
        return 0

    before = len(df)
    df = df.drop_duplicates(subset=key_cols, keep="last")
    if len(df) < before:
        log.warning("%s: dropped %d duplicate rows on %s", dataset, before - len(df), key_cols)

    rows = 0
    # Normally one group; looping keeps us correct if a frame ever holds several snapshots.
    for fetched_at, snapshot in df.groupby("fetched_at", sort=True):
        fetched_at = pd.Timestamp(fetched_at).tz_convert("UTC")
        partition = data_dir / dataset / f"date={fetched_at:%Y-%m-%d}"
        path = partition / _snapshot_filename(fetched_at)
        if path.exists():
            log.info("%s: %s already exists, overwriting (re-run)", dataset, path.name)
        _atomic_write_parquet(snapshot, path)
        rows += len(snapshot)
    return rows


def write_tfl(df: pd.DataFrame, data_dir: Path = config.DEFAULT_DATA_DIR) -> int:
    return write_snapshot(df, config.TFL_DATASET, config.TFL_KEY_COLS, data_dir)


def write_weather(df: pd.DataFrame, data_dir: Path = config.DEFAULT_DATA_DIR) -> int:
    return write_snapshot(df, config.WEATHER_DATASET, config.WEATHER_KEY_COLS, data_dir)


def _stamp_sort_key(path: Path) -> str:
    # 'part-20261207T081500Z.parquet' -> '20261207T081500000000' so names with and
    # without microseconds sort in true time order.
    stamp = path.name.removeprefix("part-").removesuffix("Z.parquet")
    return stamp.ljust(len("20261207T081500000000"), "0")


def latest_snapshot(dataset: str, data_dir: Path = config.DEFAULT_DATA_DIR) -> pd.DataFrame | None:
    """Return the most recently stored snapshot of `dataset`, or None if there is none.

    Used by the quality checks to compare the new snapshot with the last one.
    File names encode the time, so we can pick the newest without reading data.
    """
    files = list((data_dir / dataset).glob("date=*/part-*.parquet"))
    if not files:
        return None
    return pd.read_parquet(max(files, key=_stamp_sort_key))


# --- DuckDB ------------------------------------------------------------------


def _parquet_glob(data_dir: Path, dataset: str) -> str:
    # DuckDB wants forward slashes, even on Windows.
    return (data_dir / dataset / "date=*" / "*.parquet").as_posix()


def connect(data_dir: Path = config.DEFAULT_DATA_DIR) -> duckdb.DuckDBPyConnection:
    """Open an in-memory DuckDB with one view per dataset that has data.

    Views are named after the dataset (`tfl`, `weather`) and read every Parquet
    file directly, so there is no database file to keep in sync. The `date`
    partition folder shows up as an extra column.
    """
    con = duckdb.connect()
    for dataset in (config.TFL_DATASET, config.WEATHER_DATASET):
        if not any((data_dir / dataset).glob("date=*/*.parquet")):
            continue  # DuckDB errors on a glob that matches no files
        pattern = _parquet_glob(data_dir, dataset).replace("'", "''")
        con.execute(
            f"CREATE VIEW {dataset} AS SELECT * FROM read_parquet("
            f"'{pattern}', hive_partitioning = true, union_by_name = true)"
        )
    return con


def query(sql: str, data_dir: Path = config.DEFAULT_DATA_DIR) -> pd.DataFrame:
    """Run one SQL query against the stored data and return a DataFrame."""
    with connect(data_dir) as con:
        return con.execute(sql).df()
