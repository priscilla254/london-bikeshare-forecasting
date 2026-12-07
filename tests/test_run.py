"""End-to-end tests of the CLI with fake HTTP: fetch -> parse -> check -> store."""

import json
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from bikeshare import config, storage
from bikeshare.ingest import run
from tests.fakes import FakeResponse, RoutedSession

T0 = datetime(2026, 12, 7, 8, 15, tzinfo=UTC)


def clock(*times):
    """A fake `now()` that returns each time in turn (TfL first, then weather)."""
    it = iter(times)
    return lambda: next(it)


@pytest.fixture
def healthy(tfl_raw, weather_raw):
    return RoutedSession(
        {
            config.TFL_BIKEPOINT_URL: [FakeResponse(200, tfl_raw)],
            config.OPEN_METEO_URL: [FakeResponse(200, weather_raw)],
        }
    )


def test_successful_run_stores_both_sources_and_reports(tmp_path, healthy):
    code, summary = run.run(healthy, tmp_path, now=clock(T0, T0))

    assert code == 0
    assert summary.startswith("tfl: 4 rows, 4 stations, quality=")
    assert "weather: 6 rows, quality=pass" in summary
    assert storage.query("SELECT count(*) AS n FROM tfl", tmp_path)["n"].iloc[0] == 4
    assert storage.query("SELECT count(*) AS n FROM weather", tmp_path)["n"].iloc[0] == 6
    reports = sorted(p.name for p in (tmp_path / "quality").rglob("*.json"))
    assert reports == ["tfl-20261207T081500Z.json", "weather-20261207T081500Z.json"]


def test_app_key_is_sent_only_when_given(tmp_path, healthy):
    run.run(healthy, tmp_path, app_key="secret", now=clock(T0, T0))
    tfl_call = next(c for c in healthy.calls if c["url"] == config.TFL_BIKEPOINT_URL)
    assert tfl_call["params"] == {"app_key": "secret"}


def test_second_run_is_compared_with_the_previous_snapshot(tmp_path, healthy):
    run.run(healthy, tmp_path, now=clock(T0, T0))
    later = T0 + timedelta(hours=2)
    run.run(healthy, tmp_path, now=clock(later, later))

    report = json.loads(next((tmp_path / "quality").rglob("tfl-20261207T101500Z.json")).read_text())
    gap = next(c for c in report["checks"] if c["name"] == "snapshot_gap")
    assert gap["status"] == "warn"  # 2h gap > 45 min
    assert gap["details"]["gap_minutes"] == 120.0
    assert storage.query("SELECT count(*) AS n FROM tfl", tmp_path)["n"].iloc[0] == 8


def test_tfl_down_exits_nonzero_but_still_collects_weather(tmp_path, weather_raw, no_sleep):
    session = RoutedSession(
        {
            config.TFL_BIKEPOINT_URL: [FakeResponse(503)],
            config.OPEN_METEO_URL: [FakeResponse(200, weather_raw)],
        }
    )
    code, summary = run.run(session, tmp_path, now=clock(T0, T0))
    assert code == 1
    assert "tfl: FAILED" in summary
    assert "weather: 6 rows" in summary
    assert storage.latest_snapshot(config.TFL_DATASET, tmp_path) is None


def test_tfl_empty_response_counts_as_failure(tmp_path, weather_raw):
    session = RoutedSession(
        {
            config.TFL_BIKEPOINT_URL: [FakeResponse(200, [])],
            config.OPEN_METEO_URL: [FakeResponse(200, weather_raw)],
        }
    )
    code, summary = run.run(session, tmp_path, now=clock(T0, T0))
    assert code == 1
    assert "no stations" in summary


def test_weather_down_is_not_fatal(tmp_path, tfl_raw, no_sleep):
    session = RoutedSession(
        {
            config.TFL_BIKEPOINT_URL: [FakeResponse(200, tfl_raw)],
            config.OPEN_METEO_URL: [FakeResponse(500)],
        }
    )
    code, summary = run.run(session, tmp_path, now=clock(T0, T0))
    assert code == 0
    assert "tfl: 4 rows" in summary
    assert "weather: FAILED" in summary


def test_failed_quality_check_still_stores_data(tmp_path, tfl_raw, weather_raw):
    tfl_raw[0]["additionalProperties"].append(
        {"key": "NbBikes", "value": "-3", "modified": "2026-12-07T08:00:00Z"}
    )
    session = RoutedSession(
        {
            config.TFL_BIKEPOINT_URL: [FakeResponse(200, tfl_raw)],
            config.OPEN_METEO_URL: [FakeResponse(200, weather_raw)],
        }
    )
    code, summary = run.run(session, tmp_path, now=clock(T0, T0))
    assert code == 0
    assert "negative_counts" in summary
    assert storage.query("SELECT count(*) AS n FROM tfl", tmp_path)["n"].iloc[0] == 4


def test_main_reads_key_from_env_and_prints_summary(tmp_path, healthy, monkeypatch, capsys):
    monkeypatch.setenv(config.TFL_APP_KEY_ENV, "from-env")
    monkeypatch.setattr(run.requests, "Session", lambda: healthy)

    code = run.main(["--data-dir", str(tmp_path)])

    assert code == 0
    out = capsys.readouterr().out.strip()
    assert out.startswith("tfl: 4 rows, 4 stations")
    assert "\n" not in out  # exactly one summary line
    tfl_call = next(c for c in healthy.calls if c["url"] == config.TFL_BIKEPOINT_URL)
    assert tfl_call["params"] == {"app_key": "from-env"}


def test_main_works_without_key(tmp_path, healthy, monkeypatch):
    monkeypatch.delenv(config.TFL_APP_KEY_ENV, raising=False)
    monkeypatch.setattr(run.requests, "Session", lambda: healthy)
    assert run.main(["--data-dir", str(tmp_path)]) == 0
    tfl_call = next(c for c in healthy.calls if c["url"] == config.TFL_BIKEPOINT_URL)
    assert tfl_call["params"] is None


@pytest.mark.live
def test_live_collection(tmp_path):
    """Hits the real APIs. Skipped by default; run with: pytest -m live"""
    import requests

    with requests.Session() as session:
        code, summary = run.run(session, tmp_path)
    assert code == 0, summary
    df = storage.latest_snapshot(config.TFL_DATASET, tmp_path)
    assert len(df) > 500  # London has ~800 docking stations
    assert isinstance(df["fetched_at"].iloc[0], pd.Timestamp)
