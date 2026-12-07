"""Storage tests: everything writes under pytest's tmp_path, never ./data."""

from datetime import UTC, datetime

import pandas as pd
import pytest

from bikeshare import storage
from bikeshare.ingest.tfl import parse_bikepoints
from bikeshare.ingest.weather import parse_weather

T1 = datetime(2026, 12, 7, 8, 15, tzinfo=UTC)
T2 = datetime(2026, 12, 7, 8, 30, tzinfo=UTC)


@pytest.fixture
def tfl_df(tfl_raw):
    return parse_bikepoints(tfl_raw, T1)


def _files(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*.parquet"))


def test_write_creates_date_partitioned_file(tmp_path, tfl_df):
    rows = storage.write_tfl(tfl_df, tmp_path)
    assert rows == len(tfl_df) == 4
    assert _files(tmp_path) == ["tfl/date=2026-12-07/part-20261207T081500Z.parquet"]


def test_round_trip_keeps_values_and_dtypes(tmp_path, tfl_df):
    storage.write_tfl(tfl_df, tmp_path)
    back = pd.read_parquet(next(tmp_path.rglob("*.parquet")))
    # Nulls from the station with missing keys must survive as nulls, not NaN floats.
    pd.testing.assert_frame_equal(back, tfl_df, check_dtype=False)
    assert str(back["n_docks"].dtype) == "Int64"
    # Precision (ns vs us) varies by pandas version; what matters is it stays UTC.
    assert str(back["fetched_at"].dt.tz) == "UTC"
    assert str(back["source_modified"].dt.tz) == "UTC"


def test_rerun_same_snapshot_does_not_duplicate(tmp_path, tfl_df):
    storage.write_tfl(tfl_df, tmp_path)
    storage.write_tfl(tfl_df, tmp_path)
    assert len(_files(tmp_path)) == 1
    n = storage.query("SELECT count(*) AS n FROM tfl", tmp_path)["n"].iloc[0]
    assert n == len(tfl_df)
    assert not list(tmp_path.rglob("*.tmp"))  # no leftover temp files


def test_duplicate_keys_within_a_frame_are_dropped(tmp_path, tfl_df):
    doubled = pd.concat([tfl_df, tfl_df], ignore_index=True)
    assert storage.write_tfl(doubled, tmp_path) == len(tfl_df)


def test_new_snapshot_appends_and_midnight_splits_partitions(tmp_path, tfl_raw):
    storage.write_tfl(parse_bikepoints(tfl_raw, T1), tmp_path)
    storage.write_tfl(parse_bikepoints(tfl_raw, T2), tmp_path)
    storage.write_tfl(parse_bikepoints(tfl_raw, datetime(2026, 12, 8, 0, 0, tzinfo=UTC)), tmp_path)
    assert _files(tmp_path) == [
        "tfl/date=2026-12-07/part-20261207T081500Z.parquet",
        "tfl/date=2026-12-07/part-20261207T083000Z.parquet",
        "tfl/date=2026-12-08/part-20261208T000000Z.parquet",
    ]


def test_duckdb_reads_back_both_datasets(tmp_path, tfl_raw, weather_raw):
    storage.write_tfl(parse_bikepoints(tfl_raw, T1), tmp_path)
    storage.write_tfl(parse_bikepoints(tfl_raw, T2), tmp_path)
    storage.write_weather(parse_weather(weather_raw, T1), tmp_path)

    per_snapshot = storage.query(
        "SELECT fetched_at, count(*) AS n FROM tfl GROUP BY 1 ORDER BY 1", tmp_path
    )
    assert per_snapshot["n"].tolist() == [4, 4]
    assert per_snapshot["fetched_at"].iloc[0] == pd.Timestamp(T1)

    weather = storage.query("SELECT * FROM weather ORDER BY time", tmp_path)
    assert len(weather) == 6
    assert "date" in weather.columns  # partition column exposed by hive_partitioning


def test_connect_with_no_data_has_no_views(tmp_path):
    with storage.connect(tmp_path) as con:
        tables = con.execute("SELECT table_name FROM information_schema.tables").fetchall()
    assert tables == []


def test_empty_frame_writes_nothing(tmp_path, tfl_df):
    assert storage.write_tfl(tfl_df.iloc[0:0], tmp_path) == 0
    assert _files(tmp_path) == []


def test_missing_key_column_raises(tmp_path, tfl_df):
    with pytest.raises(ValueError, match="station_id"):
        storage.write_tfl(tfl_df.drop(columns="station_id"), tmp_path)


def test_latest_snapshot_returns_newest_or_none(tmp_path, tfl_raw):
    assert storage.latest_snapshot("tfl", tmp_path) is None
    storage.write_tfl(parse_bikepoints(tfl_raw, T2), tmp_path)
    storage.write_tfl(parse_bikepoints(tfl_raw, T1), tmp_path)  # written later, but older
    with_micros = datetime(2026, 12, 7, 8, 15, 0, 500, tzinfo=UTC)  # between T1 and T2
    storage.write_tfl(parse_bikepoints(tfl_raw, with_micros), tmp_path)
    latest = storage.latest_snapshot("tfl", tmp_path)
    assert (latest["fetched_at"] == pd.Timestamp(T2)).all()
