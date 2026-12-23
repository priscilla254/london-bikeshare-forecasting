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
    # 2, not 1: with 1 the fetch ends at midnight UTC, so from 23:00 there was no
    # next-hour forecast, and at 00:00 no current hour (found building features).
    "forecast_days": 2,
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
# TfL's per-station `modified` time only moves when something happens at that
# station (a bike taken or returned), so it measures *activity*, not feed health.
# On 8 Dec 2026 at 05:29, 39% of stations had been quiet for 6h+ while the feed
# was fine (the freshest station had updated 1.8 min earlier).
#
# Feed health: the freshest station anywhere in London must be newer than this,
# with a longer limit overnight when real silence is possible. Hours are London
# local time (GMT/BST), because riding habits follow the clock, not UTC.
# Tightened 23 Dec 2026 from 60 / 240: over 16 nights (7-23 Dec) the freshest
# station was never older than 6.9 min at night or 16.1 min by day, so these
# still leave a wide margin while catching a frozen feed within the hour.
LONDON_TZ = "Europe/London"
NIGHT_START_HOUR = 0  # night is [00:00, 06:00) London time
NIGHT_END_HOUR = 6
FEED_STALE_AFTER_MINUTES_DAY = 30
FEED_STALE_AFTER_MINUTES_NIGHT = 60
# A single station unchanged for this long probably has a broken sensor or is
# closed. Long enough that overnight quiet never triggers it; only ever a warning.
STATION_STALE_AFTER_HOURS = 24
# Expected snapshot cadence, and the gap that triggers a warning.
# GitHub cron is best-effort, so gaps are reported, never assumed away.
EXPECTED_INTERVAL_MINUTES = 15
MAX_GAP_MINUTES = 45

# --- Areas and forecast target -------------------------------------------------
# Provisional, chosen from the first day of data (9 Dec 2026, see docs/decisions.md
# and scripts/explore.py). Revisit after ~2 weeks of collection.
#
# Stations are grouped into areas with k-means on their location. 30 gave areas of
# 13-44 stations each; a lat/lon grid left some cells with a single station.
AREA_N_CLUSTERS = 30
AREA_RANDOM_SEED = 0  # fixed so the same stations always form the same areas
# Fitted once and versioned on `main` (not the data branch): every backtest fold
# must use the same areas. Refit only on purpose: python -m bikeshare.areas --force
AREA_MAP_PATH = Path("reference/station_areas.csv")
# Fixed origin for turning lat/lon into km (Charing Cross, as for weather).
AREA_ORIGIN_LAT = 51.5074
AREA_ORIGIN_LON = -0.1278
# An area counts as "empty" (or "full") when at least this share of its working
# stations has 0 bikes (or 0 free docks). Stations reporting 0 docks are closed
# and excluded. 30% is the main setting; results are also reported at every value
# in AREA_THRESHOLD_SENSITIVITY to show they don't hinge on one cut-off.
AREA_EMPTY_SHARE = 0.30
AREA_FULL_SHARE = 0.30
AREA_THRESHOLD_SENSITIVITY = (0.20, 0.30, 0.40)
# The forecast target is the area's state this long after each snapshot. Snapshots
# land a minute or so off the quarter-hour, so the target uses the snapshot nearest
# to t + horizon, if one is within the tolerance; otherwise the target is missing.
TARGET_HORIZON_MINUTES = 60
TARGET_TOLERANCE_MINUTES = 10

# --- Features ------------------------------------------------------------------
# Features live on a regular grid. Each grid time uses the latest snapshot at or
# before it, if no older than this: runs land ~1 min after the quarter-hour, so a
# grid point normally uses a ~14-min-old snapshot; 20 allows for jitter, while a
# missed run leaves a gap instead of silently reusing older data.
FEATURE_GRID_MINUTES = 15
FEATURE_MAX_SNAPSHOT_AGE_MINUTES = 20
# Christmas / New Year: offices close and shortages almost vanish. The season is
# the London school break, Monday to the Sunday before term restarts: it matches
# TfL's 2015/16 daily hires (same calendar as 2026/27: Fri 18 Dec normal, dip
# from Mon 21 Dec). The weekend before stays an ordinary weekend; weekends inside
# the break count as holiday. See docs/decisions.md.
# Inclusive London-local dates. Results are reported separately for working days,
# weekends and this season, so quiet days can't flatter a model.
# TODO: confirm the end date from data once normal weeks resume in January.
HOLIDAY_SEASONS = [("2026-12-21", "2027-01-03")]
# --- Models --------------------------------------------------------------------
# Inverse strength of the logistic regression's L2 penalty: smaller C = weights
# pulled harder towards 0. 1.0 is scikit-learn's default; tune it in the backtest
# only on training folds, never on the days being scored.
MODEL_LOGISTIC_C = 1.0
# England & Wales bank holidays (source: gov.uk/bank-holidays), hard-coded to avoid
# a dependency. features.bank_holidays() raises if the data reaches an uncovered
# year, so extend this list then.
UK_BANK_HOLIDAYS = [
    # 2026
    "2026-01-01", "2026-04-03", "2026-04-06", "2026-05-04",
    "2026-05-25", "2026-08-31", "2026-12-25", "2026-12-28",
    # 2027
    "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03",
    "2027-05-31", "2027-08-30", "2027-12-27", "2027-12-28",
]  # fmt: skip
