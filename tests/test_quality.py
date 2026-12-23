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


def utc(text: str) -> pd.Timestamp:
    return pd.Timestamp(text, tz="UTC")


def snapshot_with_ages(fetched_at: pd.Timestamp, ages: list[timedelta]) -> pd.DataFrame:
    """A snapshot where station i last updated `ages[i]` before `fetched_at`."""
    df = make_tfl(n=len(ages), fetched_at=fetched_at)
    df["source_modified"] = [fetched_at - age for age in ages]
    return df


@pytest.mark.parametrize(
    ("when_utc", "night"),
    [
        # Winter (GMT): London time equals UTC.
        ("2026-12-08 00:30", True),
        ("2026-12-08 05:59", True),
        ("2026-12-08 06:00", False),
        ("2026-12-07 23:59", False),
        # Summer (BST = UTC+1): the same UTC times land an hour later in London.
        ("2026-07-01 23:30", True),  # 00:30 BST
        ("2026-07-01 05:30", False),  # 06:30 BST, although 05:30 UTC is night in winter
    ],
)
def test_is_night_uses_london_local_time(when_utc, night):
    assert quality.is_night(utc(when_utc)) is night


def test_feed_frozen_in_daytime_fails():
    # 2pm: not one station has changed for 90 minutes.
    df = snapshot_with_ages(utc("2026-12-08 14:00"), [timedelta(minutes=90)] * 10)
    result = quality.check_feed_freshness(df, day_limit_minutes=60)
    assert result.status == "fail"
    assert result.details == {"freshest_age_minutes": 90.0, "period": "day", "limit_minutes": 60}


def test_feed_fresh_in_daytime_passes():
    ages = [timedelta(minutes=30)] + [timedelta(hours=3)] * 9
    df = snapshot_with_ages(utc("2026-12-08 14:00"), ages)
    assert quality.check_feed_freshness(df, day_limit_minutes=60).status == "pass"


def test_quiet_night_within_night_limit_passes():
    # 3am: no rides anywhere for 2 hours is plausible, so this must not fail.
    df = snapshot_with_ages(utc("2026-12-08 03:00"), [timedelta(hours=2)] * 10)
    result = quality.check_feed_freshness(df, day_limit_minutes=60, night_limit_minutes=240)
    assert result.status == "pass"
    assert result.details["period"] == "night"


def test_silence_beyond_night_limit_fails():
    df = snapshot_with_ages(utc("2026-12-08 05:00"), [timedelta(hours=5)] * 10)
    result = quality.check_feed_freshness(df, night_limit_minutes=240)
    assert result.status == "fail"


def test_default_limits_catch_a_frozen_feed_within_the_hour():
    # Defaults tightened 23 Dec 2026: 30 min by day, 60 min at night.
    day = snapshot_with_ages(utc("2026-12-08 14:00"), [timedelta(minutes=40)] * 10)
    night = snapshot_with_ages(utc("2026-12-08 03:00"), [timedelta(minutes=75)] * 10)
    quiet_night = snapshot_with_ages(utc("2026-12-08 03:00"), [timedelta(minutes=20)] * 10)
    assert quality.check_feed_freshness(day).status == "fail"
    assert quality.check_feed_freshness(night).status == "fail"
    assert quality.check_feed_freshness(quiet_night).status == "pass"


def test_feed_with_no_timestamps_fails():
    df = make_tfl()
    df["source_modified"] = pd.Series([pd.NaT] * len(df), dtype="datetime64[us, UTC]")
    assert quality.check_feed_freshness(df).status == "fail"


def test_real_overnight_snapshot_no_longer_fails():
    # Mirrors the real 8 Dec 05:29 snapshot that used to fail: ~39% of stations
    # quiet since the evening before, but one updated 1.8 minutes earlier.
    ages = [timedelta(minutes=1.8)] + [timedelta(hours=7)] * 39 + [timedelta(hours=1)] * 60
    report = quality.check_tfl(snapshot_with_ages(utc("2026-12-08 05:29"), ages))
    assert statuses(report)["feed_freshness"] == "pass"
    assert statuses(report)["stale_stations"] == "pass"
    assert report.failed == []


def test_station_stuck_for_a_day_warns():
    ages = [timedelta(hours=30)] + [timedelta(minutes=5)] * 9
    df = snapshot_with_ages(NOW, ages)
    result = quality.check_stale_stations(df, stale_after_hours=24)
    assert result.status == "warn"
    assert result.details["station_ids"] == ["BikePoints_0"]


def test_stale_stations_never_fails():
    # Even if every station is stuck, this check only warns; feed_freshness fails instead.
    df = snapshot_with_ages(NOW, [timedelta(hours=30)] * 10)
    assert quality.check_stale_stations(df, stale_after_hours=24).status == "warn"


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
        "feed_freshness",
        "stale_stations",
        "snapshot_gap",
    }
