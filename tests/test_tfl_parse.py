from datetime import UTC, datetime

import pandas as pd
import pytest
import requests

from bikeshare.ingest.http import FetchError, get_json
from bikeshare.ingest.tfl import COLUMNS, fetch_bikepoints, parse_bikepoints
from tests.fakes import FakeResponse, FakeSession

FETCHED_AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def test_one_row_per_station_with_expected_columns(tfl_raw):
    df = parse_bikepoints(tfl_raw, FETCHED_AT)
    assert len(df) == len(tfl_raw) == 4
    assert list(df.columns) == COLUMNS
    assert (df["fetched_at"] == pd.Timestamp("2026-12-07 12:00", tz="UTC")).all()


def test_values_are_cast_to_proper_types(tfl_raw):
    row = parse_bikepoints(tfl_raw, FETCHED_AT).set_index("station_id").loc["BikePoints_3"]
    assert row["name"] == "Christopher Street, Liverpool Street"
    assert row["n_bikes"] == 21
    assert row["n_ebikes"] == 2
    assert row["n_standard_bikes"] == 19
    assert row["n_empty_docks"] == 8
    assert row["n_docks"] == 32
    assert bool(row["installed"]) is True
    assert bool(row["locked"]) is False
    assert row["source_modified"].tzinfo is not None


def test_missing_keys_become_null_not_crash(tfl_raw):
    row = parse_bikepoints(tfl_raw, FETCHED_AT).set_index("station_id").loc["BikePoints_4"]
    assert pd.isna(row["n_ebikes"])
    assert pd.isna(row["n_docks"])
    assert row["n_bikes"] == 17  # keys that are present are still parsed


def test_malformed_and_empty_values_are_tolerated():
    raw = [
        {
            "id": "BikePoints_X",
            "commonName": "Odd station",
            "lat": 51.5,
            "lon": -0.1,
            "additionalProperties": [
                {"key": "NbBikes", "value": "not-a-number", "modified": "bad-date"},
                {"key": "Installed", "value": "maybe"},
            ],
        },
        {"id": "BikePoints_Y"},  # no properties at all
    ]
    df = parse_bikepoints(raw, FETCHED_AT)
    assert len(df) == 2
    assert df["n_bikes"].isna().all()
    assert df["installed"].isna().all()
    assert df["source_modified"].isna().all()


def test_source_modified_is_latest_timestamp():
    raw = [
        {
            "id": "BikePoints_Z",
            "additionalProperties": [
                {"key": "NbBikes", "value": "1", "modified": "2026-12-07T08:00:00Z"},
                {"key": "NbDocks", "value": "5", "modified": "2026-12-07T09:30:00Z"},
            ],
        }
    ]
    df = parse_bikepoints(raw, FETCHED_AT)
    assert df.loc[0, "source_modified"] == pd.Timestamp("2026-12-07 09:30", tz="UTC")


def test_naive_fetched_at_is_treated_as_utc(tfl_raw):
    df = parse_bikepoints(tfl_raw, datetime(2026, 12, 7, 12, 0))
    assert df["fetched_at"].iloc[0] == pd.Timestamp("2026-12-07 12:00", tz="UTC")


# --- fetching (fake session, no network) ------------------------------------


def test_fetch_passes_app_key_when_given(no_sleep):
    session = FakeSession([FakeResponse(200, [])])
    fetch_bikepoints(session, app_key="secret")
    assert session.calls[0]["params"] == {"app_key": "secret"}
    assert session.calls[0]["timeout"] is not None


def test_fetch_works_without_app_key(no_sleep):
    session = FakeSession([FakeResponse(200, [{"id": "a"}])])
    assert fetch_bikepoints(session) == [{"id": "a"}]
    assert session.calls[0]["params"] is None


def test_retries_on_5xx_429_and_network_errors_then_succeeds(no_sleep):
    session = FakeSession(
        [
            FakeResponse(503),
            FakeResponse(429),
            requests.ConnectionError("boom"),
            FakeResponse(200, {"ok": True}),
        ]
    )
    assert get_json(session, "https://example.test", max_attempts=4) == {"ok": True}
    assert len(session.calls) == 4


def test_gives_up_after_max_attempts(no_sleep):
    session = FakeSession([FakeResponse(500)] * 3)
    with pytest.raises(FetchError, match="after 3 attempts"):
        get_json(session, "https://example.test", max_attempts=3)


def test_does_not_retry_permanent_errors(no_sleep):
    session = FakeSession([FakeResponse(404, {"message": "nope"})])
    with pytest.raises(FetchError, match="HTTP 404"):
        get_json(session, "https://example.test")
    assert len(session.calls) == 1


def test_backoff_doubles_each_time():
    waits = []
    session = FakeSession([FakeResponse(500)] * 3)
    with pytest.raises(FetchError):
        get_json(session, "https://example.test", max_attempts=3, backoff=1.0, sleep=waits.append)
    assert waits == [1.0, 2.0]
