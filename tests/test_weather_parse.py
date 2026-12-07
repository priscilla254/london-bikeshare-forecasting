from datetime import UTC, datetime

import pandas as pd

from bikeshare.ingest.weather import COLUMNS, fetch_weather, parse_weather
from tests.fakes import FakeResponse, FakeSession

FETCHED_AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def test_one_row_per_hour_with_expected_columns(weather_raw):
    df = parse_weather(weather_raw, FETCHED_AT)
    assert len(df) == 6
    assert list(df.columns) == COLUMNS


def test_times_are_utc_hours_and_values_match_fixture(weather_raw):
    df = parse_weather(weather_raw, FETCHED_AT)
    assert df["time"].iloc[0] == pd.Timestamp("2026-12-06 00:00", tz="UTC")
    assert df["time"].iloc[-1] == pd.Timestamp("2026-12-06 05:00", tz="UTC")
    assert df["temperature_c"].tolist() == [9.0, 9.0, 9.0, 8.9, 8.8, 8.7]
    assert df["wind_speed_kmh"].iloc[1] == 2.2
    assert (df["precipitation_mm"] == 0.0).all()
    assert (df["fetched_at"] == pd.Timestamp(FETCHED_AT)).all()


def test_missing_variable_and_null_values_are_tolerated():
    raw = {
        "hourly": {
            "time": ["2026-12-06T00:00", "2026-12-06T01:00"],
            "temperature_2m": [5.0, None],
            # precipitation missing entirely; wind has the wrong length
            "wind_speed_10m": [1.0],
        }
    }
    df = parse_weather(raw, FETCHED_AT)
    assert len(df) == 2
    assert pd.isna(df["temperature_c"].iloc[1])
    assert df["precipitation_mm"].isna().all()
    assert df["wind_speed_kmh"].isna().all()


def test_empty_response_gives_empty_frame():
    df = parse_weather({}, FETCHED_AT)
    assert df.empty
    assert list(df.columns) == COLUMNS


def test_fetch_sends_configured_params():
    session = FakeSession([FakeResponse(200, {"hourly": {}})])
    fetch_weather(session)
    params = session.calls[0]["params"]
    assert params["timezone"] == "UTC"
    assert "temperature_2m" in params["hourly"]
