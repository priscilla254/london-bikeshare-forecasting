"""Central configuration: API URLs, storage paths, env var names and thresholds.

All tunable numbers live here so they are easy to find and explain.
"""

from pathlib import Path

# --- External APIs -----------------------------------------------------------
TFL_BIKEPOINT_URL = "https://api.tfl.gov.uk/BikePoint"
# Optional free key from https://api-portal.tfl.gov.uk/ ; raises rate limits.
TFL_APP_KEY_ENV = "TFL_APP_KEY"

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
# Central London (Charing Cross). One point is enough for city-wide weather.
WEATHER_PARAMS = {
    "latitude": 51.5074,
    "longitude": -0.1278,
    "hourly": "temperature_2m,precipitation,wind_speed_10m",
    "past_days": 1,
    "forecast_days": 1,
    "timezone": "UTC",
}

# --- HTTP behaviour ----------------------------------------------------------
HTTP_TIMEOUT_SECONDS = 30
HTTP_MAX_ATTEMPTS = 4  # 1 try + 3 retries
HTTP_BACKOFF_SECONDS = 2.0  # waits 2s, 4s, 8s between attempts
RETRY_STATUS_CODES = {429, 500, 502, 503, 504}

# --- Storage -----------------------------------------------------------------
DEFAULT_DATA_DIR = Path("data")
TFL_DATASET = "tfl"
WEATHER_DATASET = "weather"
QUALITY_DIR = "quality"

# Columns that uniquely identify a row; used to make appends idempotent.
TFL_KEY_COLS = ["fetched_at", "station_id"]
WEATHER_KEY_COLS = ["fetched_at", "time"]

# --- Data-quality thresholds ---------------------------------------------------
# bikes + empty docks may exceed total docks by this many before we fail.
CAPACITY_TOLERANCE = 2
# Fail if the station count falls by more than this fraction vs the last snapshot.
MAX_STATION_DROP_FRACTION = 0.10
# A station is "stale" if its source timestamp is older than this.
STALE_AFTER_HOURS = 6
# Fail (not just warn) if more than this fraction of stations are stale.
MAX_STALE_FRACTION = 0.25
# Expected snapshot cadence, and the gap that triggers a warning.
# GitHub cron is best-effort, so gaps are reported, never assumed away.
EXPECTED_INTERVAL_MINUTES = 15
MAX_GAP_MINUTES = 45
