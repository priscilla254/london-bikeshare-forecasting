"""Shared test helpers. No test in this suite touches the network."""

import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def tfl_raw() -> list[dict]:
    """Trimmed real BikePoint response: 4 stations, the last missing NbEBikes/NbDocks."""
    return json.loads((FIXTURES / "tfl_sample.json").read_text(encoding="utf-8"))


@pytest.fixture
def weather_raw() -> dict:
    """Trimmed real Open-Meteo response: 6 hourly rows."""
    return json.loads((FIXTURES / "weather_sample.json").read_text(encoding="utf-8"))


@pytest.fixture
def no_sleep(monkeypatch):
    """Make retry backoff instant."""
    monkeypatch.setattr("bikeshare.ingest.http.time.sleep", lambda _s: None)

