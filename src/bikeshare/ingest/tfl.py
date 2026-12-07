"""Fetch and parse the TfL BikePoint feed.

The feed is a *snapshot of availability* at each docking station, not trip
data. Each station looks like:

    {"id": "BikePoints_1", "commonName": "...", "lat": 51.5, "lon": -0.1,
     "additionalProperties": [{"key": "NbBikes", "value": "7",
                               "modified": "2026-12-07T08:24:58.6Z"}, ...]}

All values in `additionalProperties` are strings, so we cast them here.
Missing or malformed values become nulls rather than crashing the pipeline.
"""

from datetime import datetime
from typing import Any

import pandas as pd
import requests

from bikeshare import config
from bikeshare.ingest.http import get_json
from bikeshare.timeutils import as_utc

# Map TfL property keys -> our column names, grouped by the type we cast to.
INT_PROPERTIES = {
    "NbBikes": "n_bikes",
    "NbEBikes": "n_ebikes",
    "NbStandardBikes": "n_standard_bikes",
    "NbEmptyDocks": "n_empty_docks",
    "NbDocks": "n_docks",
}
BOOL_PROPERTIES = {"Installed": "installed", "Locked": "locked"}

COLUMNS = [
    "fetched_at",
    "station_id",
    "name",
    "lat",
    "lon",
    *INT_PROPERTIES.values(),
    *BOOL_PROPERTIES.values(),
    "source_modified",
]


def _to_int(value: Any) -> int | None:
    """'7' -> 7; '', None or junk -> None."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_bool(value: Any) -> bool | None:
    """'true'/'false' (any case) -> bool; anything else -> None."""
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def _to_utc(value: Any) -> pd.Timestamp | None:
    """Parse an ISO timestamp to a UTC Timestamp; None if missing or invalid."""
    if not value:
        return None
    ts = pd.to_datetime(value, utc=True, errors="coerce")
    return None if pd.isna(ts) else ts


def _parse_station(station: dict[str, Any]) -> dict[str, Any]:
    """Turn one raw station dict into one flat row (without fetched_at)."""
    # Flatten the list of {key, value, modified} into {key: entry}.
    props = {p.get("key"): p for p in station.get("additionalProperties") or []}

    row: dict[str, Any] = {
        "station_id": station.get("id"),
        "name": station.get("commonName"),
        "lat": station.get("lat"),
        "lon": station.get("lon"),
    }
    for key, col in INT_PROPERTIES.items():
        row[col] = _to_int(props.get(key, {}).get("value"))
    for key, col in BOOL_PROPERTIES.items():
        row[col] = _to_bool(props.get(key, {}).get("value"))

    # The most recent `modified` across properties tells us how fresh the station is.
    modified = [ts for p in props.values() if (ts := _to_utc(p.get("modified"))) is not None]
    row["source_modified"] = max(modified) if modified else None
    return row


def parse_bikepoints(raw: list[dict[str, Any]], fetched_at: datetime) -> pd.DataFrame:
    """Parse a raw BikePoint response into one row per station.

    `fetched_at` is when we called the API (must be timezone-aware or UTC).
    """
    df = pd.DataFrame([_parse_station(s) for s in raw], columns=COLUMNS[1:])
    df.insert(0, "fetched_at", as_utc(fetched_at))

    # Explicit dtypes: nullable Int64/boolean keep missing values as <NA>
    # instead of silently turning ints into floats.
    df = df.astype(
        {
            "station_id": "string",
            "name": "string",
            "lat": "float64",
            "lon": "float64",
            **{col: "Int64" for col in INT_PROPERTIES.values()},
            **{col: "boolean" for col in BOOL_PROPERTIES.values()},
        }
    )
    df["source_modified"] = pd.to_datetime(df["source_modified"], utc=True)
    return df[COLUMNS]


def fetch_bikepoints(session: requests.Session, app_key: str | None = None) -> list[dict]:
    """Download all BikePoints. Raises FetchError if TfL is unreachable."""
    params = {"app_key": app_key} if app_key else None
    data = get_json(session, config.TFL_BIKEPOINT_URL, params=params)
    if not isinstance(data, list):
        raise ValueError(f"Expected a list of stations from TfL, got {type(data).__name__}")
    return data
