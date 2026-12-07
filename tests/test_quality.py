"""Quality-check tests: start from a clean frame, break one thing, assert the check fires."""

import json
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from bikeshare import quality
from bikeshare.ingest.tfl import parse_bikepoints
from bikeshare.ingest.weather import parse_weather

NOW = pd.Timestamp(datetime(2026, 12, 7, 12, 0, tzinfo=UTC))


def make_tfl(n: int = 10, fetched_at: pd.Timestamp = NOW) -> pd.DataFrame:
    """A clean snapshot of `n` stations: 5 bikes + 15 empty of 20 docks, updated 5 min ago."""
    df = pd.DataFrame(
        {
            "fetched_at": fetched_at,
            "station_id": [f"BikePoints_{i}" for i in range(n)],
            "n_bikes": 5,
            "n_ebikes": 1,
            "n_standard_bikes": 4,
            "n_empty_docks": 15,
            "n_docks": 20,
            "source_modified": fetched_at - timedelta(minutes=5),
        }
    )
    counts = ["n_bikes", "n_ebikes", "n_standard_bikes", "n_empty_docks", "n_docks"]
    return df.astype({"station_id": "string", **{c: "Int64" for c in counts}})


def statuses(report: quality.QualityReport) -> dict[str, str]:
    return {c.name: c.status for c in report.checks}


def test_clean_snapshot_passes_everything():
    previous = make_tfl(fetched_at=NOW - timedelta(minutes=15))
    report = quality.check_tfl(make_tfl(), previous)
    assert set(statuses(report).values()) == {"pass"}
    assert report.status == "pass"
    assert report.failed == []


def test_real_fixture_has_no_failures(tfl_raw):
    # The fixture includes a station with missing counts: tolerated, so warn at most.
    report = quality.check_tfl(parse_bikepoints(tfl_raw, NOW))
    assert report.failed == []
    assert statuses(report)["nulls"] == "warn"


# --- capacity ------------------------------------------------------------------


def test_capacity_within_tolerance_warns():
    df = make_tfl()
    df.loc[0, "n_bikes"] = 7  # 7 + 15 = 22 docks' worth vs 20: over by 2 = tolerance
    result = quality.check_capacity(df, tolerance=2)
    assert result.status == "warn"
    assert result.details["over_by_any"] == 1
    assert result.details["station_ids"] == ["BikePoints_0"]


def test_capacity_beyond_tolerance_fails():
    df = make_tfl()
    df.loc[3, "n_empty_docks"] = 30
    result = quality.check_capacity(df, tolerance=2)
    assert result.status == "fail"
    assert result.details["over_tolerance"] == 1
    assert result.details["station_ids"] == ["BikePoints_3"]


def test_capacity_skips_missing_counts():
    df = make_tfl()
    df.loc[0, "n_docks"] = pd.NA
    result = quality.check_capacity(df)
    assert result.status == "pass"
    assert result.details["unchecked_missing_counts"] == 1


# --- negative counts and nulls -------------------------------------------------


def test_negative_count_fails():
    df = make_tfl()
    df.loc[2, "n_ebikes"] = -1
    result = quality.check_negative_counts(df)
    assert result.status == "fail"
    assert result.details["by_column"] == {"n_ebikes": 1}
    assert result.details["station_ids"] == ["BikePoints_2"]


def test_null_station_id_fails():
    df = make_tfl()
    df.loc[0, "station_id"] = pd.NA
    result = quality.check_nulls(df)
    assert result.status == "fail"
    assert result.details["id_columns"] == {"station_id": 1}


def test_null_core_count_only_warns():
    df = make_tfl()
    df.loc[0, "n_bikes"] = pd.NA
    result = quality.check_nulls(df)
    assert result.status == "warn"
    assert result.details["count_columns"] == {"n_bikes": 1}


# --- station count -------------------------------------------------------------


def test_sharp_station_drop_fails():
    result = quality.check_station_count(make_tfl(n=5), previous=make_tfl(n=10))
    assert result.status == "fail"
    assert result.details == {"current": 5, "previous": 10, "drop_fraction": 0.5}


def test_small_station_drop_passes():
    result = quality.check_station_count(make_tfl(n=99), previous=make_tfl(n=100))
    assert result.status == "pass"


def test_station_count_without_previous_passes():
    assert quality.check_station_count(make_tfl(), previous=None).status == "pass"


# --- stale stations ------------------------------------------------------------


def test_a_few_stale_stations_warn():
    df = make_tfl(n=10)
    df.loc[0, "source_modified"] = NOW - timedelta(hours=7)
    result = quality.check_stale_stations(df, stale_after_hours=6, max_stale_fraction=0.25)
    assert result.status == "warn"
    assert result.details["station_ids"] == ["BikePoints_0"]


def test_many_stale_stations_fail():
    df = make_tfl(n=10)
    df.loc[0:4, "source_modified"] = NOW - timedelta(hours=7)  # 5 of 10 = 50%
    result = quality.check_stale_stations(df, stale_after_hours=6, max_stale_fraction=0.25)
    assert result.status == "fail"
    assert result.details["stale"] == 5


def test_missing_source_modified_is_not_counted_stale():
    df = make_tfl()
    df["source_modified"] = df["source_modified"].astype("object")
    df.loc[0, "source_modified"] = None
    df["source_modified"] = pd.to_datetime(df["source_modified"], utc=True)
    result = quality.check_stale_stations(df)
    assert result.status == "pass"
    assert result.details["no_timestamp"] == 1


# --- snapshot gaps -------------------------------------------------------------


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [(15, "pass"), (45, "pass"), (90, "warn"), (0, "warn"), (-15, "warn")],
)
def test_snapshot_gap(minutes, expected):
    result = quality.check_snapshot_gap(NOW, NOW - timedelta(minutes=minutes), max_gap_minutes=45)
    assert result.status == expected


def test_first_snapshot_has_no_gap():
    assert quality.check_snapshot_gap(NOW, None).status == "pass"


def test_check_tfl_uses_previous_snapshot_for_gap():
    report = quality.check_tfl(make_tfl(), previous=make_tfl(fetched_at=NOW - timedelta(hours=2)))
    assert statuses(report)["snapshot_gap"] == "warn"
    assert report.status == "warn"
    assert report.warned == ["snapshot_gap"]


# --- weather -------------------------------------------------------------------


def test_weather_fixture_passes(weather_raw):
    report = quality.check_weather(parse_weather(weather_raw, NOW), NOW)
    assert report.status == "pass"


def test_empty_weather_fails():
    report = quality.check_weather(parse_weather({}, NOW), NOW)
    assert report.failed == ["weather_rows"]


# --- report output -------------------------------------------------------------


def test_worst_status_wins_and_failures_are_logged_loudly(caplog):
    df = make_tfl()
    df.loc[0, "n_bikes"] = -5
    report = quality.check_tfl(df)
    assert report.status == "fail"
    assert "negative_counts" in report.failed

    with caplog.at_level("INFO", logger="bikeshare.quality"):
        quality.log_report(report)
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert any("negative_counts" in r.getMessage() for r in errors)


def test_save_report_writes_readable_json(tmp_path):
    report = quality.check_tfl(make_tfl())
    path = quality.save_report(report, tmp_path)
    assert path.relative_to(tmp_path).as_posix() == (
        "quality/date=2026-12-07/tfl-20261207T120000Z.json"
    )
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["status"] == "pass"
    assert {c["name"] for c in saved["checks"]} == {
        "capacity",
        "negative_counts",
        "nulls",
        "station_count",
        "stale_stations",
        "snapshot_gap",
    }
