"""Fetch and parse hourly London weather from Open-Meteo (no API key needed).

The response holds parallel arrays, one entry per hour:

    {"hourly": {"time": ["2026-12-06T00:00", ...],
                "temperature_2m": [9.0, ...],
                "precipitation": [0.0, ...],
                "wind_speed_10m": [4.0, ...]}}

We request timezone=UTC, so the `time` strings are UTC hours. Each fetch
covers yesterday + today, so consecutive fetches overlap. We keep every fetch
(keyed by fetched_at + time). At feature time, the latest value we had *as of*
each snapshot is joined, which avoids leaking future observations.
"""

from datetime import datetime
from typing import Any

import pandas as pd
import requests

from bikeshare import config
from bikeshare.ingest.http import get_json
from bikeshare.timeutils import as_utc

# Open-Meteo variable -> our column name (units in the name).
VARIABLES = {
    "temperature_2m": "temperature_c",
    "precipitation": "precipitation_mm",
    "wind_speed_10m": "wind_speed_kmh",  # Open-Meteo's default unit is km/h
}
COLUMNS = ["fetched_at", "time", *VARIABLES.values()]


def parse_weather(raw: dict[str, Any], fetched_at: datetime) -> pd.DataFrame:
    """Parse an Open-Meteo response into one row per hour."""
    hourly = raw.get("hourly") or {}
    times = hourly.get("time") or []

    df = pd.DataFrame({"time": pd.to_datetime(times, utc=True)})
    for api_name, col in VARIABLES.items():
        values = hourly.get(api_name)
        # A missing variable (or a length mismatch) becomes an all-null column.
        if values is None or len(values) != len(times):
            values = [None] * len(times)
        df[col] = pd.to_numeric(pd.Series(values, dtype="object"), errors="coerce").astype(
            "float64"
        )

    df.insert(0, "fetched_at", as_utc(fetched_at))
    return df[COLUMNS]


def fetch_weather(session: requests.Session) -> dict[str, Any]:
    """Download hourly weather for central London. Raises FetchError on failure."""
    data = get_json(session, config.OPEN_METEO_URL, params=config.WEATHER_PARAMS)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object from Open-Meteo, got {type(data).__name__}")
    return data
